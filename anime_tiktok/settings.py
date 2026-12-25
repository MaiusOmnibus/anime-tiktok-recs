"""What the dashboard controls. `--settings FILE` on the command line takes the
dashboard's saved settings; anything missing there keeps the default below."""
from __future__ import annotations

import json
from pathlib import Path

DEFAULTS = {
    "autoGenerate": True,
    "autoPost": True,
    "postsPerDay": 1,
    "mix": {"anime": 25, "manga": 25, "manhwa": 25, "manhua": 25},
    "mixedEvery": 8,            # one post in this many covers several media types; 0 = never
    "openingSlide": True,
    "closingSlide": True,
    "disabledCategories": [],
    # other formats (formats.py, features.py)
    "featuresOn": True,
    "featureShare": 65,         # percent of automatic posts that use them; the rest are recommendations
    # news module (news.py)
    "newsOn": True,
    "newsAutoPost": True,       # queue finished news posts; off = leave them ready on the dashboard
    "newsPerDay": 2,            # the most news posts a day, breaking news and recaps together
    "newsDaily": True,
    "newsWeekly": True,
    "newsUpcoming": True,       # "Anime releasing next month"
    "newsRumors": False,        # rumors are never presented as fact; when on, they get a RUMOR label
    "newsTiming": "queue",      # "queue" = next free Buffer slot, "soon" = its own time, minutes after it is made
}
current = json.loads(json.dumps(DEFAULTS))


def load(path: str | None) -> dict:
    if path:
        saved = json.loads(Path(path).read_text())
        saved = saved.get("data", saved)
        for k, default in DEFAULTS.items():
            v = saved.get(k)
            if type(v) is type(default):
                current[k] = {**default, **{a: max(0, b) for a, b in v.items() if a in default}} \
                    if isinstance(default, dict) else v
        if not sum(current["mix"].values()):
            current["mix"] = dict(DEFAULTS["mix"])
    return current
