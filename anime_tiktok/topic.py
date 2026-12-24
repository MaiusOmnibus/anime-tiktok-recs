"""Turns a free-text topic ("5 underrated isekai anime") into AniList filters
and a ranked list of candidate anime."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import anilist, comics, info as info_mod, screenshots

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10}

GENRE_ALIASES = {
    "scifi": "Sci-Fi", "sci fi": "Sci-Fi", "science fiction": "Sci-Fi", "sci-fi": "Sci-Fi",
    "slice of life": "Slice of Life", "sol": "Slice of Life", "romcom": "Romance",
    "rom com": "Romance", "magical girl": "Mahou Shoujo", "robot": "Mecha", "robots": "Mecha",
    "scary": "Horror", "sport": "Sports", "funny": "Comedy", "psychological": "Psychological",
}
TAG_ALIASES = {
    "isekai": "Isekai", "time travel": "Time Manipulation", "time loop": "Time Loop",
    "villainess": "Villainess", "reincarnation": "Reincarnation", "cgdct": "Cute Girls Doing Cute Things",
    "survival": "Survival", "dark fantasy": "Dark Fantasy", "post apocalyptic": "Post-Apocalyptic",
    "post-apocalyptic": "Post-Apocalyptic", "cyberpunk": "Cyberpunk", "vampire": "Vampire",
    "vampires": "Vampire", "idol": "Idol", "school": "School", "martial arts": "Martial Arts",
    "detective": "Detective", "military": "Military", "samurai": "Samurai", "cooking": "Food",
    "food": "Food", "space": "Space", "zombie": "Zombie", "zombies": "Zombie", "demons": "Demons",
    "overpowered": "Super Power", "op mc": "Super Power", "music": "Music", "band": "Band",
    "found family": "Found Family", "tragedy": "Tragedy", "iyashikei": "Iyashikei",
}


# When the topic is a tag (not a genre), which genre label best represents it
TAG_GENRE_HINT = {
    "Isekai": ["Fantasy", "Adventure"], "Reincarnation": ["Fantasy"], "Villainess": ["Romance", "Fantasy"],
    "Cyberpunk": ["Sci-Fi"], "Space": ["Sci-Fi"], "Post-Apocalyptic": ["Sci-Fi"], "Time Loop": ["Sci-Fi"],
    "Time Manipulation": ["Sci-Fi"], "Vampire": ["Supernatural", "Horror"], "Zombie": ["Horror"],
    "Idol": ["Music"], "Band": ["Music"], "Detective": ["Mystery"], "Military": ["Action"],
    "Martial Arts": ["Action"], "Samurai": ["Action"], "Dark Fantasy": ["Fantasy"], "Food": ["Slice of Life"],
    "Iyashikei": ["Slice of Life"], "Cute Girls Doing Cute Things": ["Slice of Life"], "Survival": ["Thriller"],
    "Tragedy": ["Drama"], "Found Family": ["Slice of Life"], "Demons": ["Fantasy", "Supernatural"],
}


@dataclass
class TopicQuery:
    raw: str
    count: int = 5
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    mode: str = "best"            # underrated | popular | best | recent | similar
    like_title: str | None = None
    year_from: int | None = None
    year_to: int | None = None

    @property
    def preferred_genres(self) -> list[str]:
        out = list(self.genres)
        for t in self.tags:
            out += [g for g in TAG_GENRE_HINT.get(t, []) if g not in out]
        return out

    def filters(self) -> dict:
        f: dict = {}
        if self.genres:
            f["genre_in"] = self.genres
        if self.tags:
            f["tag_in"] = self.tags
            f["minimumTagRank"] = 75  # tag must be central to the show, not incidental
        if self.mode == "underrated":
            f.update(sort=["SCORE_DESC"], popularity_lesser=70000, averageScore_greater=68)
        elif self.mode == "popular":
            f.update(sort=["POPULARITY_DESC"])
        elif self.mode == "recent":
            f.update(sort=["SCORE_DESC"], popularity_greater=5000)
        else:
            f.update(sort=["SCORE_DESC"], popularity_greater=8000)
        if self.year_from:
            f["startDate_greater"] = self.year_from * 10000
        if self.year_to:
            f["startDate_lesser"] = (self.year_to + 1) * 10000
        return f


def parse(topic: str, current_year: int) -> TopicQuery:
    t = topic.lower().strip()
    q = TopicQuery(raw=topic)
    m = re.search(r"\b(\d{1,2})\b(?!\d)", t)
    if m and not re.fullmatch(r"(19|20)\d\d", m.group(1)):
        q.count = int(m.group(1))
    else:
        for w, n in NUM_WORDS.items():
            if re.search(rf"\b{w}\b", t):
                q.count = n
                break
    q.count = max(1, min(q.count, 10))

    like = re.search(r"(?:like|similar to)\s+(.+)$", topic, re.I)
    if like:
        q.mode, q.like_title = "similar", like.group(1).strip(" \"'")
        return q

    if re.search(r"underrated|hidden gem|slept on|overlooked|obscure|lesser.known", t):
        q.mode = "underrated"
    elif re.search(r"popular|most watched|mainstream", t):
        q.mode = "popular"
    elif re.search(r"\bnew\b|recent|this year|latest", t):
        q.mode = "recent"
        q.year_from = current_year - 1
    years = [int(y) for y in re.findall(r"\b(19[6-9]\d|20[0-4]\d)\b", t)]
    if years:
        q.year_from, q.year_to = min(years), max(years)
    if re.search(r"\b(90s|1990s)\b", t):
        q.year_from, q.year_to = 1990, 1999
    if re.search(r"\b(80s|1980s)\b", t):
        q.year_from, q.year_to = 1980, 1989
    if re.search(r"\b(2000s)\b", t):
        q.year_from, q.year_to = 2000, 2009

    genres = anilist.genre_collection()
    for g in genres:
        if re.search(rf"\b{re.escape(g.lower())}\b", t) and g not in q.genres:
            q.genres.append(g)
    for alias, g in GENRE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", t) and g not in q.genres:
            q.genres.append(g)
    tag_names = {tg["name"].lower(): tg["name"] for tg in anilist.tag_collection() if not tg["isAdult"]}
    for alias, tg in TAG_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", t) and tg.lower() in tag_names and tg not in q.tags:
            q.tags.append(tg)
    for low, name in tag_names.items():
        if len(low) > 4 and re.search(rf"\b{re.escape(low)}\b", t) and name not in q.tags \
                and name not in q.genres:
            q.tags.append(name)
    # "music" is both a genre and a tag - keep it as the genre only
    q.tags = [x for x in q.tags if x not in q.genres]
    return q


def usable(media: dict) -> bool:
    """A standalone show with a verified episode count and enough official stills.
    For a comic: enough chapters and official cover art."""
    if media.get("type") == "MANGA":
        return comics.usable(media)
    return (not media.get("isAdult") and media.get("format") in ("TV", "ONA")
            and media["status"] in ("FINISHED", "RELEASING") and not info_mod.is_sequel(media)
            and (info_mod.released_episodes(media) or 0) >= 4 and screenshots.has_enough_thumbnails(media))


def find_anime(q: TopicQuery, exclude_ids: set[int], max_pages: int = 20) -> list[dict]:
    """Candidate AniList media for the topic, best first, filtered to
    standalone entries with verified episode counts and enough real episode
    screenshots available."""
    pool: list[dict]
    if q.mode == "similar":
        base = anilist.search_title(q.like_title)
        exclude_ids = exclude_ids | info_mod.franchise_ids(base)
        pool = anilist.recommendations(base["id"], per_page=50)
        pages = [pool]
    else:
        pages = []
        page, more = 1, True
        while more and page <= max_pages:
            media, more = anilist.discover(page=page, **q.filters())
            pages.append(media)
            page += 1
            eligible = [m for p in pages for m in p if m["id"] not in exclude_ids and not info_mod.is_sequel(m)
                        and screenshots.has_enough_thumbnails(m)]
            if len(eligible) >= q.count * 3:
                break
    out, seen_franchise = [], set()
    for media in (m for p in pages for m in p):
        if media["id"] in exclude_ids or media["id"] in seen_franchise:
            continue
        if not usable(media):
            continue
        out.append(media)
        seen_franchise |= info_mod.franchise_ids(media)
    if q.tags and q.mode != "similar":
        # relevance: how central the topic's tags are to the show, plus quality
        def relevance(m):
            ranks = {t["name"]: t["rank"] for t in m.get("tags") or []}
            tag_fit = sum(ranks.get(t, 0) for t in q.tags) / len(q.tags)
            return (m.get("averageScore") or 0) + 0.5 * (tag_fit - 75)
        out.sort(key=relevance, reverse=True)
    return out
