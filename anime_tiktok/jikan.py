"""Jikan (unofficial MyAnimeList API, https://jikan.moe) - independent cross-check.

Jikan is optional: if it is unreachable the pipeline records that the
cross-check was skipped instead of failing."""
from __future__ import annotations

from . import http

API = "https://api.jikan.moe/v4"
_down = False  # circuit breaker: stop calling Jikan for this run after a network failure


def _get(path: str) -> dict | None:
    global _down
    if _down:
        return None

    def fetch():
        r = http.request("GET", f"{API}{path}", retries=2, timeout=8)
        if r.status_code != 200:
            return {"_status": r.status_code}
        return r.json()

    try:
        data = http.cached_json("jikan:" + path, fetch)
    except Exception:
        _down = True
        return None
    if not data or "_status" in data:
        return None
    return data


def anime(mal_id: int) -> dict | None:
    d = _get(f"/anime/{mal_id}")
    return d.get("data") if d else None


def manga(mal_id: int) -> dict | None:
    d = _get(f"/manga/{mal_id}")
    return d.get("data") if d else None


def episode_videos(mal_id: int) -> list[dict]:
    """Official episode thumbnails MAL lists for the show (served by Crunchyroll)."""
    out, page = [], 1
    while page <= 5:
        d = _get(f"/anime/{mal_id}/videos/episodes?page={page}")
        if not d:
            break
        out.extend(d.get("data", []))
        if not d.get("pagination", {}).get("has_next_page"):
            break
        page += 1
    return out
