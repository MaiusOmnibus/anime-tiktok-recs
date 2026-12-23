"""Keeps the live database on a fast local disk and a safe copy on slower shared storage.

SQLite must not run directly on a network volume. With CLIPPER_DB set to a local folder, the copy in
CLIPPER_HOME is refreshed within seconds of every change, and always before a post is sent.
Without CLIPPER_DB (your own computer, a normal server) nothing here is needed and nothing happens.
"""
from __future__ import annotations
import shutil, sqlite3, threading, time
from . import config, db

commit = lambda: None          # the host's own "make it durable" call
allowed = lambda: True         # False once another container has taken over: this one must not write any more
_seen, _lock = None, threading.Lock()


def active() -> bool:
    return config.db_dir() != config.HOME


def restore():
    if active() and (config.HOME / "clipper.db").exists():
        config.db_dir().mkdir(parents=True, exist_ok=True)
        for f in config.db_dir().glob("clipper.db*"):
            f.unlink()
        shutil.copy2(config.HOME / "clipper.db", config.db_dir() / "clipper.db")


def _stamp():
    return [(p.stat().st_mtime_ns, p.stat().st_size) for p in (config.db_dir() / "clipper.db", config.db_dir() / "clipper.db-wal") if p.exists()]


def save(force=False) -> bool:
    global _seen
    if not active():
        return False
    with _lock:
        now = _stamp()
        if now == _seen and not force:
            return False
        if not allowed():
            raise RuntimeError("another server has taken over")
        tmp, dst = config.db_dir() / "copy.tmp", config.HOME / "clipper.db"
        tmp.unlink(missing_ok=True)
        a, b = sqlite3.connect(config.db_dir() / "clipper.db", timeout=30), sqlite3.connect(tmp)
        try:
            a.backup(b)
            b.execute("PRAGMA journal_mode=DELETE")
        finally:
            a.close(); b.close()
        part = dst.with_suffix(".new")
        shutil.copyfile(tmp, part)
        part.replace(dst)
        day = config.HOME / "backups" / time.strftime("clipper-%Y%m%d.db")
        if not day.exists():
            day.parent.mkdir(exist_ok=True)
            shutil.copyfile(tmp, day)
            for old in sorted(day.parent.glob("clipper-*.db"))[:-7]:
                old.unlink()
        commit()
        _seen = now
        return True


db.durable = lambda: save(True)
