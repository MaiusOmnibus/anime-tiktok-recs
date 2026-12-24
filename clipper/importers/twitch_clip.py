"""Clips of your own Twitch channel, through Twitch's official download endpoint. Free.
https://dev.twitch.tv/docs/api/reference/#get-clips-download"""
from .. import http
from ..publish import oauth
from . import service

API = "https://api.twitch.tv/helix/"


def _get(path, **p):
    t = oauth.token("twitch")["access_token"]
    try:
        return http.get(API + path, p, {"Client-Id": http.load("twitch")["client_id"], "Authorization": "Bearer " + t})["data"]
    except http.ApiError as e:
        if e.status == 403:
            raise service.Problem("Twitch only gives out clips of your own channel, or of channels where you are an editor") from None
        raise service.Problem(f"Twitch: {service.explain(e.body)}") from None


def fetch(slug) -> dict:
    """The clip as one finished moment."""
    me = _get("users")[0]["id"]
    clip = next(iter(_get("clips", id=slug)), None)
    if not clip:
        raise service.Problem("Twitch does not know this clip. It may have been deleted")
    d = next(iter(_get("clips/downloads", broadcaster_id=clip["broadcaster_id"], editor_id=me, clip_id=slug)), {})
    url = d.get("landscape_download_url") or d.get("portrait_download_url")
    if not url:
        raise service.Problem("Twitch only gives out clips of your own channel, or of channels where you are an editor")
    return {"id": slug, "url": url, "title": clip["title"], "description": None, "tags": [], "score": None, "start": clip.get("vod_offset"), "burned": False}
