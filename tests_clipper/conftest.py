import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
from clipper import config, db, importers


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(importers.ytdlp, "update", lambda: None)      # tests never look for new releases
    db.init()
    return tmp_path / "home"


@pytest.fixture
def clip(home):
    """An authorized video with one approved clip."""
    f = home / "c.mp4"
    f.write_bytes(b"video")
    vid = db.insert("videos", platform="file", external_id="a", title="T", rights="owned", status="processed", file=str(f))
    words = [{"w": w, "s": i * .5, "e": i * .5 + .4, "p": 1.0} for i, w in enumerate("the thing I miss most from Earth is a hot shower and a sink with running water you know.".split())]
    plan = {"start": 0, "end": 10, "segments": [[0, 4], [5, 10]], "words": words, "style": "bold", "hook": "Hi", "hook_seconds": 3, "watermark": "", "caption_shift": 0.0, "zoom_scale": 1.0,
            "shots": [{"s": 0, "e": 10, "mode": "track", "path": [[0, .5, .5, 1.0]]}], "zooms": [[0, 1, 0]], "lufs": -14.0}
    return db.insert("clips", video_id=vid, start=0, end=10, score=80, features={"hook": .5}, transcript="x", title="A title", description="Text", hashtags=["space", "nasa"], plan=plan,
                     file=str(f), duration=9, qc={"status": "pass", "checks": []}, status="approved")
