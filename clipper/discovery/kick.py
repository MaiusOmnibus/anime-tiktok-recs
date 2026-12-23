"""Kick through its official public API. It reports live streams; it has no endpoint for past videos,
so a stream is recorded when it is seen live and the recording is attached by hand."""
from __future__ import annotations
import time
from .. import http

_token = {}


def _get(path, **p):
    c = http.load("kick")
    if not c.get("client_id"):
        raise http.NotConnected("Add a Kick client id and secret")
    if _token.get("until", 0) < time.time() or _token.get("id") != c["client_id"]:
        t, _ = http.request("POST", "https://id.kick.com/oauth/token", form={"client_id": c["client_id"], "client_secret": c["client_secret"], "grant_type": "client_credentials"})
        _token.update(id=c["client_id"], value=t["access_token"], until=time.time() + int(t["expires_in"]) - 300)
    return http.get("https://api.kick.com/public/v1/" + path, p, {"Authorization": "Bearer " + _token["value"]})["data"]


def resolve(handle):
    slug = handle.rstrip("/").rsplit("/", 1)[-1].lstrip("@").lower()
    c = _get("channels", slug=slug)
    if not c:
        raise ValueError(f"no Kick channel called {handle}")
    return str(c[0]["broadcaster_user_id"]), c[0]["slug"]


def _live(s):
    start = s.get("started_at") or ""
    return dict(external_id=f"live-{s['broadcaster_user_id']}-{start[:16]}", title=s.get("stream_title") or s["slug"], url="https://kick.com/" + s["slug"], published=start,
                duration=None, views=s.get("viewer_count"), trending=float(s.get("viewer_count") or 0), channel=s["slug"], cc=False, live=True)


def recent(user_id):
    return [_live(s) for s in _get("livestreams", broadcaster_user_id=user_id)]


def trending(limit=20):
    return [_live(s) for s in _get("livestreams", limit=limit, sort="viewer_count")]
