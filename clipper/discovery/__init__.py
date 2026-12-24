"""Creator monitoring, trending lists and the inbox folder.

Only official APIs and feeds are used. Finding a video never downloads it: the platforms' terms do not
allow that, so footage arrives through the inbox folder, an upload, or a direct file link.
"""
from __future__ import annotations
import ipaddress, json, re, socket, time, urllib.error, urllib.parse, urllib.request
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


MAX_FILE = 20e9
PLATFORM_LINK = re.compile(r"^https://(?:www\.|m\.)?(?:(youtube)\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)([\w-]{11})|(youtu)\.be/([\w-]{11})|(twitch)\.tv/videos/(\d+))")
NO_DOWNLOAD = re.compile(r"^https://(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|twitch\.tv|kick\.com|tiktok\.com|instagram\.com|facebook\.com|fb\.watch|x\.com|twitter\.com)/", re.I)


def add_link(url, title, basis, note, credit) -> dict | None:
    """A link to a video page: the video is listed, and the footage has to be added. None: not such a link."""
    if not NO_DOWNLOAD.match(url):
        return None
    m = PLATFORM_LINK.match(url)
    if not m:
        raise ValueError("This platform does not allow downloading from its pages. Upload the original video file instead")
    g = [x for x in m.groups() if x]
    platform, vid = "twitch" if g[0] == "twitch" else "youtube", g[1]
    rights.validate(basis, note, credit)
    old = db.one("SELECT id FROM videos WHERE platform=? AND external_id=?", platform, vid)
    if old:
        return {"video": old["id"]}
    if platform == "youtube" and not title:
        try:
            title = http.get("https://www.youtube.com/oembed", {"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"})["title"]
        except (http.ApiError, http.Unreachable, KeyError, TypeError):
            pass
    return {"video": db.insert("videos", platform=platform, external_id=vid, title=title or f"{platform} video {vid}", url=url, rights=basis, rights_note=note, credit=credit, status="needs_footage")}


def direct(url):
    """Share links of your own cloud storage, turned into their download form."""
    if m := re.match(r"https://drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:.*&)?id=)([\w-]{20,})", url):
        return f"https://drive.usercontent.google.com/download?id={m[1]}&export=download&confirm=t"
    if re.match(r"https://(www\.)?dropbox\.com/", url):
        u = urllib.parse.urlsplit(url)
        q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query) if k != "dl"] + [("dl", "1")]
        return u._replace(query=urllib.parse.urlencode(q)).geturl()
    return url


def _public(url):
    """Refuses addresses inside the server's own network."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("use an https link to a video file")
    if config.CLOUD:
        try:
            found = {a[4][0] for a in socket.getaddrinfo(u.hostname, u.port or 443)}
        except OSError:
            raise ValueError(f"{u.hostname} was not found") from None
        if not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
            raise ValueError("this address is not on the public internet")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    _public(url)
    try:
        return urllib.request.build_opener(_Redirects).open(urllib.request.Request(url, headers={"User-Agent": "clipper/1.0"}), timeout=60)
    except urllib.error.HTTPError as e:
        raise ValueError(f"the link answered with error {e.code}") from None
    except urllib.error.URLError as e:
        raise ValueError(f"the link could not be opened: {e.reason}") from None


def download(url, path, label="Downloading"):
    """Saves a video file. Returns the file name the server gave it."""
    with _open(url) as r:
        if not r.headers.get_content_type().startswith(("video/", "application/octet-stream", "application/binary", "binary/octet-stream")):
            raise ValueError("this link is a web page and not a video file")
        size = int(r.headers.get("Content-Length") or 0)
        with open(path, "wb") as o:
            while b := r.read(1 << 20):
                o.write(b)
                if o.tell() > MAX_FILE:
                    raise ValueError("this file is larger than 20 GB")
                db.progress(label, 0.95 * o.tell() / size if size else 0.5)
        name = re.search(r'filename="([^"]+)"', r.headers.get("Content-Disposition") or "")
    if size and path.stat().st_size != size:
        raise ValueError("the download was cut off")
    return name[1] if name else urllib.parse.unquote(urllib.parse.urlsplit(url).path)


def import_url(url, title, basis, note, credit):
    """Imports a direct link to a video file, such as archive.org or Wikimedia Commons."""
    rights.validate(basis, note, credit)
    if basis == "unverified":
        raise ValueError("record your right to reuse this file first")
    if not url.startswith("https://"):
        raise ValueError("use an https link to a video file")
    url = direct(url)
    tmp = config.dirs()["sources"] / f"download-{time.time_ns()}{Path(url.split('?')[0]).suffix or '.mp4'}"
    try:
        name = download(url, tmp)
        return pipeline.import_file(tmp, title or Path(name).stem, basis, note, credit, url=url, move=True)
    finally:
        tmp.unlink(missing_ok=True)
