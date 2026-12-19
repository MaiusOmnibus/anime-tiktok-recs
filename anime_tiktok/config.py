"""Central configuration. Override any value with an environment variable of the
same name prefixed ANIME_TIKTOK_ (e.g. ANIME_TIKTOK_OUTPUT_DIR=/path)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default):
    v = os.environ.get(f"ANIME_TIKTOK_{name}")
    if v is None:
        return default
    return type(default)(v) if not isinstance(default, Path) else Path(v)


ASSETS = ROOT / "assets"
DATA_DIR = _env("DATA_DIR", ROOT / "data")
OUTPUT_DIR = _env("OUTPUT_DIR", ROOT / "output")
LOCAL_VIDEO_DIR = _env("LOCAL_VIDEO_DIR", ROOT / "local_videos")
CREDENTIALS_DIR = _env("CREDENTIALS_DIR", ROOT / "credentials")
HISTORY_FILE = DATA_DIR / "history.json"
CACHE_DIR = DATA_DIR / "cache"

TITLE_FONT = ASSETS / "fonts" / "Anton-Regular.ttf"
INFO_FONT = ASSETS / "fonts" / "Anton-Regular.ttf"
FACE_CASCADE = ASSETS / "models" / "lbpcascade_animeface.xml"

# Canvas (3:4). Each screenshot fills exactly half.
CANVAS_W = 1080
CANVAS_H = 1440
HALF_H = CANVAS_H // 2

MIN_CANDIDATES = _env("MIN_CANDIDATES", 10)
# Episodes after this fraction of the series are never used (spoiler guard).
SPOILER_CUTOFF = _env("SPOILER_CUTOFF", 0.75)

DRIVE_ROOT_NAME = "Anime TikTok Content"
DRIVE_SUBFOLDERS = [
    "Finished Images",
    "Original Screenshots",
    "Reference Templates",
    "Anime Information",
    "Ready to Post",
    "Already Posted",
]

USER_AGENT = "anime-tiktok-recs/1.0 (personal content tool)"

for d in (DATA_DIR, OUTPUT_DIR, LOCAL_VIDEO_DIR, CACHE_DIR, CREDENTIALS_DIR):
    Path(d).mkdir(parents=True, exist_ok=True)
