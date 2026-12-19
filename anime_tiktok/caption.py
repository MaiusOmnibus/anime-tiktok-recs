"""TikTok caption + hashtag generation from verified info only."""
from __future__ import annotations

import re

from .info import AnimeInfo

BASE_TAGS = ["#anime", "#animerecommendations", "#animetiktok", "#animetok", "#animerecs", "#fyp"]
MODE_TAGS = {
    "underrated": ["#underratedanime", "#hiddengems"],
    "popular": ["#popularanime"],
    "recent": ["#newanime"],
    "similar": ["#animelike"],
    "best": ["#bestanime"],
}


def _tag(text: str) -> str:
    return "#" + re.sub(r"[^A-Za-z0-9]", "", text).lower()


def build(topic: str, mode: str, items: list[AnimeInfo], extra_terms: list[str]) -> dict:
    hook = topic.strip()
    hook = hook[0].upper() + hook[1:]
    lines = [f"{hook} you need to watch 👀", ""]
    for i, a in enumerate(items, 1):
        year = f" ({a.release_year})" if a.release_year else ""
        status = " – still airing" if a.status == "RELEASING" else ""
        lines.append(f"{i}. {a.display_title}{year} • {a.episodes_label} • {a.primary_genre}{status}")
    lines += ["", "Which one have you seen? Drop your rating in the comments ⬇️",
              "Save this for your watchlist 📌"]
    tags = list(BASE_TAGS)
    tags += MODE_TAGS.get(mode, [])
    for term in extra_terms:
        t = _tag(term)
        tags += [t, t + "anime"] if len(t) > 2 else []
    for a in items:
        tags.append(_tag(a.display_title))
    seen, uniq = set(), []
    for t in tags:
        if t not in seen and 3 <= len(t) <= 30:
            seen.add(t)
            uniq.append(t)
    uniq = uniq[:18]
    caption = "\n".join(lines) + "\n\n" + " ".join(uniq)
    return {"caption": caption, "hashtags": uniq, "length": len(caption)}
