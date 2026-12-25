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
    # aims over a rolling week, in percent (priorities.py). Recommendations include similar-series posts
    "targets": {"recommend": 45, "news": 20, "character": 10, "explained": 10, "details": 10, "adaptation": 5},
    "adjustWeekly": True,       # let the weekly review move them towards what performs better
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
learned: dict = {}               # priorities/main on the dashboard, see priorities.py
learned_version: int | None = None


def load(path: str | None) -> dict:
    if path:
        saved = json.loads(Path(path).read_text())
        saved = saved.get("data", saved)
        for k, default in DEFAULTS.items():
            v = saved.get(k)
            if type(v) is type(default):
                current[k] = {**default, **{a: max(0, b) for a, b in v.items() if a in default and type(b) in (int, float)}} \
                    if isinstance(default, dict) else v
        for k in ("mix", "targets"):
            if not sum(current[k].values()):
                current[k] = dict(DEFAULTS[k])
        _load_learned(Path(path).with_name("priorities.json"))
    return current


def _load_learned(path: Path) -> None:
    """What the weekly reviews learned: the saved db_get answer, or just its data. Nothing usable there means the owner's targets."""
    global learned_version
    learned.clear()
    learned_version = None
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    if isinstance(doc, dict):
        learned_version = doc.get("version") if isinstance(doc.get("version"), int) else None
        doc = doc.get("data", doc)
        learned.update(doc if isinstance(doc, dict) else {})
