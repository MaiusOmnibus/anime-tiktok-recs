import json, os, subprocess, time
import numpy as np
import pytest
from fastapi.testclient import TestClient
from clipper import config, db, discovery, http, learn, publish, server
from clipper.discovery import twitch, youtube
from clipper.publish import oauth, platforms


@pytest.fixture
def web():
    return TestClient(server.app)


# ---- publishing

def test_full_export_flow(clip, home):
    pid = publish.schedule(clip, "export", time.time() - 1)
    assert publish.publish_due() == 1
    p = db.get("posts", pid)
    assert p["status"] == "published"
    assert "#space" in (home / "ready_to_post" / f"clip_{clip:04d}" / "caption.txt").read_text()
    assert publish.publish_due() == 0
    with pytest.raises(ValueError):
        publish.schedule(clip, "export")


def test_unapproved_or_unauthorized_never_goes_out(clip, home):
    db.update("clips", clip, status="review")
    with pytest.raises(ValueError):
        publish.schedule(clip, "export")
    db.update("clips", clip, status="approved")
    pid = publish.schedule(clip, "export", time.time() - 1)
    db.execute("UPDATE videos SET rights='unverified'")
    publish.publish_due()
    assert db.get("posts", pid)["status"] == "failed" and not (home / "ready_to_post").exists()


@pytest.mark.parametrize("sent,err,expect", [
    (False, http.Unreachable("x"), "scheduled"), (False, http.ApiError(503, ""), "scheduled"), (False, http.ApiError(401, ""), "failed"),
    (True, http.Unreachable("x"), "unknown"), (True, http.ApiError(500, ""), "unknown"), (True, http.ApiError(400, ""), "failed"), (True, platforms.Rejected("no"), "failed")])
def test_never_retries_when_a_post_may_be_online(clip, monkeypatch, sent, err, expect):
    def fake(c, st, commit):
        if sent:
            commit()
        raise err
    monkeypatch.setitem(platforms.PUBLISH, "youtube", fake)
    pid = publish.schedule(clip, "youtube", time.time() - 1)
    publish.publish_due()
    assert db.get("posts", pid)["status"] == expect


def test_gives_up_after_retries(clip, monkeypatch):
    def fake(c, st, commit):
        raise http.Unreachable("x")
    monkeypatch.setitem(platforms.PUBLISH, "youtube", fake)
    pid = publish.schedule(clip, "youtube", time.time() - 1)
    for i in range(1, 7):
        publish.publish_due(time.time() + i * 1e6)
    assert db.get("posts", pid)["status"] == "failed" and db.get("posts", pid)["attempts"] == 4


def test_daily_limit_and_slots(clip):
    st = db.settings()
    now = time.time()
    a = publish.next_slot(st, "tiktok", now)
    slots = []
    for i in range(5):
        s = publish.next_slot(st, "tiktok", now)
        slots.append(s)
        db.insert("posts", clip_id=100 + i, platform="tiktok", due=s)
    assert slots[0] == a and len(set(slots)) == 5 and slots == sorted(slots)
    days = [time.gmtime(s).tm_yday for s in slots]
    assert max(days.count(d) for d in days) <= st["daily_post_limit"]


def test_crash_recovery(clip):
    pid = publish.schedule(clip, "export")
    db.update("posts", pid, status="publishing")
    publish.recover()
    assert db.get("posts", pid)["status"] == "unknown"


def test_auto_queue_respects_approval_mode(clip, monkeypatch):
    monkeypatch.setattr(oauth, "connected", lambda p: True)
    db.update("clips", clip, status="review")
    publish.auto_queue()
    assert db.get("clips", clip)["status"] == "review"
    db.save_settings({"approval_mode": False})
    db.update("clips", clip, qc={"status": "warn", "checks": []})
    publish.auto_queue()
    assert db.get("clips", clip)["status"] == "review"
    db.update("clips", clip, qc={"status": "pass", "checks": []})
    publish.auto_queue()
    assert db.get("clips", clip)["status"] == "approved" and len(db.query("SELECT * FROM posts")) == 2


class Api:
    """Stands in for the platforms and records every call."""
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, method, url, params=None, headers=None, data=None, form=None, body=None, timeout=60):
        self.calls.append((method, url, params, headers, form, body))
        for part, a in self.answers:
            if part in url:
                return (a(form or body or {}) if callable(a) else a), {"Location": "https://up/yt"}
        raise AssertionError(url)


def use(monkeypatch, answers, **tokens):
    api = Api(answers)
    monkeypatch.setattr(http, "request", api)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    for k, v in tokens.items():
        http.save(k + "_token", {"access_token": "tok", "until": 9e12, **v})
    return api


def test_youtube_upload(clip, monkeypatch):
    api = use(monkeypatch, [("upload/youtube", {}), ("up/yt", {"id": "abc"})], youtube={})
    pid = publish.schedule(clip, "youtube", time.time() - 1)
    publish.publish_due()
    p = db.get("posts", pid)
    assert p["url"] == "https://www.youtube.com/shorts/abc" and api.calls[0][5]["status"]["privacyStatus"] == "private"


def test_tiktok_inbox_and_direct(clip, monkeypatch):
    ok = {"error": {"code": "ok"}}
    api = use(monkeypatch, [("inbox/video/init", {**ok, "data": {"publish_id": "p1", "upload_url": "https://up/tt"}}), ("up/tt", {}), ("status/fetch", {**ok, "data": {"status": "SEND_TO_USER_INBOX"}}),
                            ("creator_info", {**ok, "data": {"privacy_level_options": ["SELF_ONLY"]}})], tiktok={})
    pid = publish.schedule(clip, "tiktok", time.time() - 1)
    publish.publish_due()
    assert db.get("posts", pid)["status"] == "published"
    db.update("clips", clip, status="approved")
    db.execute("DELETE FROM posts")
    db.save_settings({"tiktok_mode": "direct", "privacy": "public"})
    pid = publish.schedule(clip, "tiktok", time.time() - 1)
    publish.publish_due()
    assert db.get("posts", pid)["status"] == "failed" and "does not allow" in db.get("posts", pid)["error"]


def test_meta_reels(clip, monkeypatch):
    meta = {"page_id": "9", "ig_id": "8"}
    api = use(monkeypatch, [("rupload", {}), ("/media_publish", {"id": "m1"}), ("8/media", {"id": "c1", "uri": "https://rupload/ig"}), ("/c1", {"status_code": "FINISHED"}), ("/m1", {"permalink": "https://www.instagram.com/reel/x"}),
                            ("9/video_reels", lambda f: {"video_id": "v1", "upload_url": "https://rupload/fb"})], meta=meta)
    a = publish.schedule(clip, "instagram", time.time() - 1)
    b = publish.schedule(clip, "facebook", time.time() - 1)
    publish.publish_due()
    assert db.get("posts", a)["status"] == "failed" and not any("8/media" in c[1] for c in api.calls)      # private is not possible there
    assert db.get("posts", b)["status"] == "published" and api.calls[-1][4]["video_state"] == "DRAFT"
    db.save_settings({"privacy": "public"})
    publish.schedule(clip, "instagram", time.time() - 1)
    publish.publish_due()
    assert db.get("posts", a)["url"] == "https://www.instagram.com/reel/x"


def test_oauth_state_and_private_files(monkeypatch):
    http.save("youtube", {"client_id": "i", "client_secret": "s"})
    url = oauth.start("youtube", "http://127.0.0.1/oauth/callback")
    assert "code_challenge=" in url and "client_secret" not in url
    with pytest.raises(ValueError):
        oauth.finish("wrong", "code")
    use(monkeypatch, [("oauth2.googleapis", {"access_token": "a", "refresh_token": "r", "expires_in": 3600})])
    state = dict(x.split("=") for x in url.split("?")[1].split("&"))["state"]
    assert oauth.finish(state, "code") == "youtube" and oauth.connected("youtube")
    assert_private(config.dirs()["credentials"] / "youtube_token.json")


# ---- discovery

FEED = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"><entry>
<yt:videoId>vid12345678</yt:videoId><title>New one</title><author><name>Chan</name></author><published>2026-12-20T10:00:00+00:00</published>
<media:group><media:community><media:statistics views="5000"/></media:community></media:group></entry></feed>"""


def test_youtube_feed_creator_and_dedupe(monkeypatch):
    monkeypatch.setattr(http, "request", lambda *a, **k: (FEED, {}))
    cid = discovery.add_creator("youtube", "UC" + "a" * 22, "permission", "email of 1 Dec")
    assert discovery.check_creator(db.get("creators", cid)) == 1
    assert discovery.check_creator(db.get("creators", cid)) == 0
    v = db.one("SELECT * FROM videos")
    assert v["status"] == "needs_footage" and v["rights"] == "permission" and v["credit"] == "Chan" and v["views"] == 5000
    with pytest.raises(ValueError):
        discovery.add_creator("youtube", "UC" + "a" * 22)


def test_one_broken_source_does_not_stop_the_rest(monkeypatch):
    db.insert("creators", platform="twitch", handle="x", name="x", external_id="1")
    db.insert("creators", platform="youtube", handle="y", name="y", external_id="UC" + "b" * 22)
    monkeypatch.setattr(http, "request", lambda *a, **k: (FEED, {}))
    r = discovery.run()
    assert r["new"] == 1 and len(r["problems"]) == 1


def test_parsers():
    assert youtube.seconds("PT1H2M3S") == 3723 and youtube.seconds("P1DT1S") == 86401 and twitch.seconds("3h8m33s") == 11313
    m = youtube.moments([{"textDisplay": "3:42 killed me, also 1:02:03", "likeCount": 10}, {"textDisplay": "3:42"}])
    assert [x["t"] for x in m] == [222, 3723] and m[0]["weight"] > m[1]["weight"]


def test_inbox_waits_for_copy_and_flags_bad_files():
    box = config.dirs()["inbox"]
    (box / "a.mp4").write_bytes(b"junk")
    assert discovery.scan_inbox() == 0 and (box / "a.mp4").exists()
    os.utime(box / "a.mp4", (1, 1))
    assert discovery.scan_inbox() == 0 and (box / "a.mp4.rejected").exists()


# ---- learning

def _results(n, good_hook=True):
    r = np.random.default_rng(3)
    now = time.time()
    for i in range(n):
        h = float(r.random())
        c = db.insert("clips", video_id=1, features={"hook": h, "standalone": .5}, plan={"style": "bold" if h > .5 else "clean"}, duration=35 if h > .5 else 55, status="published")
        p = db.insert("posts", clip_id=c, platform="youtube", due=0, status="published", published=now - 5 * 86400)
        db.insert("metrics", post_id=p, at=now, views=int(100 * 10 ** (2 * h)), likes=int(20 * h * 10 ** (2 * h)), comments=1, shares=1, retention=.3 + .5 * h)


def test_learning_needs_evidence_then_moves_gently():
    _results(5)
    assert learn.update()["ready"] is False
    _results(20)
    l = learn.update()
    w = config.DEFAULTS["weights"]
    assert w["hook"] < l["weights"]["hook"] < 2 * w["hook"] and abs(sum(l["weights"].values()) - 1) < .01
    assert l["style"] == "bold" and l["length"] == "30-40"
    assert learn.apply(db.settings())["style_hint"] == "bold"
    db.save_settings({"use_learning": False})
    assert "style_hint" not in learn.apply(db.settings())


# ---- dashboard API

def test_api_edit_approve_schedule(web, clip):
    db.update("clips", clip, status="review")
    assert web.patch(f"/api/clips/{clip}", json={"title": "New"}).json() == {"ok": True}
    assert web.post(f"/api/clips/{clip}/approve").status_code == 200
    r = web.post(f"/api/clips/{clip}/schedule", json={"platforms": ["export"], "due": time.time() - 1})
    assert r.status_code == 200
    server.tick({})
    assert web.get("/api/posts").json()[0]["status"] == "published"
    pid = r.json()["posts"][0]
    assert web.post(f"/api/posts/{pid}/metrics", json={"views": 10, "likes": ""}).status_code == 200
    assert web.post(f"/api/posts/{pid}/metrics", json={"likes": 3}).status_code == 400
    assert web.patch(f"/api/clips/{clip}", json={"hook": "x"}).status_code == 400


def test_api_caption_edit_queues_render(web, clip):
    db.update("clips", clip, status="review")
    r = web.patch(f"/api/clips/{clip}", json={"hook": "New hook", "style": "clean"}).json()
    assert db.get("jobs", r["job"])["kind"] == "render"
    c = db.get("clips", clip)
    assert c["plan"]["hook"] == "New hook" and c["plan"]["style"] == "clean" and c["status"] == "rendering"


def test_api_blocks_other_websites_and_hides_keys(web):
    assert web.get("/api/clips", headers={"Host": "evil.com"}).status_code == 403
    assert web.post("/api/discover", headers={"Origin": "https://evil.com"}).status_code == 403
    web.put("/api/keys/twitch", json={"client_id": "abc", "client_secret": "topsecret"})
    s = web.get("/api/settings")
    assert s.json()["keys"]["twitch"] is True and "topsecret" not in s.text
    assert web.get("/../config.py").status_code in (200, 404) and "DEFAULTS" not in web.get("/%2e%2e/%2e%2e/config.py").text


def test_api_settings_validation(web):
    put = lambda **k: web.put("/api/settings", json=k).status_code
    assert put(clip_min_s=70) == 400 and put(timezone="Mars/One") == 400 and put(post_hours=[25]) == 400 and put(nope=1) == 400 and put(min_score="a") == 400
    assert put(clip_max_s=50, post_hours=[9, 18], timezone="America/New_York") == 200
    assert put(approval_mode=False) == 400                      # not before a person has approved some clips
    for i in range(3):
        db.log("review", f"clip {i} approved by you")
    assert put(approval_mode=False) == 200


def test_api_rights_are_needed_to_clip(web, home):
    v = db.insert("videos", platform="file", external_id="q", title="q", file=str(home / "x.mp4"), status="ready")
    assert web.post(f"/api/videos/{v}/clip").status_code == 400
    assert web.patch(f"/api/videos/{v}", json={"rights": "licensed", "rights_note": ""}).status_code == 400
    assert web.patch(f"/api/videos/{v}", json={"rights": "owned"}).status_code == 200
    assert web.post(f"/api/videos/{v}/clip").status_code == 200
    assert web.get("/api/overview").json()["jobs"][0]["kind"] == "clip"


def assert_private(path):
    """Only this person's account (and the system) may read the file with the tokens."""
    if os.name != "nt":
        assert os.stat(path).st_mode & 0o077 == 0
        return
    acl = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Acl -LiteralPath '{path}').Sddl"], capture_output=True, text=True, check=True,
                         env={k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}).stdout
    assert "D:" in acl and not [w for w in (";WD)", ";BU)", ";AU)") if w in acl], acl      # Everyone, Users, Authenticated Users
