"""Paths, defaults and user settings (settings live in the database, defaults here)."""
from __future__ import annotations
import copy, os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("CLIPPER_HOME", ROOT / "clipper_data"))
MODELS = Path(os.environ.get("CLIPPER_MODELS", Path.home() / ".cache" / "clipper" / "models"))
FONTS = ROOT / "assets" / "fonts"

W, H, FPS = 1080, 1920, 30

DEFAULTS = {
    "language": "en",
    "transcriber": "auto",            # auto | parakeet | faster-whisper
    "whisper_model": "small",
    "clip_min_s": 30, "clip_max_s": 60,
    "clips_per_video": 3,
    "min_score": 55,
    "style": "auto",                  # auto | bold | clean | hype
    "silence_max_gap_s": 0.45, "silence_keep_s": 0.18,
    "remove_fillers": True,
    "dynamic_zoom": True,
    "hook_text": True, "hook_seconds": 3.5,
    "watermark_text": "",
    "loudness_lufs": -14.0,
    "replacements": {},               # transcript corrections, e.g. {"coin tv": "KOIN TV"}
    "ollama_url": "http://127.0.0.1:11434", "ollama_model": "llama3.2:3b", "use_ollama": True,
    "approval_mode": True,            # nothing is published without a human approval
    "auto_publish_min_score": 75,
    "daily_post_limit": 3,
    "post_hours": [12, 17, 20],       # local hours used until analytics suggest better ones
    "timezone": "UTC",
    "privacy": "private",             # first uploads stay private until changed
    "tiktok_mode": "inbox",           # inbox: you finish in the app | direct: needs TikTok's audit to be public
    "auto_platforms": ["youtube", "tiktok"],
    "auto_process": True,             # cut authorized footage as soon as it arrives
    "export_dir": "",                 # e.g. a folder synced by Google Drive
    "learned": {}, "use_learning": True,
    "monitor_interval_min": 30,
    "hourly_compute_cost": 0.0,
    "weights": {"hook": 0.22, "standalone": 0.22, "emotion": 0.16, "payoff": 0.14,
                "interest": 0.12, "pacing": 0.07, "visual": 0.07},
}


def merged(user: dict) -> dict:
    out = copy.deepcopy(DEFAULTS)
    out.update({k: v for k, v in user.items() if k in DEFAULTS})
    return out


def dirs() -> dict[str, Path]:
    d = {n: HOME / n for n in ("inbox", "sources", "work", "clips", "credentials")}
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    return d
