"""What every clipping service has in common.

A service is a module with NAME, SITE, KEY_PAGE, SOURCES, COST and three functions:
  check(key)                      raises Problem when the key is not accepted; costs nothing
  submit(key, link, opt) -> id    hands over the link once; opt has count, start, end, title
  poll(key, id, opt, memo, keep)  None while it works, then the clips; memo survives restarts, keep() stores it
A clip is {id, url, title, description, tags, score 0..1 or None, start, burned}. burned: subtitles are already in the picture.
"""
from __future__ import annotations
import json
from .. import http


class Problem(ValueError):
    """Something the user has to know. again: the same request can be polled again without paying twice."""
    def __init__(self, message, again=False):
        super().__init__(message)
        self.again = again


class Later(Exception):
    """The service is busy or limits how often we may ask. refused: it certainly did not take the request."""
    def __init__(self, message, seconds=60, refused=False):
        super().__init__(message)
        self.seconds, self.refused = seconds, refused


def explain(raw):
    """The human part of an error answer."""
    try:
        d = json.loads(raw)
    except ValueError:
        return raw.strip()[:200]
    if isinstance(d, dict):
        for k in ("message", "errorMessage", "errMsg", "error", "detail"):
            if isinstance(d.get(k), str) and d[k].strip():
                return d[k].strip()[:300]
    return raw.strip()[:200]


def call(name, method, url, key, params=None, body=None, headers=None):
    """One request with the usual errors in plain words. Services add their own before this."""
    try:
        return http.request(method, url, params, headers or {"Authorization": "Bearer " + key["api_key"]}, body=body, timeout=60)[0]
    except http.ApiError as e:
        text = explain(e.body)
        if e.status == 401:
            raise Problem(f"{name} did not accept the API key. Save a new one in Settings", again=True) from None
        if e.status == 402:
            raise Problem(f"{name}: not enough credits. {text}") from None
        if e.status == 429 or e.status >= 500:
            wait = e.headers.get("Retry-After") or ""
            raise Later(f"{name} is busy: {text}", min(3600, int(wait)) if wait.isdigit() else 90, e.status == 429) from None
        raise Problem(f"{name}: {text}") from None


def tags(text):
    if isinstance(text, str):
        text = text.replace("#", " ").replace(",", " ").split()
    return [t for t in (str(x).strip().lstrip("#") for x in text or []) if t][:8]
