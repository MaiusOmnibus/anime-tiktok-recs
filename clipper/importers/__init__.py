"""Turns a pasted link into clips.

The ways, chosen by what the link points to:
  original     Google Drive, Dropbox and direct file links: the file itself is fetched and Clipper does everything. Free.
  twitch_clip  clips of your own Twitch channel, through Twitch's official download endpoint. Free.
  ytdlp        YouTube and other video pages, when the owner allows the download: yt-dlp fetches the original. Free.
  a service    The same pages: a clipping service that you have an account with opens the link and returns finished
               moments. Clipper adds subtitles, hook, checks and review.

Nothing is sent to a service unless you ask for it, and never twice: the state of every import is written down before and
after each step that can cost credits.
"""
from __future__ import annotations
import calendar, threading, time, types
from pathlib import Path
from .. import config, db, discovery, http, pipeline, rights
from ..publish import oauth
from . import klap, links, opusclip, reap, service, twitch_clip, vizard, ytdlp
from .service import Later, Problem

SERVICES: dict[str, types.ModuleType] = {"vizard": vizard, "reap": reap, "klap": klap, "opusclip": opusclip}      # free plan first
FIELDS = ("api_key", "org_id", "template_id")
LOCK = threading.Lock()                               # two taps on the button make one import
PAUSE = 6 * 3600                                      # the automation leaves a site alone this long after it turned us away
BUSY = ("queued", "sending", "processing", "fetching")
OEMBED = {"youtube": "https://www.youtube.com/oembed", "vimeo": "https://vimeo.com/api/oembed.json", "tiktok": "https://www.tiktok.com/oembed"}
OWN = {"youtube": ("Your own video? Download it in YouTube Studio, or let Google Takeout put the originals into your Google Drive, then paste that link", "https://studio.youtube.com"),
       "twitch": ("Your own stream? Download it in the Twitch Video Producer, then upload it here", "https://dashboard.twitch.tv")}


def connected(name) -> bool:
    return bool(http.load(name).get("api_key"))


def offers(kind, count) -> list[dict]:
    """The services that can open this kind of link, connected ones first."""
    own = [{"id": "ytdlp", "name": ytdlp.NAME, "connected": True, "free": True, "trim": False, "cost": ytdlp.COST, "price": None, "site": ytdlp.SITE, "key_page": None, "blocked": blocked(kind)}] if kind in ytdlp.SOURCES else []
    out = [{"id": n, "name": s.NAME, "connected": connected(n), "free": s.FREE, "trim": s.TRIM, "cost": s.COST, "price": s.PRICE(count) if hasattr(s, "PRICE") else None, "site": s.SITE, "key_page": s.KEY_PAGE}
           for n, s in SERVICES.items() if kind in s.SOURCES]
    return own + sorted(out, key=lambda o: not o["connected"])


def blocked(kind, now=None) -> bool:
    """Did this kind of site turn the server away lately?"""
    return any((i["memo"] or {}).get("blocked") for i in db.query("SELECT memo FROM imports WHERE service='ytdlp' AND kind=? AND finished>?", kind, (now or time.time()) - PAUSE))


def _about(link):
    """Title, length and channel from public information. Never essential."""
    title = seconds = channel = None
    try:
        if link["kind"] in OEMBED:
            d = http.get(OEMBED[link["kind"]], {"url": link["url"], "format": "json"})
            title, channel = d.get("title"), d.get("author_name")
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
    return title, seconds, channel


def _read(text):
    link = links.read(text)
    if link["kind"] == "file":
        discovery._public(link["url"])                # checked again when it is opened, and after every redirect
    return link


def inspect(text, count=None) -> dict:
    """What would happen with this link, before anything happens."""
    link, count = _read(text), count or db.settings()["clips_per_video"]
    title, seconds, channel = _about(link)
    way = "original" if link["kind"] in links.ORIGINAL else "twitch_clip" if link["kind"] == "twitch_clip" and oauth.connected("twitch") else "service"
    old = db.one("SELECT v.id, v.file, v.title, (SELECT COUNT(*) FROM clips k WHERE k.video_id=v.id) clips FROM videos v WHERE (platform=? AND external_id=?) OR url=? ORDER BY id DESC", link["kind"], link["id"], link["url"])
    return {**link, "way": way, "title": title, "seconds": seconds, "channel": channel, "services": offers(link["kind"], count) if way == "service" else [], "twitch": oauth.connected("twitch"),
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


def _opens(name, kind):
    return kind in (ytdlp if name == "ytdlp" else SERVICES.get(name, types.SimpleNamespace(SOURCES=()))).SOURCES


def _agree(name, count, b):
    """A service with a price per video only starts after exactly this price was confirmed."""
    if name == "ytdlp":
        if b.get("rights") != "owned" and not b.get("may_download"):
            raise Problem("First confirm that the owner allows you to download this video")
        return
    s = SERVICES[name]
    if not connected(name):
        raise Problem(f"Connect {s.NAME} in Settings first")
    if hasattr(s, "PRICE") and b.get("accept_cost") != s.PRICE(count):
        raise Problem(f"{s.NAME} charges up to ${s.PRICE(count):.2f} for this. Confirm the price first")


def start(b) -> int:
    """Creates an import from what the page sent. Returns its id."""
    with LOCK:
        return _start(b)


def _start(b) -> int:
    link = _read(b.get("url"))
    basis, note, credit = (str(b.get(k) or d).strip() for k, d in (("rights", "unverified"), ("note", ""), ("credit", "")))
    rights.validate(basis, note, credit)
    if basis == "unverified":
        raise ValueError("First choose why you may reuse this video")
    title = str(b.get("title") or "").strip()[:200]
    same = db.one(f"SELECT id FROM imports WHERE url=? AND status IN({','.join('?' * len(BUSY))})", link["url"], *BUSY)
    if same:
        return same["id"]
    old = db.one("SELECT id, title, status, file, (SELECT COUNT(*) FROM clips k WHERE k.video_id=v.id) clips FROM videos v WHERE (platform=? AND external_id=?) OR url=? ORDER BY id DESC", link["kind"], link["id"], link["url"])
    if old and (old["status"] == "processing" or db.one("SELECT id FROM jobs WHERE kind='clip' AND ref=? AND status IN('queued','running')", old["id"])):
        raise Problem("Clipper is already making clips from this video")
    if old and old["clips"] and not b.get("again"):
        raise Problem(f"This video already has {old['clips']} {'clip' if old['clips'] == 1 else 'clips'}. Tick “Make more clips from it” if you want others")
    opt = {"rights": basis, "note": note, "credit": credit}
    if link["kind"] in links.ORIGINAL:
        return db.insert("imports", service="original", kind=link["kind"], url=link["url"], title=title or None, opt=opt)
    if link["kind"] == "twitch_clip" and b.get("service") != "ytdlp" and (oauth.connected("twitch") or not b.get("may_download")):
        if not oauth.connected("twitch"):
            raise Problem("Sign in with Twitch in Settings first. Then clips of your own channel can be fetched for free")
        name = "twitch_clip"
    else:
        name = b.get("service") or next((o["id"] for o in offers(link["kind"], 1) if o["connected"] and o["price"] is None), None)
        if not offers(link["kind"], 1):
            raise Problem(f"None of the supported services can open {link['name']} links. Upload the video file, or paste a Google Drive or Dropbox link to it")
        if not name:
            raise Problem(f"{link['name']} does not allow downloading, so this needs a clipping service. Connect one in Settings, or upload the video file")
        if not _opens(name, link["kind"]):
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
    return SERVICES[name].NAME if name in SERVICES else ytdlp.NAME if name == "ytdlp" else "Twitch" if name == "twitch_clip" else "Download"


def step(queue, now=None) -> None:
    """Moves every import on by at most one step. Only small web requests happen here; video work goes to a job."""
    now = now or time.time()
    for i in db.query("SELECT * FROM imports WHERE status IN('queued','processing') AND next<=? ORDER BY id", now):
        if i["service"] in ("original", "ytdlp"):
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


def page(i, queue):
    """Job: fetches the original behind a page link with yt-dlp and starts clipping. A hiccup is tried again later, a refusal is not."""
    o, vid, name = i["opt"], i["video_id"], links.NAMES[i["kind"]]
    video, memo = db.get("videos", vid), i["memo"] or {}
    stem = config.dirs()["sources"] / f"download-{i['id']}"
    try:
        rights.require(video)
        if not (video["file"] and Path(video["file"]).exists()):
            db.progress(f"Asking {name} about the video")
            d = ytdlp.look(i["kind"], name, i["url"])
            about = ytdlp.facts(d)
            db.update("imports", i["id"], title=about["title"] or i["title"], channel=about["channel"], duration=about["duration"])
            db.update("videos", vid, title=about["title"] or video["title"], duration=about["duration"], asked=time.time(), credit=video["credit"] or about["channel"] or "")
            if about["thumb"]:
                ytdlp.thumbnail(about["thumb"], thumb(vid))
            ytdlp.allowed(d, i["kind"], name, o["rights"])
            if o.get("auto") and (about["duration"] or 0) < 2 * db.settings()["clip_min_s"]:
                raise ytdlp.Refused("Too short to cut clips from")
            db.span(0.05, 0.95)
            path = ytdlp.fetch(d, i["kind"], name, stem, lambda part, text: db.progress(text, part))
            db.span(0.95, 1); db.progress("Checking the file")
            v = db.get("videos", vid)
            pipeline.import_file(path, v["title"], v["rights"], v["rights_note"], v["credit"], video_id=vid, move=True)
            db.update("videos", vid, temp=1)
    except ytdlp.Hiccup as e:
        n = memo.get("tries", 0) + 1
        if e.old:
            try:
                ytdlp.update()
            except Exception as x:
                db.log("import", f"yt-dlp could not be updated: {x}", "warn")
        if n < ytdlp.TRIES:
            _set(i["id"], "fetching", status="queued", next=time.time() + e.wait * n, memo={**memo, "tries": n}, note=f"{e}. Trying again soon ({n + 1} of {ytdlp.TRIES})")
            return db.log("import", f"{i['title']}: {e}. Trying again", "warn")
        ytdlp.clear(stem)
        _fail(i, "fetching", f"{e}. Tried {n} times")
        raise ValueError(str(e)) from None
    except Exception as e:
        ytdlp.clear(stem)
        _fail(i, "fetching", str(e), memo={**memo, "blocked": getattr(e, "blocked", False)})
        raise ValueError(str(e)) from None
    ytdlp.clear(stem)
    db.update("imports", i["id"], status="done", note=None, finished=time.time())
    queue("clip", vid, auto=bool(o.get("auto")), count=o.get("count"))


def thumb(video_id) -> Path:
    return config.dirs()["sources"] / f"thumb-{video_id}.jpg"


def again(video_id, count=None) -> int:
    """More clips from a video whose downloaded original was deleted after the first ones."""
    v = db.get("videos", video_id)
    rights.require(v)
    return start({"url": v["url"], "title": v["title"], "rights": v["rights"], "note": v["rights_note"], "credit": v["credit"], "count": count, "service": "ytdlp", "may_download": bool(v["temp"]), "again": True})


def monitor(now=None) -> int | None:
    """Automation: fetches the next new video of a creator who allows downloading, one at a time and a few per day."""
    now, limit = now or time.time(), db.settings()["auto_downloads_per_day"]
    if db.one("SELECT COUNT(*) n FROM imports WHERE service='ytdlp' AND created>? AND opt LIKE '%\"auto\": true%'", now - 86400)["n"] >= limit or db.one(f"SELECT id FROM imports WHERE service='ytdlp' AND status IN({','.join('?' * len(BUSY))})", *BUSY):
        return None
    for v in db.query("""SELECT v.*, c.created since FROM videos v JOIN creators c ON c.id=v.creator_id WHERE c.active=1 AND c.download=1 AND v.rights!='unverified'
                         AND v.status='needs_footage' AND v.file IS NULL AND v.asked IS NULL ORDER BY v.id"""):
        if v["platform"] not in ytdlp.SOURCES or blocked(v["platform"], now) or _date(v["published"]) < v["since"] - 86400:
            continue                                  # older videos stay listed; paste their link or press the button to use them
        db.update("videos", v["id"], asked=now)
        with LOCK:
            return db.insert("imports", service="ytdlp", kind=v["platform"], url=links.read(v["url"])["url"], title=v["title"], video_id=v["id"], opt={"rights": v["rights"], "note": v["rights_note"], "credit": v["credit"], "auto": True})


def _date(text) -> float:
    try:
        return calendar.timegm(time.strptime(str(text)[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0


def original(i_id, queue):
    """Job: fetches the file behind a link and starts clipping."""
    i = db.get("imports", i_id)
    if i["service"] == "ytdlp":
        db.update("imports", i_id, status="fetching", error=None)
        return page(i, queue)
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
    if name != i["service"] and not _opens(name, i["kind"]):
        raise Problem("This service cannot open this link. Choose another one")
    v = dict(status="queued", error=None, note=None, next=0, finished=None)
    if name == i["service"] and i["external_id"]:
        v["status"] = "processing"
        v["sent"] = time.time()
    elif name == "ytdlp":
        _agree(name, 1, {**i["opt"], **b, **({"may_download": True} if name == i["service"] else {})})
        v.update(service=name, memo={}, external_id=None, found=None, opt={k: x for k, x in i["opt"].items() if k != "auto"})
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
        j = i["status"] in ("fetching", "done") and db.one("SELECT stage, progress, status, started FROM jobs WHERE status IN('queued','running') AND (kind IN('link','deliver') AND ref=? OR kind='clip' AND ref=?) ORDER BY status='running' DESC", i["id"], i["video_id"])
        i["job"], i["thumb"] = j or None, bool(i["video_id"]) and thumb(i["video_id"]).exists()
        i["asks"] = i["service"] != "ytdlp" and i["opt"].get("rights") != "owned"      # switching to yt-dlp needs the owner's yes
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
