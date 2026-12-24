"""Deletes files that are no longer needed. Finished clips, footage and the analysis (small text files) stay."""
from __future__ import annotations
import shutil, time
from pathlib import Path
from . import config, db


def _drop(p: Path) -> int:
    try:
        n = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        return n
    except OSError:
        return 0


def run(now=None) -> int:
    """Returns the bytes freed. Does nothing while a job is working with these files."""
    if db.one("SELECT id FROM jobs WHERE status='running'"):
        return 0
    now, st, d, freed = now or time.time(), db.settings(), config.dirs(), 0
    for v in d["work"].iterdir():
        for f in v.iterdir() if v.is_dir() else ():
            if f.is_dir() or f.suffix != ".json":                  # audio copies, passages, subtitle and sound files of a render
                freed += _drop(f)
    for f in d["clips"].glob("*.part.mp4"):
        freed += _drop(f)
    for pattern in ("upload-*", "download-*"):
        for f in d["sources"].glob(pattern):
            freed += _drop(f) if now - f.stat().st_mtime > 3600 else 0
    for f in d["uploads"].iterdir():
        freed += _drop(f) if now - f.stat().st_mtime > 2 * 86400 else 0      # an upload can be continued for two days
    if st["rejected_keep_days"]:
        for c in db.query("SELECT id,file,thumb FROM clips WHERE status='rejected' AND file IS NOT NULL AND updated<?", now - st["rejected_keep_days"] * 86400):
            freed += _drop(Path(c["file"])) + _drop(Path(c["thumb"] or c["file"]))
            db.update("clips", c["id"], file=None, thumb=None)
    if st["source_keep_days"]:
        for v in db.query("""SELECT id FROM videos v WHERE (file IS NOT NULL OR EXISTS(SELECT 1 FROM clips k WHERE k.video_id=v.id AND k.source!='')) AND status='processed' AND created<?
                             AND NOT EXISTS(SELECT 1 FROM clips k WHERE k.video_id=v.id AND k.status IN('review','rendering','failed_qc','error'))""", now - st["source_keep_days"] * 86400):
            freed += drop_footage(v["id"])
    for v in db.query("SELECT id FROM videos WHERE temp=1 AND file IS NOT NULL AND status='error' AND asked<?", now - 3 * 86400):
        freed += drop_footage(v["id"])                # clipping failed and nobody tried again
    for t, col in (("jobs", "created"), ("logs", "at")):
        db.execute(f"DELETE FROM {t} WHERE {col}<?" + (" AND status NOT IN('queued','running')" if t == "jobs" else " AND message NOT LIKE '%approved by you'"), now - 90 * 86400)
    if freed > 1e6:
        db.log("storage", f"{freed / 1e6:.0f} MB of temporary files deleted")
    return freed


def drop_footage(vid) -> int:
    """Removes the original footage of a video. The record stays, so the same video is still recognised."""
    v = db.get("videos", vid)
    own = db.query("SELECT id,source FROM clips WHERE video_id=? AND source!=''", vid)
    if not v["file"] and not own:
        return 0
    if db.one("SELECT id FROM jobs WHERE status IN('queued','running') AND (kind='clip' AND ref=? OR kind='deliver' AND ref IN(SELECT id FROM imports WHERE video_id=?) OR kind='render' AND ref IN(SELECT id FROM clips WHERE video_id=?))", vid, vid, vid):
        raise ValueError("this video is being worked on")
    n = 0
    for c in own:
        n += _drop(Path(c["source"]))
        db.update("clips", c["id"], source="")
    if v["file"]:
        n += _drop(Path(v["file"]))
        db.update("videos", vid, file=None, status="needs_footage")
    db.log("storage", f"footage of video {vid} deleted ({n / 1e6:.0f} MB)")
    return n


def usage() -> dict:
    d = config.dirs()
    size = lambda p: sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    return {"footage": size(d["sources"]), "clips": size(d["clips"]), "temporary": size(d["work"]) + size(d["uploads"])}
