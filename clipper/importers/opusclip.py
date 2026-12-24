"""OpusClip. The API is part of the Pro (Beta), Max and Business plans. https://help.opus.pro/api-reference/overview"""
import re, time
from . import service

NAME, SITE, KEY_PAGE = "OpusClip", "https://www.opus.pro/pricing", "https://clip.opus.pro/dashboard"
API = "https://api.opus.pro/api/"
SOURCES = {"youtube", "gdrive", "vimeo", "rumble", "twitch", "facebook", "linkedin", "x", "dropbox", "loom", "streamyard"}
COST = "Needs a paid OpusClip plan with API access. 1 credit per minute, at least 10 per video"
FREE, TRIM = False, True


def _call(method, path, key, params=None, body=None):
    h = {"Authorization": "Bearer " + key["api_key"]}
    if key.get("org_id"):
        h["x-opus-org-id"] = key["org_id"]
    return service.call(NAME, method, API + path, key, params, body, h)


def check(key):
    try:
        _call("GET", "brand-templates", key, {"q": "mine"})
    except service.Problem as e:
        if e.again:
            raise


def submit(key, link, opt):
    prefs = {"model": "ClipBasic", "clipDurations": [[30, 60]], "genre": "Auto", "enableAutoHook": False}
    if opt.get("start") or opt.get("end"):
        prefs["range"] = {"startSec": int(opt.get("start") or 0), **({"endSec": int(opt["end"])} if opt.get("end") else {})}
    b = {"videoUrl": link["url"], "curationPref": prefs, "renderPref": {"layoutAspectRatio": "portrait"}}
    if key.get("template_id"):
        b["brandTemplateId"] = key["template_id"]
    d = _call("POST", "clip-projects", key, body=b)
    pid = d.get("id") or d.get("projectId") or (d.get("data") or {}).get("id") if isinstance(d, dict) else None
    if not pid:
        raise service.Problem("OpusClip did not confirm the video. Look in your OpusClip account before sending it again")
    return str(pid)


def poll(key, pid, opt, memo, keep):
    """There is no documented status, so the clips count as complete once their number stays the same for a few minutes."""
    try:
        d = _call("GET", "exportable-clips", key, {"q": "findByProjectId", "projectId": pid, "pageNum": 1, "pageSize": 50})
    except service.Problem as e:
        if "not found" in str(e).lower() and time.time() - opt["sent"] < 1800:
            return None
        raise
    d = d if isinstance(d, list) else d.get("data") or d.get("list") or []
    ready = [c for c in d if c.get("uriForExport")]
    if memo.get("n") != len(d) or len(ready) < len(d):
        memo.update(n=len(d), since=time.time()); keep()
        return None
    if not d:
        if time.time() - opt["sent"] > 2 * 3600:
            raise service.Problem("OpusClip made no clips in two hours. OpusClip says that it returns the credits when a project fails")
        return None
    if time.time() - memo["since"] < 180:
        return None
    return [{"id": c["id"], "url": c["uriForExport"], "title": c.get("title"), "description": c.get("description"), "tags": service.tags(re.sub(r"[^\w#\s]", " ", c.get("hashtags") or "")), "score": None,
             "start": c["timeRanges"][0][0] / 1000 if c.get("timeRanges") else None, "burned": (c.get("renderPref") or {}).get("enableCaption", True)} for c in ready]
