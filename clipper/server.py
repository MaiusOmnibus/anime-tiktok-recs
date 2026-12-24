"""Dashboard API, background worker and scheduler.

Without a password it serves this computer only. Online (CLIPPER_CLOUD) every request needs a signed-in session."""
from __future__ import annotations
import functools, json, os, re, secrets, shutil, signal, subprocess, sys, threading, time, urllib.parse
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from . import auth, cleanup, config, db, discovery, http, importers, learn, media, persist, pipeline, publish, rights, styles
from .publish import oauth

app = FastAPI(title="Clipper", docs_url=None, redoc_url=None, openapi_url=None)
WEB = Path(__file__).parent / "web" / "dist"
LOCAL = {"127.0.0.1", "localhost", "::1", "testserver"}
STOP = threading.Event()
BAD = (ValueError, rights.NotAuthorized, http.NotConnected, http.ApiError, http.Unreachable, KeyError, TypeError)


COOKIE = "clipper_session"
OPEN = {"/api/login", "/api/session", "/healthz", "/oauth/callback"}    # the callback is protected by its one-time state value
CSP = "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


def secure(req):
    return req.headers.get("x-forwarded-proto", req.url.scheme).split(",")[0] == "https" or config.CLOUD


@app.middleware("http")
async def gate(req: Request, call):
    """Refuses requests that other websites make through the browser, and everything private without a session."""
    host = urllib.parse.urlsplit("//" + req.headers.get("host", "")).hostname
    origin, write = req.headers.get("origin"), req.method not in ("GET", "HEAD")
    if (origin and urllib.parse.urlsplit(origin).netloc != req.headers.get("host")) or req.headers.get("sec-fetch-site") == "cross-site" and write:
        return JSONResponse({"detail": "not allowed"}, 403)
    path = req.url.path
    if not auth.enabled():
        if host not in LOCAL:
            return JSONResponse({"detail": "not allowed"}, 403)
    elif path.startswith(("/api/", "/oauth/")) and path not in OPEN and not auth.check(req.cookies.get(COOKIE)):
        return JSONResponse({"detail": "sign in first"}, 401)
    if write and STOP.is_set():
        return JSONResponse({"detail": "The server is restarting. Try again in a minute."}, 503)
    r = await call(req)
    r.headers["X-Content-Type-Options"], r.headers["Referrer-Policy"], r.headers["Content-Security-Policy"] = "nosniff", "same-origin", CSP
    if secure(req):
        r.headers["Strict-Transport-Security"] = "max-age=31536000"
    if path.startswith("/api/"):
        r.headers.setdefault("Cache-Control", "no-store")
    return r


async def _user_error(req, e):
    return JSONResponse({"detail": str(e).strip("'\"")}, 400)

for _e in BAD:
    app.add_exception_handler(_e, _user_error)


def row(table, id_):
    r = db.get(table, id_)
    if not r:
        raise HTTPException(404, f"no such {table[:-1]}")
    return r


def queue(kind, ref=None, auto=False, **args):
    """`auto` jobs come from the automation and wait while it is paused. Jobs you ask for always run."""
    same = db.one("SELECT id FROM jobs WHERE kind=? AND ref IS ? AND (args=? OR ref IS NOT NULL) AND status IN('queued','running')", kind, ref, json.dumps(args))
    if same and not auto:
        db.update("jobs", same["id"], auto=0)
    return same["id"] if same else db.insert("jobs", kind=kind, ref=ref, args=args, auto=int(auto))


def spent(days=None) -> float:
    """Estimated cost since the first of this month, or of the last `days`: computing plus the idle server."""
    now = time.time()
    since = now - days * 86400 if days else time.mktime(time.strptime(time.strftime("%Y-%m-01"), "%Y-%m-%d"))
    base = db.settings()["monthly_hosting_cost"] * (now - max(since, _started(now))) / (30.4 * 86400)
    return db.one("SELECT COALESCE(SUM(amount),0) a FROM costs WHERE at>?", since)["a"] + base


def _started(now):
    r = db.one("SELECT MIN(at) t FROM logs")
    return r["t"] or now


def over_budget() -> bool:
    b = db.settings()["monthly_budget"]
    return b > 0 and spent() >= b


def automatic() -> bool:
    return db.settings()["automation"] == "running" and not over_budget()


@functools.lru_cache(1)
def _usage(minute):
    return cleanup.usage()


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/api/session")
def session(req: Request):
    return {"password": auth.enabled(), "signed_in": not auth.enabled() or auth.check(req.cookies.get(COOKIE)), "cloud": config.CLOUD}


@app.post("/api/login")
def login(b: dict, req: Request):
    try:
        # the last address in the header is the one our own proxy saw; earlier ones can be made up
        who = req.headers.get("x-forwarded-for", "").split(",")[-1].strip() or (req.client.host if req.client else "?")
        t = auth.login(str(b.get("password", "")), who, req.headers.get("user-agent", ""))
    except auth.TooMany as e:
        return JSONResponse({"detail": str(e)}, 429)
    r = JSONResponse({"ok": True})
    r.set_cookie(COOKIE, t, max_age=auth.DAYS * 86400, httponly=True, samesite="lax", secure=secure(req), path="/")
    return r


@app.post("/api/logout")
def logout(req: Request, everywhere: bool = False):
    auth.logout(req.cookies.get(COOKIE), everywhere)
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE, path="/")
    return r


@app.post("/api/password")
def password(b: dict, req: Request):
    auth.change(str(b.get("old", "")), str(b.get("new", "")), req.cookies.get(COOKIE))
    return {"ok": True}


@app.post("/api/automation/{state}")
def automation(state: str):
    if state not in ("running", "paused", "off"):
        raise ValueError("unknown state")
    was = db.settings()["automation"]
    db.save_settings({"automation": state})
    moved = publish.reschedule_missed() if state == "running" and was != "running" else 0
    if state != was:
        db.log("automation", {"running": "started", "paused": "paused", "off": "stopped"}[state])
    return {"automation": state, "moved": moved}


@app.get("/api/jobs")
def jobs():
    return db.query("""SELECT j.*, COALESCE(v.title, k.title, c.name, c.handle, i.title, i.url) about FROM jobs j LEFT JOIN videos v ON j.kind='clip' AND v.id=j.ref
                       LEFT JOIN clips k ON j.kind='render' AND k.id=j.ref LEFT JOIN creators c ON j.kind='creator' AND c.id=j.ref
                       LEFT JOIN imports i ON j.kind IN('link','deliver') AND i.id=j.ref
                       ORDER BY j.status='running' DESC, j.status='queued' DESC, COALESCE(j.finished, j.id) DESC LIMIT 40""")


@app.post("/api/jobs/{jid}/{action}")
def job_action(jid: int, action: str):
    j = row("jobs", jid)
    if action == "stop" and j["status"] in ("queued", "running"):
        if not db.execute("UPDATE jobs SET status='cancelled', finished=? WHERE id=? AND status='queued'", time.time(), jid):
            CANCEL.add(jid)
        else:
            _broken(j, "Stopped by you")
    elif action == "retry" and j["status"] in ("failed", "cancelled"):
        if j["kind"] == "render":
            if row("clips", j["ref"])["status"] not in ("error", "failed_qc"):
                raise ValueError("this clip has been handled since")
            db.update("clips", j["ref"], status="rendering")
        if j["kind"] in ("link", "deliver") and j["ref"]:
            importers.retry(j["ref"], {})             # the import starts its own job
            db.execute("DELETE FROM jobs WHERE id=?", jid)
            return {"ok": True}
        if j["kind"] == "import" and not Path(j["args"]["file"]).exists():
            raise ValueError("the uploaded file is gone; upload it again")
        queue(j["kind"], j["ref"], **j["args"])
        db.execute("DELETE FROM jobs WHERE id=?", jid)
    else:
        raise ValueError("this job cannot be changed any more")
    return {"ok": True}


@app.get("/api/storage")
def storage():
    return cleanup.usage()


@app.post("/api/cleanup")
def clean():
    return {"freed": cleanup.run()}


# ---- uploads in pieces: a phone can lose its connection or lock its screen and carry on where it stopped

def _upload(uid):
    if not re.fullmatch(r"[0-9a-f]{24}", uid):
        raise HTTPException(404, "no such upload")
    p = config.dirs()["uploads"] / f"{uid}.part"
    if not p.exists():
        raise HTTPException(404, "no such upload")
    return p, json.loads(p.with_suffix(".json").read_text())


@app.post("/api/uploads")
def upload_start(b: dict):
    size, name = int(b["size"]), str(b["name"])
    m = {"size": size, "ext": Path(name).suffix.lower(), "title": str(b.get("title") or "") or Path(name).stem, "video_id": b.get("video_id"),
         **{k: str(b.get(k) or d) for k, d in (("rights", "unverified"), ("note", ""), ("credit", ""))}}
    rights.validate(m["rights"], m["note"], m["credit"])
    if m["ext"] not in discovery.VIDEO:
        raise ValueError(f"{m['ext'] or 'this file type'} is not a supported video format")
    if not 0 < size <= discovery.MAX_FILE:
        raise ValueError("this file is empty or larger than 20 GB")
    if m["video_id"]:
        row("videos", int(m["video_id"]))
    p = config.dirs()["uploads"] / f"{secrets.token_hex(12)}.part"
    p.with_suffix(".json").write_text(json.dumps(m)); p.touch()
    return {"id": p.stem, "offset": 0}


@app.get("/api/uploads/{uid}")
def upload_state(uid: str):
    p, m = _upload(uid)
    return {"offset": p.stat().st_size, "size": m["size"]}


@app.put("/api/uploads/{uid}")
async def upload_piece(uid: str, offset: int, req: Request):
    p, m = _upload(uid)
    data = bytearray()
    async for part in req.stream():
        data += part
        if len(data) > 32 << 20:
            raise ValueError("this piece is too large")
    if p.stat().st_size != offset or offset + len(data) > m["size"]:
        return JSONResponse({"detail": "wrong position", "offset": p.stat().st_size}, 409)
    with open(p, "ab") as o:
        o.write(data)
    return {"offset": offset + len(data)}


@app.post("/api/uploads/{uid}/finish")
def upload_finish(uid: str):
    p, m = _upload(uid)
    if p.stat().st_size != m["size"]:
        return JSONResponse({"detail": "the upload is not complete", "offset": p.stat().st_size}, 409)
    f = config.dirs()["sources"] / f"upload-{uid}{m['ext']}"
    p.replace(f)
    p.with_suffix(".json").unlink()
    return {"job": queue("import", None, file=str(f), **{k: m[k] for k in ("title", "rights", "note", "credit", "video_id")})}


@app.get("/api/overview")
def overview():
    count = lambda q, *a: db.one("SELECT COUNT(*) n FROM " + q, *a)["n"]
    month = time.time() - 30 * 86400
    cost, st = db.one("SELECT COALESCE(SUM(seconds),0) s FROM costs WHERE at>?", month), db.settings()
    return {"creators": count("creators WHERE active=1"), "videos": count("videos"), "review": count("clips WHERE status='review'"), "approved": count("clips WHERE status='approved'"),
            "scheduled": count("posts WHERE status='scheduled'"), "published": count("posts WHERE status='published'"), "attention": count("posts WHERE status IN('failed','unknown')") + count("clips WHERE status IN('error','failed_qc')"),
            "jobs": db.query("SELECT * FROM jobs WHERE status IN('queued','running') ORDER BY id"), "compute_hours": round(cost["s"] / 3600, 2), "cost": round(spent(30), 2),
            "month_cost": round(spent(), 2), "budget": st["monthly_budget"], "over_budget": over_budget(), "automation": st["automation"], "cloud": config.CLOUD,
            "disk_gb": round(sum(_usage(int(time.time() // 60)).values()) / 1e9, 2), "encoder": media.encoder()[0], "approval_mode": st["approval_mode"]}


@app.get("/api/creators")
def creators():
    return db.query("SELECT c.*, (SELECT COUNT(*) FROM videos v WHERE v.creator_id=c.id) videos FROM creators c ORDER BY id DESC")


@app.post("/api/creators")
def add_creator(b: dict):
    may = _may_download(b.get("download"), b["platform"], b.get("rights", "unverified"))
    cid = discovery.add_creator(b["platform"], b["handle"], b.get("rights", "unverified"), b.get("rights_note", ""))
    db.update("creators", cid, download=may)
    queue("creator", cid)
    return {"id": cid}


def _may_download(yes, platform, basis) -> int:
    if yes and platform not in importers.ytdlp.SOURCES:
        raise ValueError("videos of this platform cannot be downloaded automatically")
    if yes and basis == "unverified":
        raise ValueError("first choose why you may reuse this creator's videos")
    return int(bool(yes))


@app.patch("/api/creators/{cid}")
def edit_creator(cid: int, b: dict):
    c = row("creators", cid)
    v = {k: b[k] for k in ("active", "rights", "rights_note") if k in b}
    if "rights" in v:
        rights.validate(v["rights"], v.get("rights_note", c["rights_note"]), c["name"] or c["handle"])
    if "download" in b:
        v["download"] = _may_download(b["download"], c["platform"], v.get("rights", c["rights"]))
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
    return db.query("SELECT v.*, c.name creator, (SELECT COUNT(*) FROM clips k WHERE k.video_id=v.id) clips, (SELECT COUNT(*) FROM clips k WHERE k.video_id=v.id AND k.source!='') sources FROM videos v LEFT JOIN creators c ON c.id=v.creator_id ORDER BY v.file IS NULL, v.trending DESC, v.id DESC LIMIT 300")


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
    page = discovery.add_link(b["url"].strip(), b.get("title", ""), b["rights"], b.get("note", ""), b.get("credit", ""))
    if page:
        return {**page, "needs_footage": True}
    if b["rights"] == "unverified":
        raise ValueError("record your right to reuse this file first")
    b["url"] = b["url"].strip()
    return {"job": queue("link", None, **{k: b.get(k, "") for k in ("url", "title", "rights", "note", "credit")})}


# ---- pasted links: see importers/

@app.post("/api/links")
def look_at_link(b: dict):
    """Says what would happen with a link. Nothing is sent to a service."""
    return importers.inspect(b.get("url"), int(b.get("count") or 0) or None)


@app.get("/api/imports")
def imports():
    return importers.listing()


def _afford(name, b):
    if hasattr(importers.SERVICES.get(name), "PRICE") and over_budget():
        raise ValueError("This month's cost limit is reached. Raise it in Settings, or use a free way")


@app.post("/api/imports")
def add_import(b: dict):
    _afford(b.get("service"), b)
    return {"id": importers.start(b)}


@app.post("/api/imports/{iid}/{action}")
def import_action(iid: int, action: str, b: dict | None = None):
    i = row("imports", iid)
    if action == "stop":
        importers.stop(iid)
        for j in db.query("SELECT id FROM jobs WHERE kind IN('link','deliver') AND ref=? AND status IN('queued','running')", iid):
            job_action(j["id"], "stop")
    elif action == "retry":
        _afford((b or {}).get("service") or i["service"], b)
        importers.retry(iid, b or {})
    elif action == "remove" and i["status"] in ("failed", "done"):
        db.execute("DELETE FROM imports WHERE id=?", iid)
    else:
        raise ValueError("this import cannot be changed any more")
    return {"ok": True}


@app.get("/api/videos/{vid}/thumb")
def thumb(vid: int):
    f = importers.thumb(vid)
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.delete("/api/videos/{vid}/footage")
def delete_footage(vid: int):
    row("videos", vid)
    return {"freed": cleanup.drop_footage(vid)}


@app.post("/api/videos/{vid}/clip")
def make(vid: int, b: dict | None = None):
    v = row("videos", vid)
    rights.require(v)
    if not v["file"] and v["temp"]:                   # the downloaded original was deleted after the first clips
        return {"import": importers.again(vid, (b or {}).get("count"))}
    if not v["file"]:
        raise ValueError("attach the footage first")
    return {"job": queue("clip", vid, count=(b or {}).get("count"))}


@app.get("/api/clips")
def clips():
    out = db.query("SELECT k.*, v.title video, v.rights FROM clips k JOIN videos v ON v.id=k.video_id ORDER BY k.id DESC LIMIT 300")
    for c in out:
        p = c.pop("plan") or {}
        c.update(hook=p.get("hook"), style=p.get("style"), burned=p.get("burned"), captions=" ".join(w["w"] for w in p.get("words", [])))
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
        if not c["file"]:                             # the rejected file was deleted to save space
            db.update("clips", cid, status="rendering")
            return {"job": queue("render", cid)}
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
def clip_file(cid: int, kind: str, download: bool = False, v: str = ""):
    c = row("clips", cid)
    f = c["file"] if kind == "video" else c["thumb"] if kind == "thumb" else None
    if not f or not Path(f).exists():
        raise HTTPException(404, "not rendered yet")
    return FileResponse(f, filename=f"clip_{cid:04d}.mp4" if download else None, headers={"Cache-Control": "private, max-age=31536000, immutable" if v else "no-cache"})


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
        db.update("posts", pid, due=float(b["due"]), now=int(float(b["due"]) <= time.time() + 60), status="scheduled", attempts=0, error=None)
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
    return {"cloud": config.CLOUD, "password": auth.enabled(), "settings": db.settings(), "defaults": config.DEFAULTS, "platforms": con, "keys": src, "twitch_clips": oauth.connected("twitch"), "ytdlp": importers.ytdlp.version(),
            "services": [{"id": n, "name": s.NAME, "connected": importers.connected(n), "free": s.FREE, "cost": s.COST, "site": s.SITE, "key_page": s.KEY_PAGE, "sources": [importers.links.NAMES[k] for k in s.SOURCES]} for n, s in importers.SERVICES.items()],
            "rights": rights.AUTHORIZED, "styles": list(styles.STYLES), "inbox": str(config.dirs()["inbox"])}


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
    if m["automation"] not in ("running", "paused", "off") or min(m[k] for k in ("rejected_keep_days", "source_keep_days", "monthly_budget", "monthly_hosting_cost", "hourly_compute_cost", "auto_downloads_per_day")) < 0:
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
    if name in importers.SERVICES:
        return {"ok": True, "said": importers.save_key(name, b)}
    if name not in ("youtube", "twitch", "kick", "tiktok", "meta"):
        raise ValueError("unknown platform")
    http.save(name, {**http.load(name), **{k: str(v).strip() for k, v in b.items() if k in ("client_id", "client_secret", "api_key") and str(v).strip()}})
    return {"ok": True}


@app.delete("/api/keys/{name}")
def drop_keys(name: str):
    if name in importers.SERVICES:
        (config.dirs()["credentials"] / f"{name}.json").unlink(missing_ok=True)
        return {"ok": True}
    for n in (oauth.account(name), oauth.account(name) + "_token"):
        if n.replace("_token", "") in ("youtube", "twitch", "kick", "tiktok", "meta"):
            (config.dirs()["credentials"] / f"{n}.json").unlink(missing_ok=True)
    return {"ok": True}


def _redirect(req):
    return f"{'https' if secure(req) else 'http'}://{req.headers['host']}/oauth/callback"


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
def discover_now():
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
    elif k == "link" and ref:
        importers.original(ref, queue)
    elif k == "deliver":
        importers.deliver(ref)
        publish.auto_queue()
    elif k == "link":
        discovery.import_url(a["url"], a["title"], a["rights"], a["note"], a["credit"])
    elif k == "import":
        db.progress("Checking the file")
        f = Path(a["file"])
        try:
            vid = pipeline.import_file(f, a["title"], a["rights"], a["note"], a["credit"], video_id=a["video_id"], move=True)
            if vid and db.settings()["auto_process"] and db.get("videos", vid)["rights"] != "unverified":
                queue("clip", vid)                    # you just sent it, so it starts even while automation is paused
        finally:
            f.unlink(missing_ok=True)


CANCEL = set()
NAMES = {"clip": "making clips", "render": "rendering", "discover": "checking sources", "creator": "checking a creator", "link": "downloading", "import": "importing", "deliver": "importing clips"}


def _kill(p, hard=False):
    """Ends a job process together with the FFmpeg processes it started."""
    try:
        if os.name == "nt":
            if p.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL if hard else signal.SIGTERM)
    except OSError:
        pass


def run_isolated(j):
    """Runs a job in its own process. Memory is given back afterwards, and a crash or a stop does not touch the dashboard."""
    p = subprocess.Popen([sys.executable, "-m", "clipper", "work", str(j["id"])], cwd=config.ROOT, start_new_session=True)
    why, end = None, time.time() + 4 * 3600
    while p.poll() is None:
        why = "Stopped by you" if j["id"] in CANCEL else "restart" if STOP.is_set() else "This took longer than 4 hours" if time.time() > end else None
        if why:
            _kill(p)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                _kill(p, True); p.wait()
            break
        time.sleep(0.5)
    CANCEL.discard(j["id"])
    _kill(p, True)                                    # FFmpeg processes a crashed job may have left
    if why == "restart":
        return "restart"
    if db.get("jobs", j["id"])["status"] != "running":
        return None                                   # the job wrote its own result
    why = why or f"The job ended unexpectedly (code {p.returncode}). It may have run out of memory."
    _broken(j, why)
    db.update("jobs", j["id"], status="cancelled" if why == "Stopped by you" else "failed", error=why, finished=time.time())
    db.log("worker", f"{NAMES[j['kind']]}: {why}", "warn" if why == "Stopped by you" else "error")


def _broken(j, why):
    """Leaves no video or clip marked as busy after its job died."""
    if j["kind"] == "clip":
        db.execute("UPDATE videos SET status='error', error=? WHERE id=? AND status='processing'", why, j["ref"])
        db.execute("UPDATE clips SET status='error', error=? WHERE video_id=? AND status='rendering'", why, j["ref"])
    elif j["kind"] == "render":
        db.execute("UPDATE clips SET status='error', error=? WHERE id=? AND status='rendering'", why, j["ref"])
    elif j["kind"] in ("link", "deliver") and j["ref"]:
        db.execute("UPDATE imports SET status='failed', error=?, note=NULL, finished=? WHERE id=? AND status='fetching'", why, time.time(), j["ref"])
        db.execute("UPDATE clips SET status='error', error=? WHERE status='rendering' AND video_id=(SELECT video_id FROM imports WHERE id=?)", why, j["ref"])


def do_job(jid):
    """The body of one job, in the job's own process."""
    j, db.JOB = db.get("jobs", jid), jid
    try:
        run_job(j)
        db.update("jobs", jid, status="done", progress=1, finished=time.time())
    except Exception as e:
        db.update("jobs", jid, status="failed", error=str(e).strip("'\"")[:600], finished=time.time())
        db.log("worker", f"{NAMES[j['kind']]}{' ' + str(j['ref']) if j['ref'] else ''}: {e}", "error")
    finally:
        db.JOB = None


def work_once(run=run_isolated, heavy=None, links=None) -> bool:
    """`heavy`: only video work (True), only quick jobs (False), or everything (None). `links`: only downloads (True) or all but downloads (False).
    Each has its own thread, so an upload never waits for a render or a long download."""
    j = db.one("""SELECT * FROM jobs WHERE status='queued' AND (auto=0 OR ?) AND (? IS NULL OR (kind IN('clip','render','deliver'))=?) AND (? IS NULL OR (kind='link')=?)
                  ORDER BY kind='clip', auto, id LIMIT 1""", automatic(), heavy, heavy, links, links)
    if not j:
        return False
    if not db.execute("UPDATE jobs SET status='running', started=?, attempts=attempts+1, progress=0, stage=NULL WHERE id=? AND status='queued'", time.time(), j["id"]):
        return True
    if run(j) != "restart":
        cleanup.run()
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
    auto = automatic()
    held = st["automation"] != "running"
    every("publish", 20, lambda: publish.publish_due(only_asked=held))
    every("cleanup", 3600, cleanup.run)
    every("yt-dlp", 86400, importers.ytdlp.update)
    if not auto:
        return
    every("inbox", 60, discovery.scan_inbox)
    every("monitor", max(5, st["monitor_interval_min"]) * 60, lambda: queue("discover", auto=True))
    every("metrics", 6 * 3600, lambda: publish.fetch_metrics() and learn.update())
    if st["auto_process"]:
        every("downloads", 60, importers.monitor)
        for v in db.query("SELECT id FROM videos WHERE status='ready' AND file IS NOT NULL AND rights!='unverified'"):
            queue("clip", v["id"], auto=True)


THREADS = []


def start():
    """Picks up where the last run stopped, then starts the worker and the scheduler."""
    first = not (config.db_dir() / "clipper.db").exists()
    db.init()
    if config.CLOUD and first:
        db.save_settings(config.CLOUD_START)
    auth.init()
    STOP.clear()
    for j in db.query("SELECT * FROM jobs WHERE status='running'"):           # carry on after a restart, but not forever
        if j["kind"] == "clip" and j["attempts"] < 3:                         # clips made before the interruption count
            made = db.one("SELECT COUNT(*) n FROM clips WHERE video_id=? AND created>=?", j["ref"], j["started"] or 0)["n"]
            left = (j["args"].get("count") or db.settings()["clips_per_video"]) - made
            db.update("jobs", j["id"], status="queued" if left > 0 else "done", args={**j["args"], "count": left})
            if left <= 0:
                db.update("videos", j["ref"], status="processed")
        elif j["attempts"] < 3:
            db.update("jobs", j["id"], status="queued")
        else:
            db.update("jobs", j["id"], status="failed", error="Failed 3 times. The server may be too small for this video.", finished=time.time())
            _broken(j, "Failed 3 times")
    db.execute("UPDATE videos SET status='ready' WHERE status='processing'")
    for c in db.query("SELECT id, video_id FROM clips WHERE status='rendering'"):
        queue("render", c["id"])
    publish.recover()
    importers.recover()

    def loop(fn, pause):
        while not STOP.is_set():
            try:
                busy = fn()
            except Exception as e:
                print("[loop]", e, flush=True); busy = False
            if not busy:
                STOP.wait(pause)
    state = {"metrics": time.time() - 6 * 3600 + 120}
    THREADS[:] = [threading.Thread(target=loop, args=a, daemon=True) for a in ((lambda: work_once(heavy=True), 2), (lambda: work_once(heavy=False, links=False), 2), (lambda: work_once(links=True), 2), (lambda: tick(state), 5), (lambda: importers.step(queue), 2), (persist.save, 3))]
    for t in THREADS:
        t.start()


def stop():
    """Ends the running job (it starts again next time) and writes the last state."""
    STOP.set()
    end = time.time() + 20
    for t in THREADS:
        t.join(max(0.1, end - time.time()))
    persist.save(True)


def _home_address():
    """This computer's address on the home network. Nothing is sent."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def _stay_awake():
    """Windows: no automatic sleep while Clipper runs. The screen may still turn off, and nothing in the power settings changes."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def serve(port, host="127.0.0.1", show=False):
    import uvicorn
    persist.restore()
    start()
    if host == "home":                                # other devices are let in only when there is a password
        host = "0.0.0.0" if auth.enabled() else "127.0.0.1"
    _stay_awake()
    print(f"\n  Clipper is running. Keep this window open.\n  On this computer:  http://localhost:{port}", flush=True)
    if host == "0.0.0.0" and not config.CLOUD:
        print(f"  On your phone:     http://{_home_address()}:{port}   (same Wi-Fi)", flush=True)
    print(flush=True)
    if show:
        import webbrowser
        threading.Timer(2, webbrowser.open, (f"http://localhost:{port}",)).start()
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=5)
    finally:
        stop()
