"""Pasted links and clipping services. The fake answers follow each service's public documentation."""
import json, time
import pytest
from fastapi.testclient import TestClient
from clipper import cleanup, config, db, discovery, http, importers, pipeline, server
from clipper.importers import links, service
from clipper.publish import oauth

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
OWN = {"rights": "owned"}


@pytest.fixture
def web(home):
    return TestClient(server.app)


class Net:
    """Answers http.request from a list of (method, part of the url, answer). An answer can be an exception or a function."""
    def __init__(self, monkeypatch):
        self.rules, self.calls = [("GET", "oembed", {"title": "A talk"})], []
        monkeypatch.setattr(http, "request", self)

    def on(self, method, part, answer):
        self.rules.insert(0, (method, part, answer))

    def __call__(self, method, url, params=None, headers=None, data=None, form=None, body=None, timeout=60):
        self.calls.append((method, url, params, headers, body))
        for m, part, a in self.rules:
            if m == method and part in url:
                a = a(params, body) if callable(a) and not isinstance(a, Exception) else a
                if isinstance(a, Exception):
                    raise a
                return a, {}
        raise AssertionError(f"unexpected request {method} {url}")

    def count(self, method, part):
        return sum(m == method and part in u for m, u, *_ in self.calls)


@pytest.fixture
def net(home, monkeypatch):
    return Net(monkeypatch)


def key(name, **more):
    http.save(name, {"api_key": "k", **more})


def run(at=None):
    importers.step(server.queue, at or time.time())


def state(i):
    return db.get("imports", i)


# ---- recognising links

@pytest.mark.parametrize("text,kind,id_", [
    ("https://youtu.be/dQw4w9WgXcQ?si=abc", "youtube", "dQw4w9WgXcQ"), ("Look at this! https://youtube.com/shorts/dQw4w9WgXcQ?feature=share", "youtube", "dQw4w9WgXcQ"),
    ("https://m.youtube.com/watch?list=PL1&v=dQw4w9WgXcQ&t=5s", "youtube", "dQw4w9WgXcQ"), ("youtube.com/live/dQw4w9WgXcQ", "youtube", "dQw4w9WgXcQ"),
    ("https://www.twitch.tv/videos/123456", "twitch", "123456"), ("https://www.twitch.tv/some_one/clip/Funny-Slug_1", "twitch_clip", "Funny-Slug_1"), ("https://clips.twitch.tv/FunnySlug", "twitch_clip", "FunnySlug"),
    ("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUv/view", "gdrive", None), ("https://www.dropbox.com/scl/fi/x/a.mp4?rlkey=k&dl=0", "dropbox", None), ("https://vimeo.com/12345", "vimeo", None),
    ("https://kick.com/some/videos/abc", "kick", None), ("http://example.com/a.mp4", "file", None), ("https://notyoutube.com/watch?v=dQw4w9WgXcQ", "file", None)])
def test_recognises_links(text, kind, id_):
    d = links.read(text)
    assert d["kind"] == kind and (id_ is None or d["id"] == id_) and d["url"].startswith("https://")


@pytest.mark.parametrize("text", ["", "hello", "https://www.youtube.com/@channel", "https://www.youtube.com/playlist?list=PL1", "https://www.twitch.tv/some_one", "https://kick.com/some_one",
                                  "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUv", "https://www.dropbox.com/scl/fo/abc/x", "https://vimeo.com/"])
def test_refuses_what_is_not_one_video(text):
    with pytest.raises(ValueError):
        links.read(text)


# ---- the rules around it

def test_inspect_sends_nothing_and_shows_choices(web, net):
    d = web.post("/api/links", json={"url": YT}).json()
    assert d["way"] == "service" and d["title"] == "A talk" and [s["id"] for s in d["services"]][:2] == ["ytdlp", "vizard"] and not d["services"][1]["connected"]
    key("klap")
    s = web.post("/api/links", json={"url": YT, "count": 3}).json()["services"]
    assert s[1]["id"] == "klap" and s[1]["price"] == 2.84
    assert web.post("/api/links", json={"url": "https://archive.org/a.mp4"}).json()["way"] == "original"
    assert {m for m, u, *_ in net.calls} == {"GET"} and all("oembed" in u for _, u, *_ in net.calls)
    net.on("GET", "oembed", http.ApiError(400, "Bad Request"))
    r = web.post("/api/links", json={"url": YT})
    assert r.status_code == 400 and "no public video" in r.json()["detail"]


def test_rights_key_and_price_come_first(web, net):
    add = lambda **b: web.post("/api/imports", json={"url": YT, **b})
    assert "why you may reuse" in add().json()["detail"]
    assert add(rights="permission").status_code == 400                      # needs a note
    vimeo = lambda: web.post("/api/imports", json={"url": "https://vimeo.com/12345", **OWN}).json()["detail"]      # yt-dlp is not used there
    assert "Connect one in Settings" in vimeo()
    assert "Connect Vizard" in add(**OWN, service="vizard").json()["detail"]
    key("klap")
    assert "Connect one" in vimeo()                     # a paid service is never picked on its own
    assert "up to $2.84" in add(**OWN, service="klap").json()["detail"] and "up to $2.84" in add(**OWN, service="klap", accept_cost=1).json()["detail"]
    assert "None of the supported services" in web.post("/api/imports", json={"url": "https://kick.com/a/videos/b", **OWN}).json()["detail"]
    assert not db.query("SELECT * FROM imports") and net.count("POST", "") == 0
    db.save_settings({"monthly_budget": 1.0}); db.insert("costs", at=time.time(), kind="service", seconds=0, amount=2, ref="")
    assert "cost limit" in add(**OWN, service="klap", accept_cost=2.84).json()["detail"]


def test_vizard_from_link_to_clips(web, net, monkeypatch):
    key("vizard")
    net.on("POST", "project/create", {"code": 2000, "projectId": 17861706})
    net.on("GET", "project/query/17861706", {"code": 1000, "videos": []})
    i = web.post("/api/imports", json={"url": YT, **OWN, "service": "vizard", "count": 2, "start": 60, "end": 600}).json()["id"]
    assert web.post("/api/imports", json={"url": "https://youtu.be/dQw4w9WgXcQ", **OWN}).json()["id"] == i      # pasted twice
    run()
    m, u, _, h, b = next(c for c in net.calls if c[0] == "POST")
    assert h == {"VIZARDAI_API_KEY": "k"} and b["videoType"] == 2 and b["videoUrl"] == YT and b["subtitleSwitch"] == b["headlineSwitch"] == 0 and (b["trimStart"], b["trimEnd"], b["maxClipNumber"]) == (60, 600, 2)
    s = state(i)
    assert s["status"] == "processing" and s["external_id"] == "17861706" and s["next"] > time.time() + 20
    run(); assert net.count("GET", "query") == 0                            # not asked before it is due
    run(time.time() + 40); assert state(i)["status"] == "processing"
    net.on("GET", "project/query/17861706", {"code": 2000, "videos": [{"videoId": n, "videoUrl": f"https://cdn/{n}.mp4", "title": f"T{n}", "viralScore": "9.5", "relatedTopic": '["video editing"]'} for n in (1, 2, 3)]})
    run(time.time() + 90)
    s = state(i)
    assert s["status"] == "fetching" and [f["id"] for f in s["found"]] == ["1", "2"] and s["found"][0]["score"] == .95 and s["found"][0]["tags"] == ["videoediting"]
    made = []
    monkeypatch.setattr(discovery, "download", lambda url, path, label="": path.write_bytes(b"x"))

    def finished(vid, path, item, origin):
        if item["id"] == "2":
            raise ValueError("nobody speaks in this clip")
        made.append(item["id"])
        return db.insert("clips", video_id=vid, source=str(path), origin=origin, status="review")
    monkeypatch.setattr(pipeline, "add_finished", finished)
    assert server.work_once(lambda j: server.do_job(j["id"]), heavy=False) is False      # video work stays out of the quick lane
    server.work_once(lambda j: server.do_job(j["id"]), heavy=True)
    s, v = state(i), db.get("videos", state(i)["video_id"])
    assert s["status"] == "done" and "1 of 2" in s["note"] and v["status"] == "processed" and v["platform"] == "youtube" and v["rights"] == "owned"
    importers.deliver(i)                                                    # again after a crash: nothing is made twice
    assert made == ["1"] and net.count("POST", "create") == 1
    shown = web.get("/api/imports").json()[0]
    assert shown["name"] == "Vizard" and shown["clips"] == 1 and "k" not in str(shown.get("opt", ""))


def test_failure_gives_reason_and_other_ways(web, net):
    key("vizard"); key("klap")
    net.on("POST", "project/create", {"code": 4007, "errMsg": "Not enough credits"})
    i = web.post("/api/imports", json={"url": YT, **OWN, "service": "vizard"}).json()["id"]
    run()
    d = web.get("/api/imports").json()[0]
    assert d["status"] == "failed" and "no credits left" in d["error"] and not d["paid"]
    ways = d["instead"]
    assert [w["id"] for w in ways if w["do"] == "service" and w["connected"]] == ["ytdlp", "klap"] and {"open", "upload", "paste"} <= {w["do"] for w in ways}
    assert "charges up to" in web.post(f"/api/imports/{i}/retry", json={"service": "klap"}).json()["detail"]
    net.on("POST", "video-to-shorts", {"id": "task_1", "status": "processing"})
    assert web.post(f"/api/imports/{i}/retry", json={"service": "klap", "accept_cost": 2.84}).status_code == 200
    run()
    assert state(i)["service"] == "klap" and state(i)["external_id"] == "task_1" and web.get("/api/overview").json()["month_cost"] == 2.84


def test_uncertain_send_is_not_repeated(web, net):
    key("vizard")
    new = lambda n: web.post("/api/imports", json={"url": f"https://youtu.be/{n:011d}", "service": "vizard", **OWN}).json()["id"]
    net.on("POST", "project/create", http.Unreachable("timed out"))
    a = new(1); run(); run()
    assert state(a)["status"] == "failed" and "look in your Vizard account" in state(a)["error"] and net.count("POST", "create") == 1
    net.on("POST", "project/create", http.Unreachable("no such host", sent=False))
    b = new(2); run()
    assert "could not be reached" in state(b)["error"]
    net.on("POST", "project/create", {"code": 4003, "errMsg": "Rate limit"})
    c = new(3); run()
    assert state(c)["status"] == "queued" and state(c)["next"] > time.time() + 300      # refused for sure, so it may wait and try again
    db.update("imports", c, status="sending"); importers.recover()          # the computer went off while sending
    assert state(c)["status"] == "failed" and "Clipper stopped" in state(c)["error"]
    net.on("POST", "project/create", http.ApiError(502, "bad gateway"))
    d = new(4); run()
    assert state(d)["status"] == "failed" and "look in your Vizard account" in state(d)["error"]


def test_accepted_work_is_not_ordered_again(web, net):
    key("vizard")
    net.on("POST", "project/create", {"code": 2000, "projectId": 5})
    i = web.post("/api/imports", json={"url": YT, "service": "vizard", **OWN}).json()["id"]; run()
    net.on("GET", "query/5", {"code": 4001, "errMsg": "Invalid API key"}); run(time.time() + 60)
    assert state(i)["status"] == "failed" and "did not accept the API key" in state(i)["error"] and web.get("/api/imports").json()[0]["paid"]
    net.on("GET", "query/5", http.Unreachable("offline"))
    web.post(f"/api/imports/{i}/retry", json={}); run()
    assert state(i)["status"] == "processing" and net.count("POST", "create") == 1      # asked again, not sent again
    web.post(f"/api/imports/{i}/stop")
    assert state(i)["status"] == "failed" and "may still count" in state(i)["error"]
    run(time.time() + 9999); assert state(i)["status"] == "failed"
    net.on("GET", "query/5", {"code": 4008, "errMsg": "Failed to download video."})
    web.post(f"/api/imports/{i}/retry", json={}); run()
    assert "public or unlisted" in state(i)["error"] and state(i)["external_id"] is None      # that project is over
    web.post(f"/api/imports/{i}/remove"); assert state(i) is None


def test_klap_orders_each_export_once(net):
    from clipper.importers import klap
    k, saved, memo = {"api_key": "k"}, [], {}
    keep = lambda: saved.append(json.dumps(memo))
    net.on("GET", "tasks/t1", {"status": "ready", "output_id": "f"})
    net.on("GET", "projects/f", [{"id": "a", "name": "A", "virality_score": .4}, {"id": "b", "name": "B", "virality_score": .9}, {"id": "c", "name": "C", "virality_score": .1}])
    net.on("POST", "projects/f/b/exports", {"id": "e1", "status": "processing"})
    net.on("POST", "projects/f/a/exports", {"id": "e2", "status": "processing"})
    net.on("GET", "exports/e", {"status": "processing", "src_url": None})
    opt = {"count": 2, "title": "x"}
    assert klap.poll(k, "t1", opt, memo, keep) is None and klap.poll(k, "t1", opt, memo, keep) is None
    assert net.count("POST", "exports") == 2 and net.count("POST", "projects/f/c") == 0
    net.on("GET", "exports/e1", {"status": "ready", "src_url": "https://cdn/b.mp4"}); net.on("GET", "exports/e2", {"status": "error"})
    assert [c["url"] for c in klap.poll(k, "t1", opt, memo, keep)] == ["https://cdn/b.mp4"]
    memo = {"folder": "f", "clips": [{"id": "a", "title": "A", "score": 1, "ordered": True}]}      # stopped between order and answer
    assert klap.poll(k, "t1", opt, memo, keep) == [] and net.count("POST", "exports") == 2


def test_reap(net):
    from clipper.importers import reap
    k = {"api_key": "k"}
    net.on("POST", "create-clips", {"id": "p1", "status": "queued"})
    assert reap.submit(k, {"kind": "youtube", "url": YT}, {"count": 3, "title": "x", "start": 60.0, "end": None}) == "p1"
    b = net.calls[-1][4]
    assert b["captionsPreset"] is None and b["selectedStart"] == 60 and "selectedEnd" not in b and b["exportOrientation"] == "portrait"
    net.on("GET", "get-project-status", {"status": "processing"}); assert reap.poll(k, "p1", {}, {}, None) is None
    net.on("GET", "get-project-status", {"status": "completed"})
    clip = lambda n, s, st="completed": {"id": n, "clipUrl": f"https://cdn/{n}.mp4", "status": st, "viralityScore": s, "startTime": 5, "title": n, "enableCaptions": False}
    net.on("GET", "get-project-clips", lambda p, b: {"clips": [clip("a", 5), clip("x", 9, "invalid")] if p["page"] == 1 else [clip("b", 8)], "totalPages": 2})
    assert [(c["id"], c["score"], c["burned"]) for c in reap.poll(k, "p1", {}, {}, None)] == [("b", .8, False), ("a", .5, False)]
    net.on("GET", "get-project-status", {"status": "failed"})
    with pytest.raises(service.Problem):
        reap.poll(k, "p1", {}, {}, None)
    net.on("POST", "create-clips", http.ApiError(403, '{"detail":"x","code":"API_NEEDS_PAID_PLAN","message":"The API needs a paid plan."}'))
    with pytest.raises(service.Problem, match="needs a paid plan"):
        reap.submit(k, {"kind": "youtube", "url": YT}, {"count": 3, "title": "x"})


def test_opusclip_waits_until_the_list_is_complete(net, monkeypatch):
    from clipper.importers import opusclip
    k, memo, now = {"api_key": "k", "org_id": "org_1"}, {}, time.time()
    monkeypatch.setattr(opusclip.time, "time", lambda: now)
    net.on("POST", "clip-projects", {"id": "P1", "projectId": "P1", "stage": "QUEUED"})
    assert opusclip.submit(k, {"kind": "youtube", "url": YT}, {"count": 3, "title": "x", "start": None, "end": 300.0}) == "P1"
    _, _, _, h, b = net.calls[-1]
    assert h["Authorization"] == "Bearer k" and h["x-opus-org-id"] == "org_1" and b["curationPref"]["range"] == {"startSec": 0, "endSec": 300}
    ask = lambda: opusclip.poll(k, "P1", {"sent": now0}, memo, lambda: None)
    now0 = now
    net.on("GET", "exportable-clips", http.ApiError(400, '{"errorMessage":"Project not found"}')); assert ask() is None
    net.on("GET", "exportable-clips", []); assert ask() is None
    clip = {"id": "P1.CU1", "uriForExport": "https://cdn/1.mp4", "title": "T", "hashtags": "#One #Two", "description": "D", "timeRanges": [[192170, 211630]], "renderPref": {"enableCaption": True}}
    net.on("GET", "exportable-clips", [clip]); assert ask() is None
    now += 60; assert ask() is None
    now += 200
    c = ask()[0]
    assert c["tags"] == ["One", "Two"] and c["start"] == 192.17 and c["burned"] is True


def test_keys_are_checked_and_hidden(web, net):
    net.on("GET", "project/query/1", {"code": 4001, "errMsg": "Invalid API key"})
    r = web.put("/api/keys/vizard", json={"api_key": "secret-1"})
    assert r.status_code == 400 and "did not accept" in r.json()["detail"] and not importers.connected("vizard")
    net.on("GET", "project/query/1", {"code": 4006, "errMsg": "Illegal parameter"})
    assert web.put("/api/keys/vizard", json={"api_key": "secret-2"}).json()["said"] == "Key accepted"
    assert "secret-2" not in web.get("/api/settings").text and next(s for s in web.get("/api/settings").json()["services"] if s["id"] == "vizard")["connected"]
    net.on("GET", "tasks/", http.Unreachable("offline"))
    assert "could not be asked" in web.put("/api/keys/klap", json={"api_key": "k"}).json()["said"]
    for name, part in (("klap", "tasks/"), ("reap", "get-project-status"), ("opusclip", "brand-templates")):
        net.on("GET", part, http.ApiError(401, "Unauthorized"))
        assert web.put(f"/api/keys/{name}", json={"api_key": "bad"}).status_code == 400
        net.on("GET", part, http.ApiError(404, "nope"))
        assert web.put(f"/api/keys/{name}", json={"api_key": "good"}).status_code == 200
    web.delete("/api/keys/vizard"); assert not importers.connected("vizard")


def test_twitch_clip_of_your_own_channel(web, net):
    i = web.post("/api/imports", json={"url": "https://clips.twitch.tv/Slug", **OWN})
    assert "Sign in with Twitch" in i.json()["detail"]
    http.save("twitch", {"client_id": "c", "client_secret": "s"})
    u = oauth.start("twitch", "http://localhost:8420/oauth/callback")
    assert "channel%3Amanage%3Aclips" in u and "code_challenge" not in u
    http.save("twitch_token", {"access_token": "t", "until": time.time() + 999})
    net.on("GET", "helix/users", {"data": [{"id": "7"}]})
    net.on("GET", "helix/clips", {"data": [{"id": "Slug", "broadcaster_id": "7", "title": "Wow", "vod_offset": 40}]})
    net.on("GET", "clips/downloads", {"data": [{"clip_id": "Slug", "landscape_download_url": "https://cdn/x.mp4", "portrait_download_url": None}]})
    i = web.post("/api/imports", json={"url": "https://clips.twitch.tv/Slug", **OWN}).json()["id"]
    run()
    assert state(i)["status"] == "fetching" and state(i)["found"][0]["url"] == "https://cdn/x.mp4" and db.one("SELECT * FROM jobs WHERE kind='deliver'")["ref"] == i
    net.on("GET", "clips/downloads", {"data": []})                          # someone else's channel
    j = web.post("/api/imports", json={"url": "https://clips.twitch.tv/Other", **OWN}).json()["id"]
    run()
    assert state(j)["status"] == "failed" and "your own channel" in state(j)["error"]


# ---- original files

def test_drive_link_downloads_and_clips(web, net, monkeypatch):
    seen = []

    def fetch(url, title, basis, note, credit):
        seen.append(url)
        if len(seen) == 1:
            raise ValueError("this link is a web page and not a video file")
        return db.insert("videos", platform="file", external_id="x", rights=basis, status="ready", file="f")
    monkeypatch.setattr(discovery, "import_url", fetch)
    i = web.post("/api/imports", json={"url": "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUv/view", **OWN}).json()["id"]
    run(); server.work_once(lambda j: server.do_job(j["id"]), heavy=False)
    d = web.get("/api/imports").json()[0]
    assert d["status"] == "failed" and "Anyone with the link" in d["error"] and [w["do"] for w in d["instead"]][-1] == "upload"
    assert web.post(f"/api/imports/{i}/retry", json={}).status_code == 200
    run(); server.work_once(lambda j: server.do_job(j["id"]), heavy=False)
    assert state(i)["status"] == "done" and db.one("SELECT * FROM jobs WHERE kind='clip'")["ref"] == state(i)["video_id"]


def test_stop_and_crash_of_a_download(web, net):
    i = web.post("/api/imports", json={"url": "https://archive.org/a.mp4", **OWN}).json()["id"]
    run()
    web.post(f"/api/imports/{i}/stop")
    assert db.one("SELECT status FROM jobs")["status"] == "cancelled" and state(i)["error"] == "Stopped by you"
    web.post(f"/api/imports/{i}/retry", json={}); run()
    j = db.one("SELECT * FROM jobs WHERE status='queued'")
    server._broken(j, "The job ended unexpectedly")
    assert state(i)["status"] == "failed" and "unexpectedly" in state(i)["error"]


# ---- clips with footage of their own

def test_service_clip_can_be_edited_and_cleaned(home, clip, monkeypatch):
    src = config.dirs()["sources"] / "clip-1-0.mp4"
    src.write_bytes(b"12345")
    c = db.get("clips", clip)
    k = db.insert("clips", video_id=c["video_id"], source=str(src), origin={"service": "vizard", "id": "1"}, plan=c["plan"], features={"standalone": .1}, score=20, transcript="z", status="approved")
    used = []
    monkeypatch.setattr(pipeline.media, "probe", lambda p: used.append(str(p)) or {})
    monkeypatch.setattr(pipeline.render, "render", lambda plan, s, *a: used.append(str(s)) or 9)
    monkeypatch.setattr(pipeline.qc, "check", lambda *a: {"status": "pass", "checks": [], "fix": {}})
    pipeline.render_clip(k)
    assert used == [str(src), str(src)]
    assert cleanup.drop_footage(c["video_id"]) == 10 and not src.exists() and db.get("clips", k)["source"] == ""
    with pytest.raises(ValueError, match="deleted"):
        pipeline.render_clip(k)


def test_burned_in_subtitles_are_not_doubled(clip, tmp_path):
    from clipper import render
    plan = db.get("clips", clip)["plan"]
    render.write_ass(plan, tmp_path / "a.ass"); render.write_ass({**plan, "burned": True}, tmp_path / "b.ass")
    assert "Dialogue" in (tmp_path / "a.ass").read_text() and "Dialogue" not in (tmp_path / "b.ass").read_text()


def test_old_database_gets_the_new_columns(home):
    db.execute("DROP TABLE imports"); db.execute("ALTER TABLE clips DROP COLUMN source"); db.execute("ALTER TABLE clips DROP COLUMN origin")
    db.init()
    assert db.query("SELECT source, origin FROM clips") == [] and importers.listing() == []
