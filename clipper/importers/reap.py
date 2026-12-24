"""Reap. The API needs a paid plan. https://docs.reap.video"""
from . import service

NAME, SITE, KEY_PAGE = "Reap", "https://reap.video/pricing", "https://reap.video"
API = "https://public.reap.video/api/v1/automation/"
SOURCES = {"youtube", "vimeo", "twitch", "x", "rumble"}
COST = "Needs a paid Reap plan (from $9.99 a month). Uses your plan's minutes"
FREE, TRIM = False, True


def _call(method, path, key, params=None, body=None):
    return service.call(NAME, method, API + path, key, params, body)


def check(key):
    try:
        _call("GET", "get-project-status", key, {"projectId": "0" * 24})
    except service.Problem as e:
        if e.again or "plan" in str(e).lower():
            raise


def submit(key, link, opt):
    b = {"sourceUrl": link["url"], "genre": "talking", "exportResolution": 1080, "exportOrientation": "portrait", "captionsPreset": None, "clipDurations": [[30, 60]]}
    for k, name in (("start", "selectedStart"), ("end", "selectedEnd")):
        if opt.get(k):
            b[name] = opt[k]
    d = _call("POST", "create-clips", key, body=b)
    if not d.get("id"):
        raise service.Problem("Reap did not confirm the video. Look in your Reap account before sending it again")
    return str(d["id"])


def poll(key, pid, opt, memo, keep):
    s = _call("GET", "get-project-status", key, {"projectId": pid})
    state = s.get("status")
    if state in ("failed", "cancelled", "invalid", "expired", "error"):
        raise service.Problem(f"Reap could not make clips from this video ({s.get('message') or s.get('error') or state})")
    if state != "completed":
        return None
    clips, page = [], 1
    while True:
        d = _call("GET", "get-project-clips", key, {"projectId": pid, "page": page, "pageSize": 50})
        clips += d.get("clips") or []
        if page >= (d.get("totalPages") or 1):
            break
        page += 1
    if any(c.get("status") == "processing" for c in clips):
        return None
    clips = sorted((c for c in clips if c.get("clipUrl") and c.get("status") == "completed"), key=lambda c: -(c.get("viralityScore") or 0))
    return [{"id": str(c["id"]), "url": c["clipUrl"], "title": c.get("title"), "description": c.get("caption"), "tags": [], "score": (c.get("viralityScore") or 0) / 10, "start": c.get("startTime"),
             "burned": bool(c.get("enableCaptions", c.get("captionsPreset")))} for c in clips]
