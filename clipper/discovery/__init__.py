"""Creator monitoring, trending lists and the inbox folder.

Only official APIs and feeds are used. Finding a video never downloads it: the platforms' terms do not
allow that, so footage arrives through the inbox folder, an upload, or a direct file link.
"""
from __future__ import annotations
import json, re, time
from pathlib import Path
from .. import config, db, http, pipeline, rights
from . import kick, twitch, youtube

PLATFORMS = {"youtube": youtube, "twitch": twitch, "kick": kick}
VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".mxf", ".ts", ".avi"}


def add_creator(platform, handle, basis="unverified", note=""):
    if platform not in PLATFORMS:
        raise ValueError("platform must be youtube, twitch or kick")
    rights.validate(basis, note, credit=handle)
    ext = name = None
    try:
        ext, name = PLATFORMS[platform].resolve(handle)
    except (http.NotConnected, http.Unreachable) as e:
        db.log("discovery", f"{handle} was added but not looked up yet: {e}", "warn")
    if ext and db.one("SELECT id FROM creators WHERE platform=? AND external_id=?", platform, ext):
        raise ValueError("this creator is already tracked")
    cid = db.insert("creators", ignore=True, platform=platform, handle=handle.strip(), external_id=ext, name=name or handle, rights=basis, rights_note=note)
    if cid is None:
        raise ValueError("this creator is already tracked")
    return cid


def _store(platform, items, creator=None):
    new = 0
    for v in items:
        basis, note = (creator["rights"], creator["rights_note"]) if creator else ("unverified", "")
        if basis == "unverified" and v["cc"]:
            note = "Marked Creative Commons on YouTube. Confirm before use."
        vid = db.insert("videos", ignore=True, platform=platform, external_id=v["external_id"], creator_id=creator and creator["id"], title=v["title"], url=v["url"],
                        published=v["published"], duration=v["duration"], views=v["views"], trending=v["trending"], rights=basis, rights_note=note,
                        credit=v.get("channel") or "", status="live" if v.get("live") else "needs_footage")
        if vid:
            new += 1
        else:
            db.execute("UPDATE videos SET views=?, trending=?, title=? WHERE platform=? AND external_id=?", v["views"], v["trending"], v["title"], platform, v["external_id"])
    return new


def check_creator(c):
    mod = PLATFORMS[c["platform"]]
    if not c["external_id"]:
        c["external_id"], name = mod.resolve(c["handle"])
        db.update("creators", c["id"], external_id=c["external_id"], name=name or c["name"])
    new = _store(c["platform"], mod.recent(c["external_id"]), c)
    db.update("creators", c["id"], last_checked=time.time())
    if new:
        db.log("discovery", f"{c['name']}: {new} new")
    return new


def run(trending=True) -> dict:
    """One discovery round. One failing source never stops the others."""
    out = {"new": 0, "inbox": 0, "problems": []}
    for c in db.query("SELECT * FROM creators WHERE active=1"):
        try:
            out["new"] += check_creator(c)
        except (http.ApiError, http.Unreachable, http.NotConnected, ValueError, KeyError) as e:
            out["problems"].append(f"{c['name']}: {e}")
    for name, mod in PLATFORMS.items() if trending else ():
        if not http.load(name):
            continue
        try:
            out["new"] += _store(name, mod.trending())
        except (http.ApiError, http.Unreachable, http.NotConnected, KeyError) as e:
            out["problems"].append(f"{name} trending: {e}")
    out["inbox"] = scan_inbox()
    for p in out["problems"]:
        db.log("discovery", p, "warn")
    return out


def add_engagement(video):
    """Audience signals for a video that is about to be processed."""
    try:
        if video["platform"] == "youtube":
            sig = youtube.engagement(video["external_id"])
        elif video["platform"] == "twitch" and video["creator_id"]:
            sig = twitch.engagement(video["external_id"], db.get("creators", video["creator_id"])["external_id"])
        else:
            return
        db.update("videos", video["id"], engagement=sig)
    except (http.ApiError, http.Unreachable, http.NotConnected) as e:
        db.log("discovery", f"no audience signals for video {video['id']}: {e}", "warn")


def scan_inbox(settle=30) -> int:
    """Imports files from the inbox folder. A file named after a discovered video's id is attached to it.
    An optional `name.json` beside the file can hold title, rights, note and credit."""
    n, box = 0, config.dirs()["inbox"]
    for f in sorted(box.iterdir()):
        if f.suffix.lower() not in VIDEO or time.time() - f.stat().st_mtime < settle:   # may still be copying
            continue
        side = f.with_suffix(".json")
        try:
            m = json.loads(side.read_text()) if side.exists() else {}
            match = next((v for v in db.query("SELECT * FROM videos WHERE file IS NULL") if re.search(rf"(?<![\w-]){re.escape(v['external_id'])}(?![\w-])", f.stem)), None)
            pipeline.import_file(f, m.get("title"), m.get("rights", "unverified"), m.get("note", ""), m.get("credit", ""), video_id=match and match["id"], move=True)
            n += 1
        except (ValueError, OSError, RuntimeError, KeyError) as e:
            db.log("import", f"{f.name}: {e}", "error")
            f.rename(f.with_name(f.name + ".rejected"))
            continue
        side.unlink(missing_ok=True)
        f.unlink(missing_ok=True)
    return n


def import_url(url, title, basis, note, credit):
    """Imports a direct link to a video file, such as archive.org or Wikimedia Commons."""
    import urllib.request
    rights.validate(basis, note, credit)
    if basis == "unverified":
        raise ValueError("record your right to reuse this file first")
    if not url.startswith("https://"):
        raise ValueError("use an https link to a video file")
    req = urllib.request.Request(url, headers={"User-Agent": "clipper/1.0"})
    tmp = config.dirs()["sources"] / f"download-{time.time_ns()}{Path(url.split('?')[0]).suffix or '.mp4'}"
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if not r.headers.get_content_type().startswith(("video/", "application/octet-stream")):
                raise ValueError("this link is a web page and not a video file")
            size = int(r.headers.get("Content-Length") or 0)
            with open(tmp, "wb") as o:
                while b := r.read(1 << 20):
                    o.write(b)
        if size and tmp.stat().st_size != size:
            raise ValueError("the download was cut off")
        return pipeline.import_file(tmp, title or Path(url).stem, basis, note, credit, url=url, move=True)
    finally:
        tmp.unlink(missing_ok=True)
