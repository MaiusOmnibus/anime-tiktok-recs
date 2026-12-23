"""Twitch through the official Helix API (app access token)."""
from __future__ import annotations
import re, time
from .. import http
from .youtube import per_hour

_token = {}


def _get(path, **p):
    c = http.load("twitch")
    if not c.get("client_id"):
        raise http.NotConnected("Add a Twitch client id and secret")
    if _token.get("until", 0) < time.time() or _token.get("id") != c["client_id"]:
        t, _ = http.request("POST", "https://id.twitch.tv/oauth2/token", form={"client_id": c["client_id"], "client_secret": c["client_secret"], "grant_type": "client_credentials"})
        _token.update(id=c["client_id"], value=t["access_token"], until=time.time() + t["expires_in"] - 300)
    return http.get("https://api.twitch.tv/helix/" + path, p, {"Client-Id": c["client_id"], "Authorization": "Bearer " + _token["value"]})["data"]


def resolve(handle):
    login = handle.rstrip("/").rsplit("/", 1)[-1].lstrip("@").lower()
    u = _get("users", login=login)
    if not u:
        raise ValueError(f"no Twitch channel called {handle}")
    return u[0]["id"], u[0]["display_name"]


def seconds(d):
    return sum(int(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)([hms])", d))


def _video(v):
    return dict(external_id=v["id"], title=v["title"], url=v["url"], published=v["created_at"], duration=seconds(v["duration"]),
                views=v["view_count"], trending=per_hour(v["view_count"], v["created_at"]), channel=v["user_name"], cc=False)


def recent(user_id):
    return [_video(v) for v in _get("videos", user_id=user_id, first=20) if v["type"] in ("archive", "highlight", "upload")]


def trending(limit=20):
    """Largest streams right now."""
    return [dict(external_id="live-" + s["id"], title=s["title"], url="https://www.twitch.tv/" + s["user_login"], published=s["started_at"], duration=None,
                 views=s["viewer_count"], trending=float(s["viewer_count"]), channel=s["user_name"], cc=False, live=True) for s in _get("streams", first=limit)]


def engagement(video_id, user_id):
    """Moments that viewers already clipped, weighted by clip views."""
    return [{"t": c["vod_offset"] + c["duration"] / 2, "weight": 1 + c["view_count"] ** 0.5}
            for c in _get("clips", broadcaster_id=user_id, first=100) if c.get("video_id") == video_id and c.get("vod_offset") is not None]
