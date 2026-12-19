"""Builds a verified information record for one anime.

Rules:
* Every field comes from a database response - nothing is guessed.
* Episode count is for this single AniList entry (one season / series entry),
  so sequels, movies, OVAs and spin-offs are never added to it.
* For airing shows the count is the number of episodes released so far.
* Jikan/MyAnimeList is used as an independent cross-check when reachable.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from . import anilist, jikan

# When a show has several genres, AniList lists them alphabetically, so the
# "primary" genre is chosen by how distinctive each genre is for a
# recommendation post (most specific first). The topic's genre wins if present.
GENRE_PRIORITY = [
    "Mecha", "Sports", "Music", "Mahou Shoujo", "Horror", "Sci-Fi", "Psychological",
    "Mystery", "Thriller", "Romance", "Slice of Life", "Fantasy", "Supernatural",
    "Comedy", "Action", "Adventure", "Drama", "Ecchi",
]

STATUS_LABEL = {
    "FINISHED": "Finished", "RELEASING": "Airing", "NOT_YET_RELEASED": "Not yet released",
    "CANCELLED": "Cancelled", "HIATUS": "On hiatus",
}


@dataclass
class AnimeInfo:
    anilist_id: int
    mal_id: int | None
    title_english: str
    title_romaji: str
    display_title: str
    episodes: int
    episodes_label: str
    primary_genre: str
    genres: list[str]
    release_year: int | None
    status: str
    status_label: str
    format: str
    studios: list[str]
    average_score: int | None
    popularity: int | None
    anilist_url: str
    mal_url: str | None
    verified_at: str
    verification: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def released_episodes(media: dict) -> int | None:
    if media["status"] == "FINISHED":
        return media.get("episodes")
    if media["status"] == "RELEASING":
        nxt = media.get("nextAiringEpisode")
        if nxt:
            return max(nxt["episode"] - 1, 0)
        return media.get("episodes")
    return None


def pick_primary_genre(genres: list[str], preferred: list[str] | None = None) -> str:
    for g in preferred or []:
        if g in genres:
            return g
    for g in GENRE_PRIORITY:
        if g in genres:
            return g
    return genres[0] if genres else "Anime"


def build_info(media: dict, preferred_genres: list[str] | None = None, cross_check: bool = True) -> AnimeInfo:
    eps = released_episodes(media)
    if not eps:
        raise ValueError(f"No verified episode count for AniList {media['id']}")
    title_en = media["title"].get("english")
    title_ro = media["title"]["romaji"]
    display = title_en or title_ro
    warnings: list[str] = []
    if not title_en:
        warnings.append("No official English title on AniList; romaji title used.")

    verification = {
        "anilist": {"id": media["id"], "episodes": media.get("episodes"),
                    "released_episodes": eps, "status": media["status"]},
        "jikan": "skipped",
    }
    mal_url = f"https://myanimelist.net/anime/{media['idMal']}" if media.get("idMal") else None
    if cross_check and media.get("idMal"):
        mal = jikan.anime(media["idMal"])
        if mal is None:
            verification["jikan"] = "unreachable - cross-check skipped"
        else:
            verification["jikan"] = {
                "mal_id": mal["mal_id"], "title_english": mal.get("title_english"),
                "episodes": mal.get("episodes"), "status": mal.get("status"), "year": mal.get("year"),
                "genres": [g["name"] for g in mal.get("genres", [])],
            }
            if media["status"] == "FINISHED" and mal.get("episodes") and mal["episodes"] != eps:
                warnings.append(f"Episode count differs: AniList {eps} vs MAL {mal['episodes']}.")
            if not title_en and mal.get("title_english"):
                display = mal["title_english"]
                warnings.append("English title taken from MyAnimeList.")

    genres = media.get("genres") or []
    status = media["status"]
    return AnimeInfo(
        anilist_id=media["id"],
        mal_id=media.get("idMal"),
        title_english=title_en or "",
        title_romaji=title_ro,
        display_title=display,
        episodes=eps,
        episodes_label=f"{eps} Episode{'s' if eps != 1 else ''}" + ("+" if status == "RELEASING" else ""),
        primary_genre=pick_primary_genre(genres, preferred_genres),
        genres=genres,
        release_year=media.get("seasonYear") or (media.get("startDate") or {}).get("year"),
        status=status,
        status_label=STATUS_LABEL.get(status, status.title()),
        format=media.get("format") or "",
        studios=[s["name"] for s in (media.get("studios") or {}).get("nodes", [])],
        average_score=media.get("averageScore"),
        popularity=media.get("popularity"),
        anilist_url=media.get("siteUrl") or f"https://anilist.co/anime/{media['id']}",
        mal_url=mal_url,
        verified_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        verification=verification,
        warnings=warnings,
    )


def is_sequel(media: dict) -> bool:
    """True if this entry continues an earlier TV/ONA season (so it's not a
    good standalone recommendation)."""
    for e in (media.get("relations") or {}).get("edges", []):
        # any anime prequel (TV, OVA, movie, special) means this continues a story
        if e["relationType"] == "PREQUEL" and e["node"]["type"] == "ANIME":
            return True
    titles = " ".join(t for t in (media.get("title") or {}).values() if t)
    return bool(re.search(r"(season\s*\d|\d+(st|nd|rd|th)\s+season|\bpart\s*\d|\s(II|III|IV)\b|\s[2-9]$)", titles, re.I))


def franchise_ids(media: dict) -> set[int]:
    ids = {media["id"]}
    for e in (media.get("relations") or {}).get("edges", []):
        if e["relationType"] in ("PREQUEL", "SEQUEL", "PARENT", "SIDE_STORY", "SPIN_OFF", "ALTERNATIVE"):
            ids.add(e["node"]["id"])
    return ids


def slug(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    return re.sub(r"[\s_-]+", "_", text.strip()).strip("_")


def output_filename(info: AnimeInfo) -> str:
    """e.g. Sonny_Boy_12_Episodes_SciFi.png"""
    genre = re.sub(r"[^A-Za-z0-9]", "", info.primary_genre)
    return f"{slug(info.display_title)}_{info.episodes}_Episodes_{genre}.png"


def resolve(title_or_id: str | int) -> dict:
    if isinstance(title_or_id, int) or str(title_or_id).isdigit():
        return anilist.get_media(int(title_or_id))
    return anilist.search_title(str(title_or_id))
