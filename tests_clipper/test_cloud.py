"""Hosted mode: sign-in, resumable uploads, automation control, isolated jobs, cleanup, safe storage."""
import json, sqlite3, time
import pytest
from fastapi.testclient import TestClient
from clipper import auth, cleanup, config, db, discovery, http, persist, publish, server

PW = "correct horse battery"


@pytest.fixture
def cloud(home, monkeypatch):
    monkeypatch.setenv("CLIPPER_CLOUD", "1"); monkeypatch.setenv("CLIPPER_PASSWORD", PW)
    monkeypatch.setattr(config, "CLOUD", True)
    auth._fails.clear(); server.STOP.clear(); auth.init()
    return TestClient(server.app, base_url="https://clips.example.app")


@pytest.fixture
def me(cloud):
    assert cloud.post("/api/login", json={"password": PW}).status_code == 200
    return cloud


def test_everything_private_needs_a_session(cloud):
    for path in ("clips", "overview", "settings", "clips/1/video", "jobs", "logs"):
        assert cloud.get("/api/" + path).status_code == 401
    assert cloud.post("/api/automation/running").status_code == 401 and cloud.get("/oauth/start/youtube").status_code == 401
    assert cloud.get("/healthz").status_code == 200 and cloud.get("/api/session").json() == {"password": True, "signed_in": False, "cloud": True}
    assert cloud.get("/openapi.json").headers["content-type"].startswith("text/html")      # no API listing


def test_login_cookie_and_logout(cloud):
    r = cloud.post("/api/login", json={"password": PW})
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "secure" in c and "samesite=lax" in c
    token = cloud.cookies[server.COOKIE]
    assert token not in json.dumps(db.query("SELECT * FROM sessions")) and PW not in json.dumps(http.load("account"))
    assert cloud.get("/api/clips").status_code == 200
    cloud.post("/api/logout"); cloud.cookies.set(server.COOKIE, token)
    assert cloud.get("/api/clips").status_code == 401                 # the old cookie is worthless


def test_wrong_passwords_are_slowed_down(cloud):
    codes = [cloud.post("/api/login", json={"password": "x"}, headers={"x-forwarded-for": f"{i}.1.1.1, 9.9.9.9"}).status_code for i in range(6)]
    assert codes == [400] * 5 + [429]                                 # a made-up first address does not help
    assert cloud.post("/api/login", json={"password": PW}, headers={"x-forwarded-for": "8.8.8.8"}).status_code == 200


def test_other_sites_cannot_act(me):
    assert me.post("/api/automation/running", headers={"origin": "https://evil.example"}).status_code == 403
    assert me.post("/api/automation/running", headers={"origin": "https://clips.example.app"}).status_code == 200


def test_password_change_and_reset(me, monkeypatch):
    other = TestClient(server.app, base_url="https://clips.example.app"); other.post("/api/login", json={"password": PW})
    assert me.post("/api/password", json={"old": "nope", "new": "another long one"}).status_code == 400
    assert me.post("/api/password", json={"old": PW, "new": "short"}).status_code == 400
    assert me.post("/api/password", json={"old": PW, "new": "another long one"}).status_code == 200
    assert me.get("/api/clips").status_code == 200 and other.get("/api/clips").status_code == 401
    auth.init()                                                       # a restart keeps the changed password
    auth.login("another long one", "a")
    monkeypatch.setenv("CLIPPER_PASSWORD", "reset from the host"); auth.init()
    auth.login("reset from the host", "a")
    assert me.get("/api/clips").status_code == 401


def test_cloud_refuses_to_start_without_password(home, monkeypatch):
    monkeypatch.setenv("CLIPPER_CLOUD", "1"); monkeypatch.delenv("CLIPPER_PASSWORD", raising=False)
    with pytest.raises(SystemExit):
        auth.init()


def test_oauth_uses_the_public_address(me):
    me.put("/api/keys/youtube", json={"client_id": "i", "client_secret": "s"})
    u = me.get("/oauth/start/youtube", follow_redirects=False).headers["location"]
    assert "redirect_uri=https%3A%2F%2Fclips.example.app%2Foauth%2Fcallback" in u
    assert TestClient(server.app, base_url="https://clips.example.app").get("/oauth/callback?state=x&code=y").status_code == 400


def test_upload_in_pieces_survives_interruptions(me, monkeypatch):
    data = bytes(range(256)) * 40
    u = me.post("/api/uploads", json={"name": "a.mp4", "size": len(data), "rights": "owned"}).json()["id"]
    put = lambda at, b: me.put(f"/api/uploads/{u}?offset={at}", content=b)
    assert put(0, data[:5000]).json()["offset"] == 5000
    assert put(0, data[:5000]).status_code == 409                     # sent again after a lost answer
    assert me.post(f"/api/uploads/{u}/finish").status_code == 409
    assert me.get(f"/api/uploads/{u}").json()["offset"] == 5000
    assert put(5000, data[5000:] + b"x").status_code == 409           # more than announced
    assert put(5000, data[5000:]).status_code == 200
    job = me.post(f"/api/uploads/{u}/finish").json()["job"]
    got = {}
    monkeypatch.setattr(server.pipeline, "import_file", lambda f, *a, **k: got.update(data=f.read_bytes(), a=a))
    server.work_once(lambda j: server.do_job(j["id"]))
    assert db.get("jobs", job)["status"] == "done" and got["data"] == data and got["a"][0] == "a"
    assert not list(config.dirs()["sources"].iterdir())
    assert me.get("/api/uploads/..%2f..%2fx").status_code == 404 and me.post("/api/uploads", json={"name": "a.exe", "size": 5}).status_code == 400


def test_links(me, monkeypatch):
    monkeypatch.setattr(http, "get", lambda *a, **k: {"title": "A talk"})
    add = lambda url, rights="owned": me.post("/api/videos/link", json={"url": url, "rights": rights})
    r = add("https://youtu.be/dQw4w9WgXcQ?t=3").json()
    v = db.get("videos", r["video"])
    assert r["needs_footage"] and v["title"] == "A talk" and v["status"] == "needs_footage"
    assert add("https://www.youtube.com/watch?app=x&v=dQw4w9WgXcQ").json()["video"] == v["id"]
    assert add("https://www.tiktok.com/@a/video/1").status_code == 400 and add("https://x.org/a.mp4", "unverified").status_code == 400
    assert "job" in add("https://archive.org/a.mp4").json()
    assert "id=1AbCdEfGhIjKlMnOpQrStUv&" in discovery.direct("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUv/view?usp=sharing")
    assert discovery.direct("https://www.dropbox.com/scl/fi/x/a.mp4?rlkey=k&dl=0").endswith("rlkey=k&dl=1")


def test_links_cannot_reach_the_server_itself(cloud):
    for u in ("https://127.0.0.1/a.mp4", "https://169.254.169.254/latest", "https://[::1]/a.mp4", "http://example.com/a.mp4", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            discovery._public(u)


def test_pause_holds_automation_but_not_you(me, clip, monkeypatch):
    ran, sent = [], []
    monkeypatch.setitem(publish.PUBLISH, "export", lambda c, st, s: sent.append(c["id"]) or ("x", "y"))
    run = lambda j: (ran.append(j["kind"]), db.update("jobs", j["id"], status="done"))
    me.post("/api/automation/paused")
    server.queue("discover", auto=True)
    assert not server.work_once(run)
    server.queue("clip", 1)
    assert server.work_once(run) and ran == ["clip"]
    pid = publish.schedule(clip, "export", time.time() + 90)
    db.update("posts", pid, due=time.time() - 7200)
    server.tick({})
    assert not sent and db.get("posts", pid)["status"] == "scheduled"
    assert me.post("/api/automation/running").json()["moved"] == 1 and db.get("posts", pid)["due"] > time.time()
    assert server.work_once(run) and ran == ["clip", "discover"]
    me.post("/api/automation/paused")
    me.patch(f"/api/posts/{pid}", json={"due": time.time()})          # "Post now"
    server.tick({})
    assert sent == [clip]


def test_budget_stops_automation(me):
    me.put("/api/settings", json={"monthly_budget": 5, "hourly_compute_cost": 1.0, "automation": "running"})
    assert server.automatic()
    db.cost("render", 6 * 3600)
    assert not server.automatic() and me.get("/api/overview").json()["over_budget"]
    assert me.put("/api/settings", json={"monthly_budget": -1}).status_code == 400


def test_job_that_dies_is_reported(home):
    v = db.insert("videos", platform="file", external_id="z", title="z", status="processing")
    j = db.insert("jobs", kind="clip", ref=v, status="running")
    server._broken(db.get("jobs", j), "gone")
    assert db.get("videos", v)["status"] == "error"


def test_isolated_job_runs_and_reports(home, monkeypatch):
    monkeypatch.setenv("CLIPPER_HOME", str(home))
    j = server.queue("import", None, file=str(home / "none.mp4"), title="t", rights="owned", note="", credit="", video_id=None)
    server.work_once()
    assert db.get("jobs", j)["status"] == "failed" and "could not be read" in db.get("jobs", j)["error"]


def test_stopping_a_running_job(home, monkeypatch):
    class P:                                                          # a job that never ends by itself
        pid, returncode, done = 999999999, -15, False
        def __init__(s, *a, **k): pass
        def poll(s): return -15 if s.done else None
        def wait(s, *a): s.done = True
    monkeypatch.setattr(server.subprocess, "Popen", P)
    monkeypatch.setattr(server.os, "killpg", lambda *a: None)
    v = db.insert("videos", platform="file", external_id="z", title="z", status="processing")
    j = server.queue("clip", v)
    server.CANCEL.add(j)
    server.work_once()
    assert db.get("jobs", j)["status"] == "cancelled" and db.get("videos", v)["error"] == "Stopped by you"


def test_restart_continues_without_extra_clips(home, monkeypatch):
    monkeypatch.setattr(server.threading, "Thread", lambda **k: type("T", (), {"start": lambda s: None, "join": lambda s, t: None})())
    v = db.insert("videos", platform="file", external_id="z", title="z", status="processing")
    t = time.time() - 50
    j = db.insert("jobs", kind="clip", ref=v, status="running", started=t, attempts=1, args={"count": 3})
    c = db.insert("clips", video_id=v, status="rendering")
    k = db.insert("jobs", kind="link", status="running", attempts=3)
    server.start()
    assert db.get("jobs", j)["status"] == "queued" and db.get("jobs", j)["args"]["count"] == 2
    assert db.one("SELECT * FROM jobs WHERE kind='render'")["ref"] == c and db.get("jobs", k)["status"] == "failed"
    assert server.queue("clip", v, auto=True) == j                    # the scheduler must not add the same video again


def test_cleanup_keeps_what_matters(home, clip):
    d = config.dirs()
    w = d["work"] / "1"; (w / "clip1").mkdir(parents=True)
    for f in ("words-1.json", "a16.wav", "passage.mp4", "clip1/raw.wav"):
        (w / f).write_bytes(b"x" * 1000)
    (d["uploads"] / "a.part").write_bytes(b"x")
    j = db.insert("jobs", kind="render", status="running")
    assert cleanup.run() == 0                                         # never under a running job
    db.update("jobs", j, status="done")
    assert cleanup.run() == 3000
    assert [f.name for f in w.iterdir()] == ["words-1.json"] and (d["uploads"] / "a.part").exists() and (home / "c.mp4").exists()
    db.save_settings({"rejected_keep_days": 7})
    db.update("clips", clip, status="rejected")
    cleanup.run()
    assert (home / "c.mp4").exists()
    cleanup.run(time.time() + 8 * 86400)
    assert not (home / "c.mp4").exists() and db.get("clips", clip)["file"] is None


def test_footage_can_be_deleted_and_attached_again(me, clip, home):
    assert me.delete("/api/videos/1/footage").json()["freed"] == 5
    v = db.get("videos", 1)
    assert v["file"] is None and v["status"] == "needs_footage"


def test_database_copy_survives_a_lost_server(home, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB", str(tmp_path / "live")); monkeypatch.setattr(persist, "_seen", None)
    db.init(); db.save_settings({"clips_per_video": 7})
    calls = []
    monkeypatch.setattr(persist, "commit", lambda: calls.append(1))
    assert persist.save() and not persist.save() and calls == [1]
    db.save_settings({"clips_per_video": 8}); persist.save()
    for f in (tmp_path / "live").iterdir():
        f.unlink()
    persist.restore()
    assert db.settings()["clips_per_video"] == 8
    assert sqlite3.connect(home / "clipper.db").execute("PRAGMA integrity_check").fetchone() == ("ok",)
    monkeypatch.setattr(persist, "allowed", lambda: False)            # another server took over
    db.save_settings({"clips_per_video": 1})
    with pytest.raises(RuntimeError):
        persist.save()


def test_nothing_is_posted_when_the_state_cannot_be_saved(home, clip, monkeypatch):
    sent = []
    monkeypatch.setitem(publish.PUBLISH, "export", lambda *a: sent.append(1))
    monkeypatch.setattr(db, "durable", lambda: (_ for _ in ()).throw(OSError("disk")))
    p = publish.schedule(clip, "export", time.time() - 1)
    publish.publish_due()
    assert not sent and db.get("posts", p)["status"] == "scheduled"


def test_older_database_is_upgraded(home):
    db.execute("DROP TABLE jobs"); db.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, kind TEXT, ref INTEGER, args TEXT DEFAULT '{}', status TEXT DEFAULT 'queued', error TEXT, created REAL, started REAL, finished REAL)")
    db.execute("INSERT INTO jobs(kind) VALUES('clip')"); db.init()
    assert db.get("jobs", 1)["attempts"] == 0


def test_local_mode_is_unchanged(home):
    web = TestClient(server.app)
    assert web.get("/api/clips").status_code == 200 and TestClient(server.app, base_url="http://clips.example.app").get("/api/clips").status_code == 403


def test_quick_jobs_do_not_wait_for_rendering(home):
    ran, run = [], lambda j: ran.append(j["kind"])
    server.queue("render", 1); server.queue("link", None, url="u")
    assert server.work_once(run, heavy=False) and not server.work_once(run, heavy=False) and ran == ["link"]
    assert server.work_once(run, heavy=True) and ran == ["link", "render"]
