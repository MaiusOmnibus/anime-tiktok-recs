"""Packs a finished post for the dashboard.

  bundle <project>             lists the files to upload (dashboard assets and Buffer)
  bundle <project> --ids FILE  writes the dashboard record, once the uploads have ids
      FILE: {"01.jpg": {"asset": "...", "buffer": "..."}, ...}
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import config, drive, history, priorities


def post_id(project: str) -> str:
    day, _, name = project.partition(" - ")
    return f"{day}-{hashlib.sha1(name.encode()).hexdigest()[:6]}"


def build(project: str, ids: dict | None = None) -> dict:
    root = drive.STAGING_ROOT
    ready, info = root / "Ready to Post" / project, root / "Anime Information" / project
    rec = json.loads((info / "project.json").read_text())
    out = config.OUTPUT_DIR / "bundle" / post_id(project)
    out.mkdir(parents=True, exist_ok=True)
    ids = ids or {}

    def put(src: Path, name: str) -> dict:
        if src.suffix == ".png":
            Image.open(src).convert("RGB").save(out / name, "JPEG", quality=95, subsampling=0)
        else:
            shutil.copy2(src, out / name)
        return {"file": name, **ids.get(name, {})}

    by_rank = {s["file"][:2]: s for s in rec["series"]}
    slides = []
    for p in sorted(ready.glob("[0-9][0-9]_*.jpg")):
        n = p.name[:2]
        role = {"00": "opening", "99": "closing"}.get(n, "series")
        slides.append({"role": role, **put(p, f"{n}.jpg"), **({k: v for k, v in by_rank[n].items() if k != "file"}
                                                               if role == "series" else {})})
    spares = [{"role": "series", **put(info / "spares" / s["file"], f"spare{i}.jpg"),
               **{k: v for k, v in s.items() if k != "file"}} for i, s in enumerate(rec["spares"], 1)]
    doc = {
        "title": rec["topic"], "media": rec["media"], "category": rec["category"], "question": rec["question"],
        "project": project, "status": "ready", "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "caption": (ready / "caption.txt").read_text(), "instagram": (ready / "instagram.txt").read_text(),
        "slides": slides, "spares": spares, "sent": {},
    }
    doc["look"] = {"headline": priorities.headline_style(rec["topic"]), **({"visual": rec["visual"]} if rec.get("visual") else {})}
    for kind in ("news", "feature"):
        if rec.get(kind):
            doc[kind] = rec[kind]
    if (info / "opening_base.jpg").exists():
        doc["openingBase"] = put(info / "opening_base.jpg", "opening_base.jpg")
    if (ready / "short.mp4").exists():
        doc["video"] = put(ready / "short.mp4", "short.mp4")
        doc["youtube"] = (ready / "youtube.txt").read_text()
    files = [{"name": p.name, "path": str(p), "size": p.stat().st_size,
              "buffer": bool(re.fullmatch(r"\d\d\.jpg|short\.mp4", p.name))}
             for p in sorted(out.iterdir()) if p.suffix in (".jpg", ".mp4")]
    result = {"id": post_id(project), "files": files}
    if ids:
        missing = [f["name"] for f in files if not ids.get(f["name"], {}).get("asset")]
        if missing:
            raise RuntimeError(f"No asset id for {', '.join(missing)}")
        (out / "post.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False))
        result["record"] = str(out / "post.json")
    return result


def history_docs() -> dict[str, dict]:
    """The past posts as dashboard records, one per post."""
    docs: dict[str, dict] = {}
    for e in history.load():
        if e.get("spare"):
            continue
        d = docs.setdefault(post_id(e["project"]), {
            "title": e["topic"], "date": e["date"], "media": e.get("post_media", "anime"),
            "category": e.get("category") or ("isekai" if "isekai" in e["topic"].lower() else "underrated"), "series": []})
        d["series"].append(e["title"])
    return docs


def write_history() -> list[dict]:
    """One JSON file per past post, ready to save to the dashboard's history collection."""
    out = config.OUTPUT_DIR / "bundle" / "history"
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for key, doc in history_docs().items():
        (out / f"{key}.json").write_text(json.dumps(doc, ensure_ascii=False))
        files.append({"path": f"history/{key}", "file_path": str(out / f"{key}.json")})
    return files
