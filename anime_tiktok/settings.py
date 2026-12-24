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
