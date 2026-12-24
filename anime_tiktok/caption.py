"""TikTok caption + hashtag generation from verified info only."""
from __future__ import annotations

import re

from . import media as media_mod
from .info import AnimeInfo

BASE_TAGS = ["#anime", "#animerecommendations", "#animetiktok", "#animetok", "#animerecs", "#fyp"]
MEDIA_TAGS = {
    "anime": BASE_TAGS,
    "manga": ["#manga", "#mangarecommendations", "#mangatok", "#mangarecs", "#fyp"],
    "manhwa": ["#manhwa", "#manhwarecommendations", "#manhwatok", "#webtoon", "#fyp"],
    "manhua": ["#manhua", "#manhuarecommendations", "#manhuatok", "#webtoon", "#fyp"],
    "mixed": ["#anime", "#manga", "#manhwa", "#manhua", "#animetiktok", "#fyp"],
}
TIKTOK_ONLY = ("#fyp", "#animetok", "#mangatok", "#manhwatok", "#manhuatok", "#animetiktok")
MODE_TAGS = {
    "underrated": ["#underratedanime", "#hiddengems"],
    "popular": ["#popularanime"],
    "recent": ["#newanime"],
    "similar": ["#animelike"],
    "best": ["#bestanime"],
}


def _tag(text: str) -> str:
    return "#" + re.sub(r"[^A-Za-z0-9]", "", text).lower()


def build(topic: str, mode: str, items: list[AnimeInfo], extra_terms: list[str],
          hook: str | None = None, hashtags: list[str] | None = None, question: str = "",
          kind: str = "anime") -> dict:
    if hook:                      # a finished title from the category rotation
        first = f"{hook} 👀"
    else:
        first = topic.strip()
        first = f"{first[0].upper() + first[1:]} you need to watch 👀"
    lines = [first, ""]
    for i, a in enumerate(items, 1):
        year = f" ({a.release_year})" if a.release_year else ""
        status = " – still airing" if a.status == "RELEASING" else ""
        noun = f"{media_mod.ALL[a.media].noun} • " if kind == "mixed" else ""
        if a.media != "anime":
            status = ""          # already part of the label
        lines.append(f"{i}. {a.display_title}{year} • {noun}{a.episodes_label} • {a.genre_label}{status}")
    lines += ["", f"{question} Tell me in the comments ⬇️" if question else
              "Which one have you seen? Drop your rating in the comments ⬇️",
              f"Save this for your {'watchlist' if kind == 'anime' else 'reading list' if kind != 'mixed' else 'list'} 📌"]
    tags = list(MEDIA_TAGS[kind])
    tags += [_tag(h) for h in hashtags] if hashtags else MODE_TAGS.get(mode, []) if kind == "anime" else []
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
    body = "\n".join(lines)
    general = [t for t in uniq if t not in TIKTOK_ONLY]
    return {"caption": caption, "hashtags": uniq, "length": len(caption),
            "instagram": body.replace("Save this for", "Swipe through and save this for") + "\n\n"
            + " ".join(dict.fromkeys(general + ["#animecommunity", "#otaku"]))}
