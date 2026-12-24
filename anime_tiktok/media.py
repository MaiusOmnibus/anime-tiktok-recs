"""The four media types. AniList files every comic as MANGA and tells them apart
by country of origin, so one database can verify all four.

popular/known are the AniList user counts that make a series well known *for its
type*; the most read manhua has a tenth of the readers of the most watched anime."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Media:
    key: str
    noun: str
    type: str
    country: str
    popular: int
    known: int
    floor: int              # fewer users than this and the scores mean little
    score_shift: int        # community scores run lower for some types
    formats: tuple

    @property
    def comic(self) -> bool:
        return self.type == "MANGA"

    def filters(self) -> dict:
        f = {"type": self.type, "countryOfOrigin": self.country, "format_in": list(self.formats)}
        if self.comic:
            f["status_in"] = ["FINISHED", "RELEASING", "HIATUS"]
        return f


ANIME = Media("anime", "Anime", "ANIME", "JP", 150_000, 40_000, 3000, 0, ("TV", "ONA"))
MANGA = Media("manga", "Manga", "MANGA", "JP", 60_000, 15_000, 1500, 0, ("MANGA",))
MANHWA = Media("manhwa", "Manhwa", "MANGA", "KR", 30_000, 8_000, 1000, -3, ("MANGA",))
MANHUA = Media("manhua", "Manhua", "MANGA", "CN", 8_000, 2_000, 400, -7, ("MANGA",))
ALL = {m.key: m for m in (ANIME, MANGA, MANHWA, MANHUA)}
COMICS = ("manga", "manhwa", "manhua")
KINDS = [*ALL, "mixed"]


def of(entry: dict) -> Media:
    """Which type an AniList entry is."""
    if entry.get("type") != "MANGA":
        return ANIME
    return {"KR": MANHWA, "CN": MANHUA, "TW": MANHUA, "HK": MANHUA}.get(entry.get("countryOfOrigin"), MANGA)


def reword(text: str, kind: str) -> str:
    """Titles are written for anime; this makes them read right for the others."""
    if kind == "anime":
        return text
    if kind == "mixed":
        pairs = [(r"\bAnime\b", "Series"), (r"\bWorth Watching\b", "Worth Your Time"), (r"\bWatch\b", "Try"),
                 (r"\bEpisode\b", "Chapter")]
    else:
        pairs = [(r"\bAnime\b", ALL[kind].noun), (r"\bWatching\b", "Reading"), (r"\bWatch\b", "Read"),
                 (r"\bEpisode\b", "Chapter")]
    keep = "\0"
    text = text.replace("Anime Adaptation", keep)
    for a, b in pairs:
        text = re.sub(a, b, text)
    return text.replace(keep, "Anime Adaptation")
