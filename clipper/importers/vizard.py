"""Vizard. Every plan can use the API, the free one included. https://vizard.ai/api/docs/clipping.md"""
import json
from . import service

NAME, SITE, KEY_PAGE = "Vizard", "https://vizard.ai/pricing", "https://vizard.ai/api"
API = "https://elb-api.vizard.ai/hvizard-server-front/open-api/v1/project/"
SOURCES = {"youtube": 2, "gdrive": 3, "vimeo": 4, "streamyard": 5, "tiktok": 6, "x": 7, "twitch": 9, "loom": 10, "facebook": 11, "linkedin": 12, "dropbox": 13, "instagram": 14}
COST = "Free plan: 60 credits a month, 1 credit per minute of video, with Vizard's watermark"
FREE, TRIM = True, True
WHY = {4001: "did not accept the API key. Save a new one in Settings", 4004: "cannot read this video format", 4005: "could not use this video", 4007: "has no credits left for this video. Use a shorter part, or wait for next month's credits",
       4008: "could not open the video. It has to be public or unlisted, and not live", 4009: "did not recognise this link", 4010: "could not detect the spoken language"}


def _call(method, path, key, body=None):
    d = service.call(NAME, method, API + path, key, body=body, headers={"VIZARDAI_API_KEY": key["api_key"]})
    code = d.get("code") if isinstance(d, dict) else None
    if code in (2000, 1000):
        return d
    said = str(d.get("errMsg") or d.get("message") or "") if code is not None else ""
    if code == 4003:
        raise service.Later("Vizard allows only a few videos per hour on this plan", 420, True)
    if code is None:
        raise service.Later("Vizard sent an answer that makes no sense", 120)
    raise service.Problem(f"Vizard {WHY.get(code, 'could not make clips')}" + (f" ({said.rstrip('.')})" if said else ""), again=code == 4001)


def check(key):
    try:
        _call("GET", "query/1", key)                  # any other answer means that the key itself is fine
    except service.Problem as e:
        if e.again:
            raise


def submit(key, link, opt):
    b = {"videoUrl": link["url"], "videoType": SOURCES[link["kind"]], "lang": opt.get("language") or "auto", "preferLength": [2], "ratioOfClip": 1, "maxClipNumber": opt["count"],
         "subtitleSwitch": 0, "headlineSwitch": 0, "projectName": opt["title"][:80]}      # Clipper adds its own subtitles and hook
    for k, name in (("start", "trimStart"), ("end", "trimEnd")):
        if opt.get(k):
            b[name] = int(opt[k])
    d = _call("POST", "create", key, b)
    if not d.get("projectId"):
        raise service.Problem("Vizard did not confirm the video. Look in your Vizard account before sending it again")
    return str(d["projectId"])


def poll(key, pid, opt, memo, keep):
    d = _call("GET", "query/" + pid, key)
    if d["code"] == 1000:
        return None
    out = []
    for v in d.get("videos") or []:
        try:
            topics = json.loads(v.get("relatedTopic") or "[]")
        except ValueError:
            topics = []
        score = float(v["viralScore"]) / 10 if str(v.get("viralScore") or "").replace(".", "", 1).isdigit() else None
        out.append({"id": str(v["videoId"]), "url": v["videoUrl"], "title": v.get("title"), "description": None, "tags": service.tags(["".join(t.split()) for t in topics if isinstance(t, str)]), "score": score, "start": None, "burned": False})
    return out
