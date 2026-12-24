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

from . import anilist, jikan, media as media_mod

# Tie-breaker and fallback order (most specific first) for genres whose
# prominence can't be told apart from AniList's tag ranks.
GENRE_PRIORITY = [
    "Mecha", "Sports", "Music", "Mahou Shoujo", "Horror", "Sci-Fi", "Psychological",
    "Mystery", "Thriller", "Romance", "Slice of Life", "Fantasy", "Supernatural",
    "Comedy", "Action", "Adventure", "Drama", "Ecchi",
]

# AniList lists genres alphabetically with no weighting, but its tags carry a
# community rank (0-100) for how central they are. A genre is as prominent as
# its strongest matching tag: tag categories first, then individual tags.
GENRE_TAG_CATEGORIES = {
    "Action": ["Theme-Action"],
    "Comedy": ["Theme-Comedy"],
    "Drama": ["Theme-Drama"],
    "Fantasy": ["Theme-Fantasy"],
    "Mecha": ["Theme-Sci-Fi-Mecha"],
    "Music": ["Theme-Arts-Music"],
    "Romance": ["Theme-Romance"],
    "Sci-Fi": ["Theme-Sci-Fi", "Theme-Sci-Fi-Mecha"],
    "Slice of Life": ["Theme-Slice of Life"],
    "Sports": ["Theme-Game-Sport", "Theme-Game-Card & Board Game"],
}
GENRE_TAGS = {
    "Adventure": ["Travel"],
    "Horror": ["Body Horror", "Cosmic Horror", "Gore", "Zombie"],
    "Mahou Shoujo": ["Henshin"],
    "Music": ["Idol"],
    "Mystery": ["Detective"],
    "Psychological": ["Philosophy", "Memory Manipulation", "Death Game", "Dissociative Identities"],
    "Sci-Fi": ["Aliens", "Artificial Intelligence", "Cyborg", "Robots", "Space", "Time Manipulation"],
    "Supernatural": ["Demons", "Ghost", "Urban Fantasy", "Vampire", "Youkai"],
    "Thriller": ["Conspiracy", "Crime", "Death Game"],
}
MIN_GENRE_RANK = 70   # a tag this strong means the genre is a main part of the show
MAX_GENRES = 3
FILL_GENRES = 2       # show at least this many when the anime has them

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
    prominent_genres: list[str]   # primary first, what the card and caption show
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
    media: str = "anime"
    alternative_titles: list[str] = field(default_factory=list)
    synopsis: str = ""
    official_links: list[dict] = field(default_factory=list)

    @property
    def genre_label(self) -> str:
        return " / ".join(self.prominent_genres)

    def info_line(self, show_media: bool = False) -> str:
        """The line under the title on a slide."""
        noun = [media_mod.ALL[self.media].noun] if show_media else []
        if self.media == "anime":
            return " • ".join(noun + [self.episodes_label, self.genre_label])
        genres = " / ".join(self.prominent_genres[:2])
        return " • ".join(noun + [self.episodes_label, genres])

    def to_dict(self) -> dict:
        return asdict(self)


def released_episodes(media: dict) -> int | None:
    """Episodes out so far, or for a comic its chapter count (0 when still running and not known)."""
    if media.get("type") == "MANGA":
        return media.get("chapters") or media.get("chapters_now") or 0
    if media["status"] == "FINISHED":
        return media.get("episodes")
    if media["status"] == "RELEASING":
        nxt = media.get("nextAiringEpisode")
        if nxt:
            return max(nxt["episode"] - 1, 0)
        return media.get("episodes")
    return None


def status_running(media: dict) -> bool:
    return media["status"] != "FINISHED"


def genre_rank(genre: str, tags: list[dict]) -> int:
    """Rank (0-100) of the strongest tag pointing at this genre, 0 if none."""
    categories = GENRE_TAG_CATEGORIES.get(genre, [])
    names = GENRE_TAGS.get(genre, [])
    return max((t.get("rank") or 0 for t in tags
                if t.get("category") in categories or t["name"] in names), default=0)


def pick_genres(genres: list[str], tags: list[dict], preferred: list[str] | None = None) -> list[str]:
    """The show's most prominent genres, strongest first. Only genres AniList
    lists for the show are used. The topic's genre always leads if present."""
    preferred = preferred or []
    ranks = {g: genre_rank(g, tags) for g in genres}

    def order(g: str):
        return (preferred.index(g) if g in preferred else len(preferred),
                -ranks[g] if ranks[g] >= MIN_GENRE_RANK else 0,
                GENRE_PRIORITY.index(g) if g in GENRE_PRIORITY else len(GENRE_PRIORITY))

    ordered = sorted(genres, key=order)
    strong = [g for g in ordered if g in preferred or ranks[g] >= MIN_GENRE_RANK]
    weak = [g for g in ordered if g not in strong]
    picked = strong[:MAX_GENRES]
    picked += weak[:max(0, FILL_GENRES - len(picked))]
    return picked or ["Anime"]


def build_info(media: dict, preferred_genres: list[str] | None = None, cross_check: bool = True) -> AnimeInfo:
    eps = released_episodes(media)
    comic = media.get("type") == "MANGA"
    if not eps and not comic:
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
    if comic and status_running(media):
        verification["chapters_so_far"] = {"count": eps, "from": media.get("chapters_source") or
                                           "the newest chapter that several up-to-date AniList readers agree on"}
    mal_url = f"https://myanimelist.net/{'manga' if comic else 'anime'}/{media['idMal']}" if media.get("idMal") else None
    if cross_check and media.get("idMal"):
        mal = (jikan.manga if comic else jikan.anime)(media["idMal"])
        if mal and comic:
            mal["year"] = (((mal.get("published") or {}).get("prop") or {}).get("from") or {}).get("year")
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
            year = media.get("seasonYear") or (media.get("startDate") or {}).get("year")
            if year and mal.get("year") and abs(mal["year"] - year) > 1:
                warnings.append(f"Release year differs: AniList {year} vs MAL {mal['year']}.")
            if not title_en and mal.get("title_english"):
                display = mal["title_english"]
                warnings.append("English title taken from MyAnimeList.")

    genres = media.get("genres") or []
    prominent = pick_genres(genres, media.get("tags") or [], preferred_genres)
    status = media["status"]
    return AnimeInfo(
        anilist_id=media["id"],
        mal_id=media.get("idMal"),
        title_english=title_en or "",
        title_romaji=title_ro,
        display_title=display,
        episodes=eps,
        episodes_label=_comic_label(eps, status) if comic else
        f"{eps} Episode{'s' if eps != 1 else ''}" + ("+" if status == "RELEASING" else ""),
        primary_genre=prominent[0],
        prominent_genres=prominent,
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
        media=media_mod.of(media).key,
        alternative_titles=[t for t in dict.fromkeys([title_ro, media["title"].get("native"), *(media.get("synonyms") or [])])
                            if t and t != display],
        synopsis=re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", media.get("description") or "")).strip(),
        official_links=[{"site": x["site"], "url": x["url"]} for x in media.get("externalLinks") or []
                        if x.get("type") in ("STREAMING", "INFO")],
    )


def _comic_label(chapters: int, status: str) -> str:
    word = {"FINISHED": "Completed", "HIATUS": "On hiatus"}.get(status, "Ongoing")
    more = "" if status == "FINISHED" else "+"      # new ones may be out by the time the post is seen
    return f"{word} • {chapters}{more} Chapters" if chapters else word


def is_sequel(media: dict) -> bool:
    """True if this entry continues an earlier TV/ONA season (so it's not a
    good standalone recommendation)."""
    for e in (media.get("relations") or {}).get("edges", []):
        # any anime prequel (TV, OVA, movie, special) means this continues a story
        if e["relationType"] == "PREQUEL" and e["node"]["type"] == media.get("type", "ANIME"):
            return True
    titles = " ".join(t for t in (media.get("title") or {}).values() if t)
    return bool(re.search(r"(season\s*\d|\d+(st|nd|rd|th)\s+season|\bpart\s*\d|\s(II|III|IV)\b|\s[2-9]$)", titles, re.I))


def franchise_ids(media: dict) -> set[int]:
    ids = {media["id"]}
    for e in (media.get("relations") or {}).get("edges", []):
        if e["relationType"] in ("PREQUEL", "SEQUEL", "PARENT", "SIDE_STORY", "SPIN_OFF", "ALTERNATIVE",
                                 "SOURCE", "ADAPTATION"):
            ids.add(e["node"]["id"])
    return ids


def slug(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    return re.sub(r"[\s_-]+", "_", text.strip()).strip("_")


def output_filename(info: AnimeInfo) -> str:
    """e.g. Sonny_Boy_12_Episodes_SciFi.png"""
    genre = re.sub(r"[^A-Za-z0-9]", "", info.primary_genre)
    if info.media != "anime":
        return f"{slug(info.display_title)}_{info.media.title()}_{genre}.png"
    return f"{slug(info.display_title)}_{info.episodes}_Episodes_{genre}.png"


def resolve(title_or_id: str | int, kind: str = "anime") -> dict:
    if isinstance(title_or_id, int) or str(title_or_id).isdigit():
        return anilist.get_media(int(title_or_id))
    m = media_mod.ALL[kind]
    return anilist.search_title(str(title_or_id), m.type, m.country if m.comic else None)
