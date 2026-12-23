"""Dashboard API, background worker and scheduler. Listens on this computer only."""
from __future__ import annotations
import json, shutil, threading, time, urllib.parse
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from . import config, db, discovery, http, learn, media, pipeline, publish, rights, styles
from .publish import oauth

app = FastAPI(title="Clipper")
WEB = Path(__file__).parent / "web" / "dist"
LOCAL = {"127.0.0.1", "localhost", "::1", "testserver"}
BAD = (ValueError, rights.NotAuthorized, http.NotConnected, http.ApiError, http.Unreachable, KeyError, TypeError)


@app.middleware("http")
async def only_this_computer(req: Request, call):
    """Refuses requests that other websites make through the browser, including by DNS rebinding."""
    host = urllib.parse.urlsplit("//" + req.headers.get("host", "")).hostname
    origin = req.headers.get("origin")
    if host not in LOCAL or (origin and urllib.parse.urlsplit(origin).netloc != req.headers.get("host")) or req.headers.get("sec-fetch-site") == "cross-site" and req.method != "GET":
        return JSONResponse({"detail": "not allowed"}, 403)
    return await call(req)


async def _user_error(req, e):
    return JSONResponse({"detail": str(e).strip("'\"")}, 400)

for _e in BAD:
    app.add_exception_handler(_e, _user_error)


def row(table, id_):
    r = db.get(table, id_)
    if not r:
        raise HTTPException(404, f"no such {table[:-1]}")
    return r


def queue(kind, ref=None, **args):
    same = db.one("SELECT id FROM jobs WHERE kind=? AND ref IS ? AND status IN('queued','running')", kind, ref)
    return same["id"] if same else db.insert("jobs", kind=kind, ref=ref, args=args)


@app.get("/api/overview")
def overview():
    count = lambda q, *a: db.one("SELECT COUNT(*) n FROM " + q, *a)["n"]
    month = time.time() - 30 * 86400
    cost = db.one("SELECT COALESCE(SUM(seconds),0) s, COALESCE(SUM(amount),0) a FROM costs WHERE at>?", month)
    return {"creators": count("creators WHERE active=1"), "videos": count("videos"), "review": count("clips WHERE status='review'"), "approved": count("clips WHERE status='approved'"),
            "scheduled": count("posts WHERE status='scheduled'"), "published": count("posts WHERE status='published'"), "attention": count("posts WHERE status IN('failed','unknown')") + count("clips WHERE status IN('error','failed_qc')"),
            "jobs": db.query("SELECT * FROM jobs WHERE status IN('queued','running') ORDER BY id"), "compute_hours": round(cost["s"] / 3600, 2), "cost": round(cost["a"], 2),
            "disk_gb": round(sum(f.stat().st_size for f in config.HOME.rglob("*") if f.is_file()) / 1e9, 2), "encoder": media.encoder()[0], "approval_mode": db.settings()["approval_mode"]}


@app.get("/api/creators")
def creators():
    return db.query("SELECT c.*, (SELECT COUNT(*) FROM videos v WHERE v.creator_id=c.id) videos FROM creators c ORDER BY id DESC")


@app.post("/api/creators")
def add_creator(b: dict):
    cid = discovery.add_creator(b["platform"], b["handle"], b.get("rights", "unverified"), b.get("rights_note", ""))
    queue("creator", cid)
    return {"id": cid}


@app.patch("/api/creators/{cid}")
def edit_creator(cid: int, b: dict):
    c = row("creators", cid)
    v = {k: b[k] for k in ("active", "rights", "rights_note") if k in b}
    if "rights" in v:
        rights.validate(v["rights"], v.get("rights_note", c["rights_note"]), c["name"] or c["handle"])
    if v:
        db.update("creators", cid, **v)
    return row("creators", cid)


@app.delete("/api/creators/{cid}")
def remove_creator(cid: int):
    row("creators", cid)
    db.execute("UPDATE videos SET creator_id=NULL WHERE creator_id=?", cid)
    db.execute("DELETE FROM creators WHERE id=?", cid)
    return {"ok": True}


@app.get("/api/videos")
def videos():
    return db.query("SELECT v.*, c.name creator, (SELECT COUNT(*) FROM clips k WHERE k.video_id=v.id) clips FROM videos v LEFT JOIN creators c ON c.id=v.creator_id ORDER BY v.file IS NULL, v.trending DESC, v.id DESC LIMIT 300")


@app.patch("/api/videos/{vid}")
def edit_video(vid: int, b: dict):
    v = row("videos", vid)
    n = {k: b.get(k, v[k]) for k in ("rights", "rights_note", "credit")}
    rights.validate(n["rights"], n["rights_note"] or "", n["credit"] or "")
    db.update("videos", vid, **n)
    return row("videos", vid)


@app.post("/api/videos/upload")
def upload(file: UploadFile, title: str = "", basis: str = "unverified", note: str = "", credit: str = "", video_id: int | None = None):
    rights.validate(basis, note, credit)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in discovery.VIDEO:
        raise ValueError(f"{ext or 'this file type'} is not a supported video format")
    if video_id:
        row("videos", video_id)
    tmp = config.dirs()["sources"] / f"upload-{time.time_ns()}{ext}"
    try:
        with open(tmp, "wb") as o:
            shutil.copyfileobj(file.file, o, 1 << 20)
        return {"id": pipeline.import_file(tmp, title or Path(file.filename).stem, basis, note, credit, video_id=video_id, move=True)}
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/videos/link")
def link(b: dict):
    rights.validate(b["rights"], b.get("note", ""), b.get("credit", ""))
    return {"job": queue("link", None, **{k: b.get(k, "") for k in ("url", "title", "rights", "note", "credit")})}


@app.post("/api/videos/{vid}/clip")
def make(vid: int, b: dict | None = None):
    v = row("videos", vid)
    rights.require(v)
    if not v["file"]:
        raise ValueError("attach the footage first")
    return {"job": queue("clip", vid, count=(b or {}).get("count"))}


@app.get("/api/clips")
def clips():
    out = db.query("SELECT k.*, v.title video, v.rights FROM clips k JOIN videos v ON v.id=k.video_id ORDER BY k.id DESC LIMIT 300")
    for c in out:
        p = c.pop("plan") or {}
        c.update(hook=p.get("hook"), style=p.get("style"), captions=" ".join(w["w"] for w in p.get("words", [])))
    return out


@app.patch("/api/clips/{cid}")
def edit_clip(cid: int, b: dict):
    c = row("clips", cid)
    if c["status"] in ("rendering", "published"):
        raise ValueError(f"a clip that is {c['status']} cannot be edited")
    pipeline.edit_clip(cid, b)
    if set(b) - {"title", "description", "hashtags"}:  # the picture changed: render and review again
        db.update("clips", cid, status="rendering")
        return {"job": queue("render", cid)}
    return {"ok": True}


@app.post("/api/clips/{cid}/{action}")
def clip_action(cid: int, action: str, b: dict | None = None):
    c, b = row("clips", cid), b or {}
    if action == "approve":
        publish.approve(cid)
    elif action == "reject":
        if db.one("SELECT id FROM posts WHERE clip_id=? AND status IN('publishing','published')", cid):
            raise ValueError("this clip is already published")
        db.execute("DELETE FROM posts WHERE clip_id=? AND status='scheduled'", cid)
        db.update("clips", cid, status="rejected")
    elif action == "restore" and c["status"] == "rejected":
        db.update("clips", cid, status="failed_qc" if not c["qc"] or c["qc"]["status"] == "fail" else "review")
    elif action == "regenerate":
        if c["status"] in ("rendering", "published"):
            raise ValueError(f"a clip that is {c['status']} cannot be made again")
        db.update("clips", cid, status="rendering")
        return {"job": queue("render", cid)}
    elif action == "schedule":
        return {"posts": [publish.schedule(cid, p, b.get("due")) for p in b["platforms"]]}
    else:
        raise ValueError("unknown action")
    return {"ok": True}


@app.get("/api/clips/{cid}/{kind}")
def clip_file(cid: int, kind: str, download: bool = False):
    c = row("clips", cid)
    f = c["file"] if kind == "video" else c["thumb"] if kind == "thumb" else None
    if not f or not Path(f).exists():
        raise HTTPException(404, "not rendered yet")
    return FileResponse(f, filename=f"clip_{cid:04d}.mp4" if download else None, headers={"Cache-Control": "no-cache"})


@app.get("/api/posts")
def posts():
    return db.query("""SELECT p.*, k.title, k.score, k.duration, m.views, m.likes, m.comments, m.shares, m.watch_s, m.retention, m.followers FROM posts p JOIN clips k ON k.id=p.clip_id
                       LEFT JOIN metrics m ON m.id=(SELECT id FROM metrics WHERE post_id=p.id ORDER BY at DESC LIMIT 1) ORDER BY p.due DESC LIMIT 300""")


@app.patch("/api/posts/{pid}")
def move_post(pid: int, b: dict):
    p = row("posts", pid)
    if b.get("status") == "published" and p["status"] == "unknown":
        db.update("posts", pid, status="published", url=b.get("url"), error=None)
        db.update("clips", p["clip_id"], status="published")
    elif "due" in b and p["status"] in ("scheduled", "failed", "unknown"):
        db.update("posts", pid, due=float(b["due"]), status="scheduled", attempts=0, error=None)
    else:
        raise ValueError("this post cannot be changed")
    return row("posts", pid)


@app.delete("/api/posts/{pid}")
def cancel(pid: int):
    if not db.execute("DELETE FROM posts WHERE id=? AND status IN('scheduled','failed')", pid):
        raise ValueError("only posts that are waiting or failed can be removed")
    return {"ok": True}


@app.post("/api/posts/{pid}/metrics")
def add_metrics(pid: int, b: dict):
    """Numbers typed in by hand, for platforms without API access."""
    if row("posts", pid)["status"] != "published":
        raise ValueError("this post is not published")
    v = {k: float(b[k]) for k in ("views", "likes", "comments", "shares", "watch_s", "retention", "followers") if b.get(k) not in (None, "")}
    if "views" not in v or any(x < 0 for x in v.values()):
        raise ValueError("views is required, and numbers cannot be negative")
    db.insert("metrics", post_id=pid, at=time.time(), **v)
    return {"ok": True}


@app.get("/api/analytics")
def analytics():
    return {"history": db.query("SELECT m.at, m.views, m.post_id, p.platform FROM metrics m JOIN posts p ON p.id=m.post_id ORDER BY m.at"), "learned": db.settings()["learned"],
            "ready_posts": len(learn.rows()), "needed": learn.MIN_POSTS,
            "costs": db.query("SELECT date(at,'unixepoch') day, SUM(seconds) seconds, SUM(amount) amount FROM costs GROUP BY day ORDER BY day DESC LIMIT 30")}


@app.post("/api/learn")
def learn_now():
    return learn.update()


@app.delete("/api/learn")
def forget():
    db.save_settings({"learned": {}})
    return {"ok": True}


@app.get("/api/logs")
def logs():
    return db.query("SELECT * FROM logs ORDER BY id DESC LIMIT 300")


@app.get("/api/settings")
def get_settings():
    con = {p: {"connected": oauth.connected(p)} for p in publish.PUBLISH}
    src = {p: bool(http.load(p)) for p in ("youtube", "twitch", "kick", "tiktok", "meta")}
    return {"settings": db.settings(), "defaults": config.DEFAULTS, "platforms": con, "keys": src, "rights": rights.AUTHORIZED, "styles": list(styles.STYLES), "inbox": str(config.dirs()["inbox"])}


@app.put("/api/settings")
def put_settings(b: dict):
    from zoneinfo import ZoneInfo
    for k, v in b.items():
        d = config.DEFAULTS.get(k)
        if d is None:
            raise ValueError(f"unknown setting {k}")
        if type(d) is not type(v) and not (isinstance(d, (int, float)) and isinstance(v, (int, float)) and not isinstance(d, bool) and not isinstance(v, bool)):
            raise ValueError(f"{k} has the wrong type")
    m = {**db.settings(), **b}
    if not 10 <= m["clip_min_s"] < m["clip_max_s"] <= 180:
        raise ValueError("clip length must be between 10 and 180 seconds, with the minimum below the maximum")
    if not all(isinstance(h, int) and 0 <= h < 24 for h in m["post_hours"]) or m["privacy"] not in ("private", "unlisted", "public") or m["style"] not in ("auto", *styles.STYLES):
        raise ValueError("one of the values is not valid")
    try:
        ZoneInfo(m["timezone"])
    except Exception:
        raise ValueError("unknown timezone, use a name like America/New_York") from None
    if b.get("approval_mode") is False and db.one("SELECT COUNT(*) n FROM logs WHERE area='review' AND message LIKE '%approved by you'")["n"] < 3:
        raise ValueError("approve at least 3 clips yourself before turning approval mode off")
    db.save_settings(b)
    return db.settings()


@app.put("/api/keys/{name}")
def put_keys(name: str, b: dict):
    if name not in ("youtube", "twitch", "kick", "tiktok", "meta"):
        raise ValueError("unknown platform")
    http.save(name, {**http.load(name), **{k: str(v).strip() for k, v in b.items() if k in ("client_id", "client_secret", "api_key") and str(v).strip()}})
    return {"ok": True}


@app.delete("/api/keys/{name}")
def drop_keys(name: str):
    for n in (oauth.account(name), oauth.account(name) + "_token"):
        if n.replace("_token", "") in ("youtube", "twitch", "kick", "tiktok", "meta"):
            (config.dirs()["credentials"] / f"{n}.json").unlink(missing_ok=True)
    return {"ok": True}


def _redirect(req):
    return f"http://{req.headers['host']}/oauth/callback"


@app.get("/oauth/start/{platform}")
def oauth_start(platform: str, req: Request):
    return RedirectResponse(oauth.start(oauth.account(platform), _redirect(req)))


@app.get("/oauth/callback")
def oauth_done(state: str = "", code: str = "", error: str = ""):
    if error or not code:
        return RedirectResponse("/#settings")
    p = oauth.finish(state, code)
    db.log("publish", f"{p} connected")
    return RedirectResponse("/#settings")


@app.post("/api/discover")
def discover():
    return {"job": queue("discover")}


@app.get("/{path:path}")
def web(path: str):
    f = (WEB / path).resolve()
    if path and f.is_file() and WEB.resolve() in f.parents:
        return FileResponse(f)
    if path.startswith("api/"):
        raise HTTPException(404)
    i = WEB / "index.html"
    return FileResponse(i, headers={"Cache-Control": "no-cache"}) if i.exists() else HTMLResponse("Build the dashboard first: cd clipper/web && npm install && npm run build")


# ---- background work

def run_job(j):
    k, ref, a = j["kind"], j["ref"], j["args"]
    if k == "clip":
        discovery.add_engagement(db.get("videos", ref))
        pipeline.make_clips(ref, a.get("count"))
        publish.auto_queue()
    elif k == "render":
        pipeline.render_clip(ref)
    elif k == "discover":
        discovery.run()
    elif k == "creator":
        c = db.get("creators", ref)
        if c:
            discovery.check_creator(c)
    elif k == "link":
        discovery.import_url(a["url"], a["title"], a["rights"], a["note"], a["credit"])


def work_once() -> bool:
    j = db.one("SELECT * FROM jobs WHERE status='queued' ORDER BY kind IN('clip'), id LIMIT 1")   # quick jobs first
    if not j:
        return False
    db.update("jobs", j["id"], status="running", started=time.time())
    try:
        run_job(j)
        db.update("jobs", j["id"], status="done", finished=time.time())
    except Exception as e:
        db.update("jobs", j["id"], status="failed", error=str(e), finished=time.time())
        db.log("worker", f"{j['kind']} {j['ref'] or ''}: {e}", "error")
    return True


def tick(state, now=None):
    """One scheduler step. Every part is protected, so one failure never stops the rest."""
    now, st = now or time.time(), db.settings()

    def every(name, seconds, fn):
        if now - state.get(name, 0) >= seconds:
            state[name] = now
            try:
                fn()
            except Exception as e:
                db.log("scheduler", f"{name}: {e}", "error")
    every("publish", 20, publish.publish_due)
    every("inbox", 60, discovery.scan_inbox)
    every("monitor", max(5, st["monitor_interval_min"]) * 60, lambda: queue("discover"))
    every("metrics", 6 * 3600, lambda: publish.fetch_metrics() and learn.update())
    if st["auto_process"]:
        for v in db.query("SELECT id FROM videos WHERE status='ready' AND file IS NOT NULL AND rights!='unverified'"):
            queue("clip", v["id"])


def serve(port):
    import uvicorn
    db.execute("UPDATE jobs SET status='queued' WHERE status='running'")       # carry on after a crash
    db.execute("UPDATE videos SET status='ready' WHERE status='processing'")
    for c in db.query("SELECT id FROM clips WHERE status='rendering'"):
        queue("render", c["id"])
    publish.recover()

    def loop(fn, pause):
        while True:
            try:
                busy = fn()
            except Exception as e:
                print("[loop]", e, flush=True); busy = False
            if not busy:
                time.sleep(pause)
    state = {"metrics": time.time() - 6 * 3600 + 120}
    threading.Thread(target=loop, args=(work_once, 2), daemon=True).start()
    threading.Thread(target=loop, args=(lambda: tick(state), 5), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
