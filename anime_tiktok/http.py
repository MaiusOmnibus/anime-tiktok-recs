"""Polite HTTP helpers: rate limiting, retries with backoff, on-disk caching."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import requests

from . import config

_session = requests.Session()
_session.headers["User-Agent"] = config.USER_AGENT
_last_call: dict[str, float] = {}

# Minimum seconds between calls per host (AniList: 90 req/min, Jikan: 3 req/s & 60/min).
_MIN_INTERVAL = {"graphql.anilist.co": 0.8, "api.jikan.moe": 1.1}


def _throttle(host: str) -> None:
    gap = _MIN_INTERVAL.get(host, 0.2)
    last = _last_call.get(host, 0.0)
    wait = gap - (time.time() - last)
    if wait > 0:
        time.sleep(wait)
    _last_call[host] = time.time()


def request(method: str, url: str, *, retries: int = 4, timeout: int = 30, **kw) -> requests.Response:
    host = url.split("/")[2]
    err: Exception | None = None
    for attempt in range(retries):
        _throttle(host)
        try:
            r = _session.request(method, url, timeout=timeout, **kw)
            if r.status_code == 429:
                wait = int(r.headers.get("Retry-After", 2 ** (attempt + 1)))
                time.sleep(min(wait, 65))
                continue
            if r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            return r
        except requests.RequestException as e:  # network hiccup
            err = e
            time.sleep(2 ** attempt)
    if err:
        raise err
    raise RuntimeError(f"{method} {url} failed after {retries} attempts")


def cached_json(key: str, fetch, max_age_s: int = 6 * 3600):
    path = config.CACHE_DIR / (hashlib.sha1(key.encode()).hexdigest() + ".json")
    if path.exists() and time.time() - path.stat().st_mtime < max_age_s:
        return json.loads(path.read_text())
    data = fetch()
    path.write_text(json.dumps(data))
    return data


def download(url: str, dest: Path, attempts: int = 3) -> Path:
    import io
    from PIL import Image
    last = None
    for _ in range(attempts):
        r = request("GET", url)
        r.raise_for_status()
        ctype = r.headers.get("Content-Type", "")
        if not ctype.startswith("image/"):
            raise ValueError(f"Not an image ({ctype}): {url}")
        try:  # reject truncated / corrupt transfers
            Image.open(io.BytesIO(r.content)).load()
        except Exception as e:
            last = e
            time.sleep(1)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r.content)
        return dest
    raise ValueError(f"Corrupt image after {attempts} attempts: {url} ({last})")
