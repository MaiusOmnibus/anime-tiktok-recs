"""Recognises what a pasted link points to. Nothing is downloaded here."""
from __future__ import annotations
import hashlib, re, urllib.parse

NAMES = {"youtube": "YouTube", "twitch": "Twitch", "twitch_clip": "Twitch clip", "kick": "Kick", "vimeo": "Vimeo", "tiktok": "TikTok", "instagram": "Instagram", "facebook": "Facebook",
         "x": "X", "linkedin": "LinkedIn", "loom": "Loom", "rumble": "Rumble", "streamyard": "StreamYard", "archive": "Internet Archive", "gdrive": "Google Drive", "dropbox": "Dropbox", "file": "Direct file link"}
ORIGINAL = {"gdrive", "dropbox", "file"}              # the original file can be fetched, so Clipper does everything itself
HOSTS = {"youtube.com": "youtube", "youtu.be": "youtube", "youtube-nocookie.com": "youtube", "twitch.tv": "twitch", "kick.com": "kick", "vimeo.com": "vimeo", "tiktok.com": "tiktok",
         "instagram.com": "instagram", "facebook.com": "facebook", "fb.watch": "facebook", "x.com": "x", "twitter.com": "x", "linkedin.com": "linkedin", "loom.com": "loom",
         "rumble.com": "rumble", "streamyard.com": "streamyard", "drive.google.com": "gdrive", "dropbox.com": "dropbox"}
YOUTUBE = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([\w-]{11})(?![\w-])")


def tidy(text):
    """The link inside whatever was pasted or shared: phones often add the title around it."""
    text = str(text or "").strip()
    m = re.search(r"https?://[^\s<>\"]+", text)
    if m:
        return re.sub(r"^http://", "https://", m[0].rstrip(".,;)"))
    if re.match(r"^[\w-]+(\.[\w-]+)+/\S+$", text):
        return "https://" + text
    raise ValueError("Paste a complete link, starting with https://")


def read(text) -> dict:
    """{kind, name, id, url}: url is the plain form without playlist or tracking parts."""
    url = tidy(text)
    try:
        u = urllib.parse.urlsplit(url)
        host, port = (u.hostname or "").lower().rstrip("."), u.port
    except ValueError:
        raise ValueError("This is not a valid link") from None
    if len(url) > 2000 or u.username or u.password or port not in (None, 443) or "." not in host or re.search(r"[\x00-\x20\\]", url):
        raise ValueError("This is not a valid link to a video")
    kind = next((k for h, k in HOSTS.items() if host == h or host.endswith("." + h)), "file")
    if host in ("archive.org", "www.archive.org") and u.path.startswith("/details/"):
        kind = "archive"                              # a page there; links to its files are direct
    vid = None
    if kind == "youtube":
        m = YOUTUBE.search(url)
        if not m:
            raise ValueError("This YouTube link is not one video. Open the video, tap Share and copy that link")
        vid, url = m[1], f"https://www.youtube.com/watch?v={m[1]}"
    elif kind == "twitch":
        if m := re.search(r"/videos/(\d+)", u.path):
            vid, url = m[1], f"https://www.twitch.tv/videos/{m[1]}"
        elif m := re.search(r"/clip/([\w-]+)", u.path) or (host == "clips.twitch.tv" and re.match(r"/([\w-]+)$", u.path)):
            kind, vid, url = "twitch_clip", m[1], f"https://clips.twitch.tv/{m[1]}"
        else:                                         # a channel link means "live now", which some services bill again and again
            raise ValueError("This Twitch link is a channel. Paste the link of one video or clip")
    elif kind == "kick":
        if not re.search(r"/(videos?|clips?)/", u.path) and "clip=" not in u.query:
            raise ValueError("This Kick link is a channel. Paste the link of one video")
    elif kind == "gdrive":
        if "/folders/" in u.path:
            raise ValueError("This is a Google Drive folder. Paste the link of one video file")
    elif kind == "dropbox":
        if re.match(r"/(scl/fo|sh)/", u.path):
            raise ValueError("This is a Dropbox folder. Paste the link of one video file")
    elif kind == "archive":
        m = re.match(r"/details/([\w.-]+)", u.path)
        if not m:
            raise ValueError("Paste the link of one video at the Internet Archive")
        vid, url = m[1], f"https://archive.org/details/{m[1]}"
    elif kind != "file" and u.path in ("", "/"):
        raise ValueError(f"Paste the link of one {NAMES[kind]} video")
    return {"kind": kind, "name": NAMES[kind], "id": vid or hashlib.sha1(url.encode()).hexdigest()[:16], "url": url}
