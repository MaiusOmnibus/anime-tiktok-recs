"""Record of anime already recommended, so topics don't repeat titles."""
from __future__ import annotations

import json
from datetime import date

from . import config


def load() -> list[dict]:
    if config.HISTORY_FILE.exists():
        return json.loads(config.HISTORY_FILE.read_text())
    return []


def used_ids() -> set[int]:
    ids = set()
    for e in load():
        ids.add(e["anilist_id"])
        ids.update(e.get("franchise_ids", []))
    return ids


def add(entries: list[dict]) -> None:
    data = load()
    known = {(e["anilist_id"], e["project"]) for e in data}
    for e in entries:
        if (e["anilist_id"], e["project"]) not in known:
            data.append({**e, "date": e.get("date", date.today().isoformat())})
    config.HISTORY_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def mark_posted(project: str) -> int:
    data = load()
    n = 0
    for e in data:
        if e["project"] == project and not e.get("posted"):
            e["posted"] = date.today().isoformat()
            n += 1
    config.HISTORY_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return n
