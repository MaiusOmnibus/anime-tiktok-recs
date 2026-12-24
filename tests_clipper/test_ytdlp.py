"""The yt-dlp import. The program itself is real in the tests at the end; the video site is a small local server."""
import functools, hashlib, http.server, json, os, subprocess, threading, time
import pytest
from fastapi.testclient import TestClient
from clipper import cleanup, config, db, discovery, importers, media, pipeline, server
from clipper.importers import links, ytdlp

YT, OWN = "https://www.youtube.com/watch?v=dQw4w9WgXcQ", {"rights": "owned"}
PAGE = {"_type": "video", "title": "A talk", "channel": "Someone", "duration": 900, "thumbnail": "https://i.ytimg.com/a.jpg", "live_status": "not_live", "availability": "public", "age_limit": 0}
UPDATE, THUMBNAIL = ytdlp.update, ytdlp.thumbnail


@pytest.fixture
def web(home, monkeypatch):
    monkeypatch.setattr(importers.http, "get", lambda *a, **k: {"title": "A talk", "author_name": "Someone"})
    monkeypatch.setattr(ytdlp, "thumbnail", lambda *a: False)
    return TestClient(server.app)


def add(web, **b):
    return web.post("/api/imports", json={"url": YT, **b})


def work(at=None):
    importers.step(server.queue, at or time.time())
    server.work_once(lambda j: server.do_job(j["id"]), links=True)


def site(monkeypatch, page=PAGE, fetch=None):
    seen = []

    def look(*a):
        seen.append("look")
        if isinstance(page, Exception):
            raise page
        return page

    def get(d, kind, name, stem, tell):
        seen.append("fetch")
        if isinstance(fetch, Exception):
            raise fetch
        tell(.5, "Downloading 5 of 10 MB")
        f = stem.with_suffix(".mp4"); f.write_bytes(b"v")
        return f

    def store(path, title, basis, note, credit, video_id, move):
        f = config.dirs()["sources"] / "x.mp4"; path.replace(f)
        db.update("videos", video_id, file=str(f), status="ready", temp=0)
    monkeypatch.setattr(ytdlp, "look", look); monkeypatch.setattr(ytdlp, "fetch", get); monkeypatch.setattr(pipeline, "import_file", store)
    return seen


def test_link_to_clip_job(web, monkeypatch):
    seen = site(monkeypatch)
    i = add(web, **OWN, count=2).json()["id"]
    assert add(web, **OWN).json()["id"] == i                                # pasted twice: one import
    work()
    d, v = web.get("/api/imports").json()[0], db.one("SELECT * FROM videos")
    assert (d["status"], d["title"], d["channel"], d["duration"], d["name"]) == ("done", "A talk", "Someone", 900, "yt-dlp") and v["temp"] == 1 and v["credit"] == "Someone"
    j = db.one("SELECT * FROM jobs WHERE kind='clip'")
    assert j["ref"] == v["id"] and j["args"] == {"count": 2} and j["auto"] == 0 and seen == ["look", "fetch"]
    assert "already making clips" in add(web, **OWN).json()["detail"]
    db.update("jobs", j["id"], status="done"); db.insert("clips", video_id=v["id"])
    assert "already has 1 clip" in add(web, **OWN).json()["detail"] and db.one("SELECT COUNT(*) n FROM imports")["n"] == 1
    assert add(web, **OWN, again=True).status_code == 200; work()
    assert seen == ["look", "fetch"] and db.one("SELECT COUNT(*) n FROM jobs WHERE kind='clip'")["n"] == 2      # the file was still there


def test_two_taps_at_once(web, monkeypatch):
    ids = []
    t = [threading.Thread(target=lambda: ids.append(add(web, **OWN).json()["id"])) for _ in range(6)]
    [x.start() for x in t]; [x.join() for x in t]
    assert len(set(ids)) == 1 and db.one("SELECT COUNT(*) n FROM imports")["n"] == 1


def test_owner_has_to_allow_it(web):
    p = {"rights": "permission", "note": "email of 3 May"}
    assert "owner allows" in add(web, **p).json()["detail"] and not db.query("SELECT * FROM imports")
    assert add(web, **p, may_download=True).status_code == 200


@pytest.mark.parametrize("change,basis,why", [({"live_status": "is_live"}, "owned", "live stream"), ({"age_limit": 18}, "owned", "adults only"), ({"availability": "subscriber_only"}, "owned", "some people"), ({"_has_drm": True}, "owned", "DRM"),
                                              ({"duration": 5 * 3600}, "owned", "longer than"), ({"filesize": 9e9}, "owned", "larger than"), ({"_type": "playlist"}, "owned", "several videos"), ({"license": None}, "cc_by", "not list this video as Creative Commons")])
def test_rules_come_before_the_download(web, monkeypatch, change, basis, why):
    seen = site(monkeypatch, {**PAGE, **change})
    add(web, rights=basis, note="n", credit="c", may_download=True); work()
    d = web.get("/api/imports").json()[0]
    assert d["status"] == "failed" and why in d["error"] and seen == ["look"]


def test_creative_commons_is_checked(web, monkeypatch):
    site(monkeypatch, {**PAGE, "license": "Creative Commons Attribution license (reuse allowed)"})
    add(web, rights="cc_by", note="YouTube", credit="Someone", may_download=True); work()
    assert web.get("/api/imports").json()[0]["status"] == "done"


BOT = "WARNING: x\nERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies for the authentication."


@pytest.mark.parametrize("text,kind,why", [(BOT, ytdlp.Refused, "Clipper does not get around that"), ("ERROR: [youtube] a: Private video. Sign in if you've been granted access", ytdlp.Refused, "private"),
    ("ERROR: [youtube] a: Join this channel to get access to members-only content", ytdlp.Refused, "members"), ("ERROR: [youtube] a: Sign in to confirm your age. This video may be inappropriate for some users.", ytdlp.Refused, "age check"),
    ("ERROR: [youtube] a: The uploader has not made this video available in your country", ytdlp.Refused, "country"), ("ERROR: [youtube] a: Video unavailable", ytdlp.Refused, "no such video"), ("ERROR: This video is DRM protected", ytdlp.Refused, "DRM"),
    ("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", ytdlp.Hiccup, "slow down"), ("ERROR: unable to download video data: HTTP Error 403: Forbidden", ytdlp.Hiccup, "hand out"), ("ERROR: \n[download] Got error: The read operation timed out. Giving up after 4 retries\n", ytdlp.Hiccup, "connection"),
    ("ERROR: [x] a: Unable to download webpage: The read operation timed out", ytdlp.Hiccup, "connection"), ("ERROR: [youtube] a: Something new; please report this issue on x", ytdlp.Hiccup, "Something new")])
def test_errors_in_plain_words(text, kind, why):
    e = ytdlp.explain(text, "YouTube")
    assert type(e) is kind and why in str(e) and "cookies" not in str(e) and getattr(e, "blocked", False) == (text == BOT)


def test_refusal_offers_other_ways_and_holds_the_automation(web, monkeypatch):
    seen = site(monkeypatch, ytdlp.explain(BOT, "YouTube"))
    i = add(web, **OWN).json()["id"]; work(); work(time.time() + 9999)
    d = web.get("/api/imports").json()[0]
    assert d["status"] == "failed" and seen == ["look"] and "ytdlp" not in [w.get("id") for w in d["instead"]] and {"service", "open", "upload", "paste"} <= {w["do"] for w in d["instead"]}
    assert importers.blocked("youtube") and not importers.blocked("twitch") and not importers.blocked("youtube", time.time() + 7 * 3600)
    assert web.post("/api/links", json={"url": YT}).json()["services"][0]["blocked"]
    web.post(f"/api/imports/{i}/retry", json={}); work()                    # you may always try again
    assert seen == ["look", "look"]


def test_hiccups_are_tried_three_times(web, monkeypatch):
    seen, updates = site(monkeypatch, fetch=ytdlp.Hiccup("The connection to YouTube failed", 60, True)), []
    monkeypatch.setattr(ytdlp, "update", lambda: updates.append(1))
    i, now = add(web, **OWN).json()["id"], time.time()
    work(); s = db.get("imports", i)
    assert s["status"] == "queued" and "2 of 3" in s["note"] and s["next"] > now + 50
    work(); assert seen.count("fetch") == 1                                 # not before its time
    work(now + 70); work(now + 999); work(now + 9999)
    s = db.get("imports", i)
    assert seen.count("fetch") == 3 and s["status"] == "failed" and "Tried 3 times" in s["error"] and len(updates) == 3
    web.post(f"/api/imports/{i}/retry", json={}); assert db.get("imports", i)["memo"] == {}


def test_switching_from_a_service_asks_for_permission(web, monkeypatch):
    i = db.insert("imports", service="vizard", kind="youtube", url=YT, status="failed", opt={"rights": "permission", "note": "n"}, video_id=db.insert("videos", platform="youtube", external_id="a"))
    assert web.get("/api/imports").json()[0]["asks"] and "owner allows" in web.post(f"/api/imports/{i}/retry", json={"service": "ytdlp"}).json()["detail"]
    assert web.post(f"/api/imports/{i}/retry", json={"service": "ytdlp", "may_download": True}).status_code == 200 and db.get("imports", i)["service"] == "ytdlp"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "https://user:pw@www.youtube.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com:8443/watch?v=dQw4w9WgXcQ", "https://localhost/a.mp4", "https://[::1/a.mp4", "--exec=id", "https://x.com/" + "a" * 3000, "ytsearch:cats"])
def test_refuses_malicious_links(web, url):
    assert web.post("/api/links", json={"url": url}).status_code == 400 and web.post("/api/imports", json={"url": url, **OWN}).status_code == 400


def test_server_does_not_open_its_own_network(web, monkeypatch):
    monkeypatch.setattr(config, "CLOUD", True)
    for u in ("https://169.254.169.254/latest", "https://10.0.0.5/a.mp4", "https://127.0.0.1/a.mp4"):
        assert "public internet" in web.post("/api/links", json={"url": u}).json()["detail"] and web.post("/api/imports", json={"url": u, **OWN}).status_code == 400


def test_link_never_becomes_an_option_or_another_site():
    a = ytdlp._args("youtube")
    assert a[a.index("--use-extractors") + 1] == "youtube" and "generic" not in " ".join(ytdlp.SOURCES.values()) and "--no-cookies" in a and "--ignore-config" in a
    assert links.read("https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ")["kind"] == "file" and links.read("https://youtu.be/dQw4w9WgXcQ?x=$(id)")["url"] == YT


def test_secrets_stay_out_of_the_program(monkeypatch):
    for k in ("CLIPPER_PASSWORD", "MODAL_TOKEN_SECRET", "MY_API_KEY"):
        monkeypatch.setenv(k, "s3cret")
    assert "s3cret" not in ytdlp._env([]).values() and "PATH" in {k.upper() for k in ytdlp._env([])}


def test_preview_and_channel(home, film, monkeypatch):
    import http.client
    asked, dst = [], config.dirs()["sources"] / "thumb-1.jpg"
    monkeypatch.setattr(discovery, "_open", lambda u: asked.append(u) or open(film, "rb"))
    assert THUMBNAIL("https://a.org/x y%20z.jpg?a=1", dst) and dst.exists() and asked == ["https://a.org/x%20y%20z.jpg?a=1"]

    def broken(u):
        raise http.client.InvalidURL("odd")
    monkeypatch.setattr(discovery, "_open", broken); assert THUMBNAIL("https://a.org/x.jpg", dst) is False
    assert ytdlp.facts({"uploader": "me@home.org"})["channel"] is None and ytdlp.facts({"uploader": "me@home.org", "creator": "US Navy"})["channel"] == "US Navy"


# ---- creators

def creator(web, **b):
    monkey = db.insert("creators", platform="youtube", handle="@a", external_id="UC1", name="A", rights="owned", rights_note="", created=time.time() - 10 * 86400)
    assert web.patch(f"/api/creators/{monkey}", json={"download": True, **b}).status_code == 200
    return monkey


def video(c, n, days):
    return db.insert("videos", platform="youtube", external_id=f"{n:011d}", creator_id=c, title=f"V{n}", url=f"https://www.youtube.com/watch?v={n:011d}", rights="owned", status="needs_footage", published=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400)))


def test_new_videos_of_creators_come_in_by_themselves(web, monkeypatch):
    seen, c = site(monkeypatch), creator(web)
    old, a, b = video(c, 1, 30), video(c, 2, 2), video(c, 3, 1)
    db.save_settings({"automation": "paused"}); server.tick({}); assert not db.query("SELECT * FROM imports")
    db.save_settings({"automation": "running"}); server.tick({}); server.tick({})
    assert [i["video_id"] for i in db.query("SELECT * FROM imports")] == [a]      # one at a time, nothing from before
    work(); j = db.one("SELECT * FROM jobs WHERE kind='clip'")
    assert j["ref"] == a and j["auto"] == 1 and seen == ["look", "fetch"]
    importers.monitor(); work(); assert importers.monitor() is None and db.get("videos", old)["asked"] is None
    video(c, 4, 0); db.save_settings({"auto_downloads_per_day": 2}); assert importers.monitor() is None
    db.save_settings({"auto_downloads_per_day": 3}); assert importers.monitor()


def test_creators_without_permission_are_left_alone(web, monkeypatch):
    c = db.insert("creators", platform="youtube", handle="@a", external_id="UC1", name="A", rights="owned", created=0)
    video(c, 1, 0); assert importers.monitor() is None
    u = db.insert("creators", platform="youtube", handle="@b", name="B")
    k = db.insert("creators", platform="kick", handle="c", name="C", rights="owned")
    assert web.patch(f"/api/creators/{u}", json={"download": True}).status_code == 400 and web.patch(f"/api/creators/{k}", json={"download": True}).status_code == 400


def test_short_automatic_videos_are_skipped(web, monkeypatch):
    seen, c = site(monkeypatch, {**PAGE, "duration": 40}), creator(web)
    video(c, 1, 0); importers.monitor(); work()
    assert seen == ["look"] and "Too short" in db.one("SELECT error FROM imports")["error"]


# ---- deleting the original

@pytest.fixture(scope="module")
def film(tmp_path_factory):
    f = tmp_path_factory.mktemp("film") / "a.mp4"      # the picture shows its own time as brightness, the sound beeps at 6 s
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=12,geq=lum='20+T*15':cb=128:cr=128", "-f", "lavfi", "-i", "sine=1000:d=12", "-af", "volume='if(between(t,6,6.5),1,0)':eval=frame", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(f)], check=True)
    return f


def _light(f, t):
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(f), "-frames:v", "1", "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout[0]


def test_original_goes_and_clips_stay_editable(clip, film, web):
    vid, f = db.get("clips", clip)["video_id"], config.dirs()["sources"] / "big.mp4"
    f.write_bytes(film.read_bytes())
    plan = pipeline.shift(db.get("clips", clip)["plan"], 0); plan["segments"] = [[5.0, 6.0], [6.5, 8.0]]
    db.update("videos", vid, file=str(f), temp=1); db.update("clips", clip, plan=plan)
    pipeline.release(vid)
    c, v = db.get("clips", clip), db.get("videos", vid)
    new, info = c["plan"], media.probe(c["source"])
    assert not f.exists() and v["file"] is None and v["status"] == "processed" and new["segments"] == [[2.0, 3.0], [3.5, 5.0]] and abs(info["duration"] - 7) < .1
    assert abs(_light(c["source"], 2.0) - _light(film, 5.0)) <= 3 and new["zooms"] == plan["zooms"]      # the same picture at the new time
    assert c["origin"] is None and c["start"] == 0                          # still counts as used when more moments are looked for
    db.update("videos", vid, url=YT, platform="youtube", external_id="dQw4w9WgXcQ")
    i = web.post(f"/api/videos/{vid}/clip", json={}).json()["import"]       # "Find more" fetches it again
    assert db.get("imports", i)["service"] == "ytdlp" and db.get("imports", i)["video_id"] == vid


# ---- the real program

@pytest.fixture
def net(film, tmp_path):
    """Separate picture and sound, as video sites hand them out."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(film), "-map", "0:v", "-c", "copy", str(tmp_path / "v.mp4"), "-map", "0:a", "-c", "copy", str(tmp_path / "a.m4a")], check=True)

    class H(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            if "hang" in self.path:
                self.send_response(200); self.send_header("Content-Length", "1000000"); self.end_headers(); self.wfile.write(b"x" * 1000); self.wfile.flush(); stop.wait(30); return
            super().do_GET()
        log_message = lambda *a: None
    stop = threading.Event()
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(tmp_path)))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    stop.set(); s.shutdown()


def _page(base, *formats):
    common = {"protocol": "http", "fps": 30}
    return {"_type": "video", "id": "dQw4w9WgXcQ", "title": "A 100% talk", "webpage_url": YT, "original_url": YT, "extractor": "youtube", "extractor_key": "Youtube", "duration": 12, "formats": [{**common, **f, "url": base + f["url"]} for f in formats]}


V = {"url": "/v.mp4", "ext": "mp4", "vcodec": "avc1", "acodec": "none"}
A = {"format_id": "a", "url": "/a.m4a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a"}


def test_picks_1080p_and_joins_sound(home, net, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1"); monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    big, right, small = {**V, "format_id": "2160", "url": "/missing.mp4", "height": 2160, "width": 3840}, {**V, "format_id": "1080", "height": 1080, "width": 1920}, {**V, "format_id": "360", "url": "/missing.mp4", "height": 360, "width": 640}
    told, stem = [], config.dirs()["sources"] / "download-1"
    f = ytdlp.fetch(_page(net, small, right, big, A), "youtube", "YouTube", stem, lambda p, t: told.append((p, t)))
    info = media.probe(f)
    assert f.name == "download-1.mp4" and info["audio"] and abs(info["duration"] - 12) < .2 and told and told[-1][0] == 1 and "MB" in told[-1][1]
    ytdlp.clear(stem); assert not list(stem.parent.glob("download-1*"))


def test_a_download_that_stands_still_is_ended(home, net, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1"); monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setattr(ytdlp, "STALL", 4)
    t = time.time()
    with pytest.raises(ytdlp.Hiccup, match="stood still"):
        ytdlp.fetch(_page(net, {**V, "format_id": "1", "url": "/hang.mp4", "height": 1080}, A), "youtube", "YouTube", config.dirs()["sources"] / "download-2")
    assert time.time() - t < 20


def test_other_sites_are_not_opened(home):
    with pytest.raises(ytdlp.Refused, match="cannot open"):
        ytdlp.look("youtube", "YouTube", "https://127.0.0.1/a")


def test_update_is_checked_before_use(home, monkeypatch):
    import io, zipfile

    def wheel(v, body):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("yt_dlp/__init__.py", ""); z.writestr("yt_dlp/__main__.py", body)
        return b.getvalue()
    monkeypatch.setattr(ytdlp, "bundled", lambda: "2026.12.12")
    release = {}

    def publish(v, body, good=True):
        data = wheel(v, body)
        release.update(data=data, info={"info": {"version": v, "requires_dist": []}, "urls": [{"filename": f"yt_dlp-{v}-py3-none-any.whl", "url": "https://files.pythonhosted.org/x.whl", "digests": {"sha256": hashlib.sha256(data if good else b"other").hexdigest()}}]})
    monkeypatch.setattr(ytdlp.http, "get", lambda url: release["info"]); monkeypatch.setattr(discovery, "_open", lambda url: io.BytesIO(release["data"]))
    publish("2026.12.12", ""); assert UPDATE() is None
    publish("2027.1.1", "print('2027.01.01')", good=False)
    with pytest.raises(ValueError, match="damaged"):
        UPDATE()
    publish("2027.1.2", "raise SystemExit(1)")
    with pytest.raises(ValueError, match="does not start"):
        UPDATE()
    assert ytdlp.version() == "2026.12.12"
    publish("2027.1.3", "print('2027.01.03')"); assert UPDATE() == "2027.1.3" == ytdlp.version()
    monkeypatch.setattr(ytdlp, "bundled", lambda: "2027.2.1"); assert ytdlp.version() == "2027.2.1"      # a newer Clipper brings a newer one
