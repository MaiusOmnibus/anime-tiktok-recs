"""Turns a pasted link into clips.

Three ways, chosen by what the link points to:
  original     Google Drive, Dropbox and direct file links: the file itself is fetched and Clipper does everything. Free.
  twitch_clip  clips of your own Twitch channel, through Twitch's official download endpoint. Free.
  a service    YouTube and other video pages. These sites do not allow downloading, so a clipping service that you have an
               account with opens the link and returns finished moments. Clipper adds subtitles, hook, checks and review.

Nothing is sent to a service unless you ask for it, and never twice: the state of every import is written down before and
after each step that can cost credits.
"""
from __future__ import annotations
import time, types
from pathlib import Path
from .. import config, db, discovery, http, pipeline, rights
from ..publish import oauth
from . import klap, links, opusclip, reap, service, twitch_clip, vizard
from .service import Later, Problem

SERVICES: dict[str, types.ModuleType] = {"vizard": vizard, "reap": reap, "klap": klap, "opusclip": opusclip}      # free plan first
FIELDS = ("api_key", "org_id", "template_id")
BUSY = ("queued", "sending", "processing", "fetching")
OEMBED = {"youtube": "https://www.youtube.com/oembed", "vimeo": "https://vimeo.com/api/oembed.json", "tiktok": "https://www.tiktok.com/oembed"}
OWN = {"youtube": ("Your own video? Download it in YouTube Studio, or let Google Takeout put the originals into your Google Drive, then paste that link", "https://studio.youtube.com"),
       "twitch": ("Your own stream? Download it in the Twitch Video Producer, then upload it here", "https://dashboard.twitch.tv")}


def connected(name) -> bool:
    return bool(http.load(name).get("api_key"))


def offers(kind, count) -> list[dict]:
    """The services that can open this kind of link, connected ones first."""
    out = [{"id": n, "name": s.NAME, "connected": connected(n), "free": s.FREE, "trim": s.TRIM, "cost": s.COST, "price": s.PRICE(count) if hasattr(s, "PRICE") else None, "site": s.SITE, "key_page": s.KEY_PAGE}
           for n, s in SERVICES.items() if kind in s.SOURCES]
    return sorted(out, key=lambda o: not o["connected"])


def _about(link):
    """Title and length from public information. Never essential."""
    title = seconds = None
    try:
        if link["kind"] in OEMBED:
            title = http.get(OEMBED[link["kind"]], {"url": link["url"], "format": "json"}).get("title")
    except http.ApiError as e:
        if link["kind"] == "youtube" and e.status in (400, 404):
            raise Problem("YouTube has no public video at this link. It may be private, deleted or mistyped") from None
    except (http.Unreachable, AttributeError):
        pass
    try:
        if link["kind"] == "youtube" and http.load("youtube").get("api_key"):
            seconds = discovery.youtube.seconds(discovery.youtube._get("videos", part="contentDetails", id=link["id"])["items"][0]["contentDetails"]["duration"])
        elif link["kind"] == "twitch" and http.load("twitch").get("client_id"):
            v = discovery.twitch._get("videos", id=link["id"])[0]
            title, seconds = v["title"], discovery.twitch.seconds(v["duration"])
    except (http.ApiError, http.Unreachable, http.NotConnected, LookupError, TypeError):
        pass
    return title, seconds


def inspect(text, count=None) -> dict:
    """What would happen with this link, before anything happens."""
    link, count = links.read(text), count or db.settings()["clips_per_video"]
    title, seconds = _about(link)
    way = "original" if link["kind"] in links.ORIGINAL else "twitch_clip" if link["kind"] == "twitch_clip" else "service"
    old = db.one("SELECT v.id, v.file, v.title, (SELECT COUNT(*) FROM clips k WHERE k.video_id=v.id) clips FROM videos v WHERE (platform=? AND external_id=?) OR url=? ORDER BY id DESC", link["kind"], link["id"], link["url"])
    return {**link, "way": way, "title": title, "seconds": seconds, "services": offers(link["kind"], count) if way == "service" else [], "twitch": oauth.connected("twitch"),
            "video": old and {"id": old["id"], "title": old["title"], "clips": old["clips"], "footage": bool(old["file"])}, "instead": instead(link["kind"])}


def instead(kind, skip=None) -> list[dict]:
    """Other ways to get the same video in."""
    out = []
    for o in offers(kind, db.settings()["clips_per_video"]):
        if o["id"] != skip:
            out.append({"do": "service", **o})
    if kind in OWN:
        out.append({"do": "open", "text": OWN[kind][0], "url": OWN[kind][1]})
    out.append({"do": "upload", "text": "Upload the video file from this device"})
    if kind not in links.ORIGINAL:
        out.append({"do": "paste", "text": "Put the file into Google Drive or Dropbox and paste its share link"})
    return out


def _options(b, name):
    n = int(b.get("count") or db.settings()["clips_per_video"])
    if not 1 <= n <= 20:
        raise ValueError("choose between 1 and 20 clips")
    a, z = (float(b[k]) if b.get(k) not in (None, "") else None for k in ("start", "end"))
    if name in SERVICES and SERVICES[name].TRIM and (a or z):
        if (a or 0) < 0 or z is not None and z - (a or 0) < 60:
            raise ValueError("the part to use has to be at least one minute long")
    else:
        a = z = None
    return {"count": n, "start": a, "end": z}


def _agree(name, count, b):
    """A service with a price per video only starts after exactly this price was confirmed."""
    s = SERVICES[name]
    if not connected(name):
        raise Problem(f"Connect {s.NAME} in Settings first")
    if hasattr(s, "PRICE") and b.get("accept_cost") != s.PRICE(count):
        raise Problem(f"{s.NAME} charges up to ${s.PRICE(count):.2f} for this. Confirm the price first")


def start(b) -> int:
    """Creates an import from what the page sent. Returns its id."""
    link = links.read(b.get("url"))
    basis, note, credit = (str(b.get(k) or d).strip() for k, d in (("rights", "unverified"), ("note", ""), ("credit", "")))
    rights.validate(basis, note, credit)
    if basis == "unverified":
        raise ValueError("First choose why you may reuse this video")
    title = str(b.get("title") or "").strip()[:200]
    same = db.one(f"SELECT id FROM imports WHERE url=? AND status IN({','.join('?' * len(BUSY))})", link["url"], *BUSY)
    if same:
        return same["id"]
    opt = {"rights": basis, "note": note, "credit": credit}
    if link["kind"] in links.ORIGINAL:
        return db.insert("imports", service="original", kind=link["kind"], url=link["url"], title=title or None, opt=opt)
    if link["kind"] == "twitch_clip":
        if not oauth.connected("twitch"):
            raise Problem("Sign in with Twitch in Settings first. Then clips of your own channel can be fetched for free")
        name = "twitch_clip"
    else:
        name = b.get("service") or next((o["id"] for o in offers(link["kind"], 1) if o["connected"] and o["price"] is None), None)
        if not offers(link["kind"], 1):
            raise Problem(f"None of the supported services can open {link['name']} links. Upload the video file, or paste a Google Drive or Dropbox link to it")
        if not name:
            raise Problem(f"{link['name']} does not allow downloading, so this needs a clipping service. Connect one in Settings, or upload the video file")
        if name not in SERVICES or link["kind"] not in SERVICES[name].SOURCES:
            raise Problem("This service cannot open this link. Choose another one")
        opt.update(_options(b, name))
        _agree(name, opt["count"], b)
    title = title or _about(link)[0] or f"{link['name']} video"
    old = db.one("SELECT id FROM videos WHERE platform=? AND external_id=?", link["kind"], link["id"])
    vals = dict(rights=basis, rights_note=note, credit=credit, error=None)
    if old:
        vid = old["id"]
        db.update("videos", vid, **vals)
    else:
        vid = db.insert("videos", platform=link["kind"], external_id=link["id"], title=title, url=link["url"], status="needs_footage", **vals)
    return db.insert("imports", service=name, kind=link["kind"], url=link["url"], title=title, video_id=vid, opt=opt)


def _set(i, was, **v) -> bool:
    """Changes an import only while it is still in the state we think it is in, so that a stop always wins."""
    n = db.execute(f"UPDATE imports SET {','.join(k + '=?' for k in v)} WHERE id=? AND status=?", *[db._enc(x) for x in v.values()], i, was)
    db.durable()
    return n > 0


def _fail(i, was, why, **v):
    if _set(i["id"], was, status="failed", error=why[:600], note=None, finished=time.time(), **v):
        db.log("import", f"{label(i['service'])}, {i['title'] or i['url']}: {why}", "error")


def label(name):
    return SERVICES[name].NAME if name in SERVICES else "Twitch" if name == "twitch_clip" else "Download"


def step(queue, now=None) -> None:
    """Moves every import on by at most one step. Only small web requests happen here; video work goes to a job."""
    now = now or time.time()
    for i in db.query("SELECT * FROM imports WHERE status IN('queued','processing') AND next<=? ORDER BY id", now):
        if i["service"] == "original":
            if _set(i["id"], "queued", status="fetching", note="Downloading"):
                queue("link", i["id"])
        elif i["service"] == "twitch_clip":
            _twitch(i, queue)
        elif i["status"] == "queued":
            _submit(i, now)
        else:
            _poll(i, queue, now)


def _twitch(i, queue):
    slug = links.read(i["url"])["id"]
    try:
        found = twitch_clip.fetch(slug)
    except (Problem, http.NotConnected, http.ApiError, http.Unreachable, LookupError) as e:
        return _fail(i, i["status"], str(e))
    if _set(i["id"], i["status"], status="fetching", found=[found], note="Downloading"):
        queue("deliver", i["id"])


def _submit(i, now):
    s, link = SERVICES[i["service"]], {"kind": i["kind"], "url": i["url"]}
    if not _set(i["id"], "queued", status="sending", sent=now, note=f"Sending the link to {s.NAME}"):
        return
    unsure = f"{s.NAME} did not answer. It may have received the video all the same, so look in your {s.NAME} account before you send it again"
    try:
        pid = s.submit(http.load(i["service"]), link, {**i["opt"], "title": i["title"] or "Video", "language": None})
    except Later as e:
        if not e.refused:
            return _fail(i, "sending", unsure)
        if now - i["created"] > 6 * 3600:
            return _fail(i, "sending", f"{s.NAME} was busy for too long. Try again later")
        _set(i["id"], "sending", status="queued", next=now + e.seconds, note=f"{e}. Trying again soon")
    except http.Unreachable as e:
        _fail(i, "sending", unsure if e.sent else f"{s.NAME} could not be reached. Check the internet connection of the computer that runs Clipper")
    except Problem as e:
        _fail(i, "sending", str(e))
    except Exception as e:                            # an answer we do not understand may still mean that it was accepted
        _fail(i, "sending", f"{unsure} ({type(e).__name__})")
    else:
        db.log("import", f"{s.NAME} accepted {i['title']}")
        if hasattr(s, "PRICE"):
            db.insert("costs", at=now, kind="service", seconds=0, amount=s.PRICE(i["opt"]["count"]), ref=f"{s.NAME}, import {i['id']}")
        # written down even after a stop, so that trying again does not pay twice
        db.update("imports", i["id"], external_id=pid, memo={})
        _set(i["id"], "sending", status="processing", next=now + 30, note=f"{s.NAME} is looking for the best moments")


def _poll(i, queue, now):
    s, memo = SERVICES[i["service"]], i["memo"] or {}
    keep = lambda: (db.update("imports", i["id"], memo=memo), db.durable())
    try:
        found = s.poll(http.load(i["service"]), i["external_id"], {**i["opt"], "sent": i["sent"]}, memo, keep)
    except (Later, http.Unreachable) as e:
        found, wait = None, getattr(e, "seconds", 60)
    except Problem as e:
        return _fail(i, "processing", str(e), **({} if e.again else {"external_id": None}))
    except Exception as e:
        return _fail(i, "processing", f"{s.NAME} sent an answer that Clipper does not understand ({type(e).__name__})")
    else:
        wait = 30
    if found is None:
        if now - i["sent"] > 6 * 3600:
            return _fail(i, "processing", f"{s.NAME} has not finished after 6 hours. Try again to ask once more, without paying again")
        _set(i["id"], "processing", next=now + wait)
    elif not found:
        _fail(i, "processing", f"{s.NAME} found no moments in this video", external_id=None)
    elif _set(i["id"], "processing", status="fetching", found=found[:i["opt"]["count"]], note="Fetching the clips"):
        queue("deliver", i["id"])


def original(i_id, queue):
    """Job: fetches the file behind a link and starts clipping."""
    i = db.get("imports", i_id)
    db.update("imports", i_id, status="fetching", error=None)
    o = i["opt"]
    try:
        vid = discovery.import_url(i["url"], i["title"], o["rights"], o["note"], o["credit"])
    except Exception as e:
        why = str(e)
        closed = any(t in why for t in ("error 401", "error 403", "error 404", "web page"))
        if i["kind"] == "gdrive" and closed:
            why = "Google Drive did not give out this file. In Drive open Share, choose “Anyone with the link”, and try again"
        elif i["kind"] == "dropbox" and closed:
            why = "Dropbox did not give out this file. Make a share link that anyone can open, and try again"
        elif "web page" in why:
            why = "This link opens a web page and not a video file. Copy the link of the file itself, or upload the video"
        elif "could not be read as a video" in why:
            why = "This file is not a video that Clipper can read. Use an MP4 or MOV file"
        _fail(i, "fetching", why)
        raise ValueError(why) from None
    db.update("imports", i_id, status="done", video_id=vid, note=None, finished=time.time())
    queue("clip", vid)


def deliver(i_id):
    """Job: downloads the finished moments and gives each one Clipper's own editing and checks."""
    i = db.get("imports", i_id)
    db.update("imports", i_id, status="fetching", error=None)
    found, bad, done = i["found"] or [], [], 0
    have = {(o["service"], o["id"]) for o in (c["origin"] for c in db.query("SELECT origin FROM clips WHERE video_id=? AND origin IS NOT NULL", i["video_id"]))}
    for n, item in enumerate(found):
        if (i["service"], item["id"]) in have:        # made before a restart, or by an earlier import of the same video
            done += 1
            continue
        db.span(n / len(found), (n + 0.2) / len(found))
        path = config.dirs()["sources"] / f"clip-{i_id}-{n}.mp4"
        part = config.dirs()["sources"] / f"download-{i_id}-{n}.mp4"
        try:
            if not path.exists():
                discovery.download(item["url"], part, f"Fetching clip {n + 1} of {len(found)}")
                part.replace(path)
            db.span((n + 0.2) / len(found), (n + 1) / len(found)); db.progress(f"Editing clip {n + 1} of {len(found)}")
            pipeline.add_finished(i["video_id"], path, item, {"service": i["service"], "name": label(i["service"]), "id": item["id"], "score": item.get("score"), "start": item.get("start")})
            done += 1
        except rights.NotAuthorized:
            raise
        except (ValueError, RuntimeError, OSError) as e:
            bad.append(str(e))
            db.log("import", f"clip {n + 1} of import {i_id}: {e}", "warn")
            if not db.one("SELECT id FROM clips WHERE source=?", str(path)):
                path.unlink(missing_ok=True)
        finally:
            part.unlink(missing_ok=True)
    if not done:
        why = f"None of the {len(found)} clips could be used: {bad[0]}" if bad else "There were no clips to fetch"
        _fail(i, "fetching", why)
        raise ValueError(why)
    db.update("videos", i["video_id"], **({} if db.get("videos", i["video_id"])["file"] else {"status": "processed"}))
    db.update("imports", i_id, status="done", note=f"{len(bad)} of {len(found)} clips could not be used: {bad[0]}" if bad else None, finished=time.time())
    db.log("import", f"{label(i['service'])}: {done} clips from {i['title']}")


def stop(i_id):
    i = db.get("imports", i_id)
    if i["status"] not in BUSY:
        raise ValueError("this import has already ended")
    why = "Stopped by you" + (f". {label(i['service'])} may still count this video" if i["service"] in SERVICES and (i["external_id"] or i["status"] == "sending") else "")
    db.update("imports", i_id, status="failed", error=why, note=None, finished=time.time())


def retry(i_id, b):
    """Tries again. Work that a service has already accepted is asked for again and not ordered again."""
    i = db.get("imports", i_id)
    if i["status"] != "failed":
        raise ValueError("this import is not waiting for a new try")
    name = b.get("service") or i["service"]
    if name != i["service"] and (name not in SERVICES or i["kind"] not in SERVICES[name].SOURCES):
        raise Problem("This service cannot open this link. Choose another one")
    v = dict(status="queued", error=None, note=None, next=0, finished=None)
    if name == i["service"] and i["external_id"]:
        v["status"] = "processing"
        v["sent"] = time.time()
    elif name in SERVICES:
        opt = {**i["opt"], **_options({**i["opt"], **b}, name)}
        _agree(name, opt["count"], b)
        v.update(service=name, opt=opt, external_id=None, memo={}, found=None, created=time.time())
    db.update("imports", i_id, **v)


def listing() -> list[dict]:
    out = db.query("SELECT * FROM imports ORDER BY id DESC LIMIT 20")
    for i in out:
        i["price"] = SERVICES[i["service"]].PRICE(i["opt"]["count"]) if hasattr(SERVICES.get(i["service"]), "PRICE") else None
        i["paid"] = bool(i.pop("external_id"))        # accepted before: trying again costs nothing
        i["name"], i["source"] = label(i["service"]), links.NAMES.get(i["kind"], "")
        i["clips"] = db.one("SELECT COUNT(*) n FROM clips WHERE video_id=?", i["video_id"])["n"] if i["video_id"] else 0
        i["instead"] = instead(i["kind"], i["service"]) if i["status"] == "failed" else []
        for k in ("memo", "found", "opt", "next"):
            i.pop(k)
    return out


def recover():
    """After a restart: a link that was just being sent may have arrived, so it is not sent again without you."""
    for i in db.query("SELECT * FROM imports WHERE status='sending'"):
        if i["external_id"]:
            db.update("imports", i["id"], status="processing")
        else:
            _fail(i, "sending", f"Clipper stopped while it sent the link. Look in your {label(i['service'])} account before you send it again")


def save_key(name, b) -> str:
    """Checks a key with a request that costs nothing, then stores it."""
    key = {**http.load(name), **{k: str(b[k]).strip() for k in FIELDS if str(b.get(k) or "").strip()}}
    if not key.get("api_key"):
        raise ValueError("paste the API key first")
    try:
        SERVICES[name].check(key)
        said = "Key accepted"
    except (Later, http.Unreachable):
        said = f"Key saved. {SERVICES[name].NAME} could not be asked whether it is right"
    http.save(name, key)
    return said
