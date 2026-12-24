"""SQLite storage. One short-lived connection per operation, so threads never share one."""
from __future__ import annotations
import json, sqlite3, time
from contextlib import contextmanager
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS creators(
  id INTEGER PRIMARY KEY, platform TEXT NOT NULL, handle TEXT NOT NULL, external_id TEXT, name TEXT,
  rights TEXT NOT NULL DEFAULT 'unverified', rights_note TEXT DEFAULT '', active INTEGER DEFAULT 1,
  last_checked REAL, created REAL, UNIQUE(platform, handle));
CREATE TABLE IF NOT EXISTS videos(
  id INTEGER PRIMARY KEY, platform TEXT NOT NULL, external_id TEXT NOT NULL, creator_id INTEGER,
  title TEXT, url TEXT, published TEXT, duration REAL, views INTEGER, trending REAL DEFAULT 0,
  file TEXT, sha256 TEXT, fingerprint TEXT, rights TEXT NOT NULL DEFAULT 'unverified', rights_note TEXT DEFAULT '',
  credit TEXT DEFAULT '', engagement TEXT DEFAULT '[]', status TEXT DEFAULT 'discovered', error TEXT, created REAL,
  UNIQUE(platform, external_id));
CREATE TABLE IF NOT EXISTS clips(
  id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL, start REAL, end REAL, score REAL, features TEXT,
  transcript TEXT, title TEXT, description TEXT, hashtags TEXT, plan TEXT, file TEXT, thumb TEXT, duration REAL,
  qc TEXT, status TEXT DEFAULT 'draft', error TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, clip_id INTEGER NOT NULL, platform TEXT NOT NULL, due REAL NOT NULL,
  status TEXT DEFAULT 'scheduled', attempts INTEGER DEFAULT 0, external_id TEXT, url TEXT, error TEXT,
  published REAL, created REAL, UNIQUE(clip_id, platform));
CREATE TABLE IF NOT EXISTS metrics(
  id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL, at REAL, views INTEGER, likes INTEGER, comments INTEGER,
  shares INTEGER, watch_s REAL, retention REAL, followers INTEGER);
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, at REAL, level TEXT, area TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS costs(id INTEGER PRIMARY KEY, at REAL, kind TEXT, seconds REAL, amount REAL, ref TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, kind TEXT, ref INTEGER, args TEXT DEFAULT '{}', status TEXT DEFAULT 'queued',
  error TEXT, created REAL, started REAL, finished REAL);
CREATE TABLE IF NOT EXISTS imports(
  id INTEGER PRIMARY KEY, service TEXT NOT NULL, kind TEXT, url TEXT, title TEXT, video_id INTEGER, external_id TEXT,
  opt TEXT DEFAULT '{}', memo TEXT DEFAULT '{}', found TEXT, status TEXT DEFAULT 'queued', note TEXT, error TEXT,
  next REAL DEFAULT 0, created REAL, sent REAL, finished REAL);
CREATE TABLE IF NOT EXISTS sessions(key TEXT PRIMARY KEY, created REAL, seen REAL, agent TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""
ADDED = {"jobs": {"auto": "INTEGER DEFAULT 0", "attempts": "INTEGER DEFAULT 0", "progress": "REAL DEFAULT 0", "stage": "TEXT"}, "posts": {"now": "INTEGER DEFAULT 0"},
         "clips": {"source": "TEXT", "origin": "TEXT"},         # source: the clip has its own footage file; origin: a service chose it
         "videos": {"temp": "INTEGER DEFAULT 0", "asked": "REAL"},       # temp: footage is deleted after clipping and can be fetched again; asked: last download
         "creators": {"download": "INTEGER DEFAULT 0"}, "imports": {"channel": "TEXT", "duration": "REAL"}}
JSON_COLS = {"features", "plan", "qc", "engagement", "args", "hashtags", "opt", "memo", "found", "origin"}


@contextmanager
def connect():
    config.db_dir().mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.db_dir() / "clipper.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init():
    with connect() as c:
        c.executescript(SCHEMA)
        for t, cols in ADDED.items():                  # databases made before these columns existed
            have = {r["name"] for r in c.execute(f"PRAGMA table_info({t})")}
            for k, kind in cols.items():
                if k not in have:
                    c.execute(f"ALTER TABLE {t} ADD COLUMN {k} {kind}")


def _row(r):
    d = dict(r)
    for k in JSON_COLS & d.keys():
        if isinstance(d[k], str) and d[k]:
            d[k] = json.loads(d[k])
    return d


def _enc(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def query(sql, *args):
    with connect() as c:
        return [_row(r) for r in c.execute(sql, args)]


def one(sql, *args):
    r = query(sql, *args)
    return r[0] if r else None


def get(table, id_):
    return one(f"SELECT * FROM {table} WHERE id=?", id_)


def insert(table, ignore=False, **v):
    """Returns the new row id, or None when `ignore` is set and the row already exists."""
    v.setdefault("created", time.time()) if table not in ("metrics", "logs", "costs", "settings") else None
    with connect() as c:
        cur = c.execute(f"INSERT {'OR IGNORE ' if ignore else ''}INTO {table}({','.join(v)}) "
                        f"VALUES({','.join('?' * len(v))})", [_enc(x) for x in v.values()])
        return cur.lastrowid if cur.rowcount else None


def update(table, id_, **v):
    if table == "clips":
        v["updated"] = time.time()
    with connect() as c:
        c.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in v)} WHERE id=?", [*[_enc(x) for x in v.values()], id_])


def execute(sql, *args):
    with connect() as c:
        return c.execute(sql, args).rowcount


def settings() -> dict:
    return config.merged({r["key"]: json.loads(r["value"]) for r in query("SELECT * FROM settings")})


def save_settings(values: dict):
    for k, v in values.items():
        if k in config.DEFAULTS:
            execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", k, json.dumps(v))


def log(area, message, level="info"):
    print(f"[{area}] {message}", flush=True)
    insert("logs", at=time.time(), level=level, area=area, message=str(message)[:2000])


durable = lambda: None            # persist.py replaces this where the database is a working copy
JOB, SPAN, _last = None, (0.0, 1.0), [0.0, ""]


def progress(stage, part=0.0):
    """Tells the dashboard how far the current job is. `part` is 0..1 within the current span."""
    if JOB is None or (stage == _last[1] and time.time() - _last[0] < 1):
        return
    _last[:] = time.time(), stage
    a, b = SPAN
    update("jobs", JOB, stage=stage, progress=round(a + (b - a) * min(1.0, max(0.0, part)), 3))


def span(a, b):
    global SPAN
    SPAN = (a, b)


def cost(kind, seconds, ref=""):
    insert("costs", at=time.time(), kind=kind, seconds=seconds, amount=seconds / 3600 * settings()["hourly_compute_cost"], ref=ref)
