"""Klap. Pay per use, no subscription. https://docs.klap.app"""
from . import service

NAME, SITE, KEY_PAGE = "Klap", "https://docs.klap.app/pricing", "https://klap.app/rest-api"
API = "https://api.klap.app/v2/"
SOURCES = {"youtube", "twitch", "vimeo", "loom", "gdrive", "dropbox"}
COST = "Pay per use, no subscription: $0.44 per video and $0.80 per finished clip"
FREE, TRIM = False, False
PRICE = lambda count: round(0.44 + count * (0.32 + 0.48), 2)


def _call(method, path, key, body=None):
    return service.call(NAME, method, API + path, key, body=body)


def check(key):
    try:
        _call("GET", "tasks/clipper-key-check", key)
    except service.Problem as e:
        if e.again:
            raise


def submit(key, link, opt):
    # a live stream would be billed again every half hour, so following one stops after the shortest time Klap accepts
    d = _call("POST", "tasks/video-to-shorts", key, {"source_video_url": link["url"], "name": opt["title"][:80], "target_clip_count": opt["count"], "max_clip_count": opt["count"], "min_duration": 20, "max_duration": 60,
                                                       "target_duration": 45, "max_live_duration": 600, "editing_options": {"captions": False, "emojis": False, "intro_title": False, "reframe": True}, "dimensions": {"width": 1080, "height": 1920}})
    if not d.get("id"):
        raise service.Problem("Klap did not confirm the video. Look in your Klap account before sending it again")
    return str(d["id"])


def poll(key, pid, opt, memo, keep):
    """Clips are rendered on request, and each request is billed, so every order is written down at once."""
    if "folder" not in memo:
        t = _call("GET", "tasks/" + pid, key)
        if t.get("status") == "error":
            raise service.Problem(f"Klap could not make clips from this video ({t.get('error_message') or t.get('error_code') or 'no reason given'})")
        if t.get("status") != "ready":
            return None
        found = _call("GET", f"projects/{t['output_id']}", key)
        found.sort(key=lambda p: -(p.get("virality_score") or 0))
        memo.update(folder=t["output_id"], clips=[{"id": p["id"], "title": p.get("name"), "score": p.get("virality_score")} for p in found[:opt["count"]]])
        keep()
    base, out, open_ = f"projects/{memo['folder']}/", [], False
    for c in memo["clips"]:
        if "export" not in c:
            if c.get("ordered"):                      # sent, but the answer never came: do not pay a second time
                continue
            c["ordered"] = True; keep()
            try:
                c["export"] = _call("POST", f"{base}{c['id']}/exports", key, {})["id"]
            except (service.Problem, service.Later) as e:
                if getattr(e, "refused", True):       # nothing was ordered
                    c.pop("ordered"); keep()
                raise
            keep()
        e = _call("GET", f"{base}{c['id']}/exports/{c['export']}", key)
        if e.get("status") == "ready" and e.get("src_url"):
            s = c["score"]
            out.append({"id": c["id"], "url": e["src_url"], "title": c["title"], "description": None, "tags": [], "score": s if s is None or s <= 1 else s / 100, "start": None, "burned": False})
        elif e.get("status") != "error":
            open_ = True
    return None if open_ else out
