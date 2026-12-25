"""How posts are shared out between the content categories.

  priorities today  --posts FILE                  how many posts the daily run should make, and whether a review is due
  priorities review --posts FILE --metrics FILE   the weekly review: measures each category and adjusts the targets

The targets (settings.py, the dashboard) are aims over a rolling seven days, never daily quotas: whatever is furthest behind
comes next. News takes its place in the daily total, so a week without news simply leaves more room for the rest. `priorities/main`
on the dashboard holds what the reviews learned; save it as priorities.json beside the settings file."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, formats, news, settings

NAMES = {"recommend": "Recommendations", "news": "News and updates", "character": "Character spotlights", "explained": "Explained",
         "details": "Hidden details", "adaptation": "Manga vs anime"}
SIMILAR = 1 / 3                       # of the recommendations, how many are similar-series posts
WEEK = 7
# what a review needs before it changes anything, and how far it may go
SETTLED, WINDOW = 48, 42              # hours a post needs before its numbers count; days looked back
MIN_POSTS, MIN_DAYS, MIN_EACH, MIN_KINDS = 20, 14, 3, 3
STEP, PRIOR = (0.8, 1.25), 4          # change per week; how many average posts each category is assumed to have had
WEIGHTS = {"views": 30, "likes": 15, "comments": 15, "shares": 15, "saves": 15, "follows": 10}
METRICS = {"views": "views", "reactions": "likes", "likes": "likes", "comments": "comments", "shares": "shares", "saves": "saves",
           "bookmarks": "saves", "follows": "follows", "newFollowers": "follows", "followersGained": "follows"}
HEADLINES = {"number": "with a count or number in it", "question": "as a question", "callout": "speaking to the viewer (you, your, if you)",
             "statement": "as a plain, confident statement"}
VISUALS = {"list": ("strips", "duo", "mosaic"), "feature": ("grid", "card", "slant")}     # opening slides


# --------------------------------------------------------------------------- targets

def share_out(d: dict[str, float]) -> dict[str, float]:
    total = sum(d.values())
    return {k: 100 * v / total for k, v in d.items()} if total else dict(d)


def targets() -> dict[str, float]:
    """The learned targets while they still belong to the owner's own; changing those starts over from them."""
    own, doc = settings.current["targets"], settings.learned
    got = doc.get("targets")
    if settings.current["adjustWeekly"] and doc.get("base") == own and isinstance(got, dict) and set(got) == set(own) \
            and all(type(v) in (int, float) and v >= 0 for v in got.values()) and sum(got.values()):
        return share_out(got)
    return share_out(own)


# --------------------------------------------------------------------------- what was posted

def bucket(category: str) -> str:
    if category.startswith("news-"):
        return "news"
    f = formats.FORMATS.get(category.removeprefix("feature:")) if category.startswith("feature:") else None
    return f.group if f and f.group != "similar" else "recommend"


def load_posts(path: str | None) -> list[dict]:
    """The dashboard's `posts`, oldest first. Samples and requests count once they were queued."""
    out = []
    for key, p in news.load_db(path).items():
        kind = bucket(p.get("category") or "")
        mine = p.get("auto") or (kind == "news" and not settings.current["newsAutoPost"])
        if p.get("createdAt") and (p.get("sent") or (mine and p.get("status") != "removed")):
            out.append({**p, "id": key, "bucket": kind, "at": datetime.fromisoformat(p["createdAt"])})
    return sorted(out, key=lambda p: p["at"])


def since(posts: list[dict], now: datetime, days: float) -> list[dict]:
    return [p for p in posts if now - timedelta(days=days) < p["at"] <= now]


def week(posts: list[dict], now: datetime) -> dict[str, int]:
    n = Counter(p["bucket"] for p in since(posts, now, WEEK))
    return {k: n[k] for k in NAMES}


# --------------------------------------------------------------------------- choosing

def news_room(posts: list[dict], now: datetime) -> bool:
    """Whether news is still under its share of the week. Major breaking news doesn't ask."""
    return week(posts, now)["news"] < targets()["news"] / 100 * WEEK * max(1, settings.current["postsPerDay"])


def today(posts: list[dict], now: datetime | None = None) -> dict:
    """News from the last day takes the place of that many daily posts; without news, all of them are made."""
    now = now or datetime.now(timezone.utc)
    done = [p for p in posts if p.get("auto") and p["bucket"] != "news" and p["at"].date() == now.date()]
    ref = done[0]["at"] if done else now
    took = sum(p["bucket"] == "news" for p in since(posts, ref, 1))
    c = settings.current
    make = max(0, c["postsPerDay"] - len(done) - took) if c["autoGenerate"] else 0
    last = settings.learned.get("reviewedAt")
    return {"make": make, "made_today": len(done), "taken_by_news": took, "last_7_days": week(posts, now),
            "targets": {k: round(v, 1) for k, v in targets().items()},
            "review_due": bool(c["adjustWeekly"] and (not last or now - datetime.fromisoformat(last) >= timedelta(days=6, hours=12)))}


def open_groups() -> set[str]:
    off = settings.current["disabledCategories"]
    return {f.group for f in formats.FORMATS.values() if f.category not in off} if settings.current["featuresOn"] else set()


def choose(posts: list[dict], now: datetime, skip: set[str] = frozenset()) -> dict:
    """The category furthest behind its target. News is left out here, so its unused share goes to the others."""
    open_ = open_groups() - set(skip)
    want = {k: v for k, v in targets().items() if k != "news" and v and (k == "recommend" or k in open_)}
    want = share_out(want) if sum(want.values()) else {"recommend": 100.0}
    recent, older = ([p for p in since(posts, now, d) if p["bucket"] != "news"] for d in (WEEK, 4 * WEEK))

    def behind(k: str) -> float:      # the week decides; the month makes sure small shares get their turn
        score = lambda ps: want[k] / 100 * (len(ps) + 1) - sum(p["bucket"] == k for p in ps)
        return score(recent) + score(older) / 2
    kind = max(want, key=lambda k: (round(behind(k), 6), want[k]))
    group = kind
    if kind == "recommend":
        recs = [p for p in older if p["bucket"] == "recommend"]
        similar = sum(p["category"].startswith("feature:") for p in recs)
        group = "similar" if "similar" in open_ and similar < SIMILAR * (len(recs) + 1) - 0.5 else None
    return {"priority": kind, "group": group, "last_7_days": week(posts, now), "targets": {k: round(v, 1) for k, v in targets().items()},
            "look": look(posts, "feature" if group else "list")}


# --------------------------------------------------------------------------- experiments

def headline_style(title: str) -> str:
    return "question" if "?" in title else "callout" if re.search(r"\b(you|your|you're)\b", title, re.I) else \
        "number" if re.search(r"\d", title) else "statement"


def _try(options, used: list[str], learned: dict, turn: int) -> str:
    """Mostly what works, once enough is known; about every third post tries the one used least."""
    known = {k: v["score"] for k, v in learned.items() if k in options and v["posts"] >= MIN_EACH}
    if len(known) > 1 and turn % 3:
        return max(known, key=known.get)
    count = Counter(used)
    return min(options, key=lambda o: (count[o], max((i for i, u in enumerate(used) if u == o), default=-1)))


def look(posts: list[dict], kind: str) -> dict:
    """The headline and opening slide to try on the next post. The builder reads it back from output/priority.json."""
    past = [p["look"] for p in posts if p.get("look") and p["bucket"] != "news"][-24:]
    turn = int(hashlib.sha1((f"{posts[-1]['id']} {posts[-1]['at']}" if posts else "").encode()).hexdigest(), 16)    # old posts get deleted, so counting them doesn't work
    learned = settings.learned.get("looks") or {}
    head = _try(tuple(HEADLINES), [p.get("headline") for p in past], learned.get("headline") or {}, turn)
    visual = _try(VISUALS[kind], [p.get("visual") for p in past], learned.get("visual") or {}, turn)
    out = {"headline": head, "headline_means": HEADLINES[head], "visual": visual}
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (config.OUTPUT_DIR / "priority.json").write_text(json.dumps(out))
    return out


def visual(kind: str, default: str) -> str:
    try:
        got = json.loads((config.OUTPUT_DIR / "priority.json").read_text())["visual"]
    except (OSError, ValueError, KeyError):
        return default
    return got if got in VISUALS[kind] else default


# --------------------------------------------------------------------------- the weekly review

def _buffer_posts(x) -> list[dict]:
    """Every post with metrics in a saved Buffer answer, however it is wrapped."""
    if isinstance(x, str):
        try:
            return _buffer_posts(json.loads(x)) if x.lstrip()[:1] in ("{", "[") else []
        except ValueError:
            return []
    if isinstance(x, list):
        return [p for y in x for p in _buffer_posts(y)]
    if isinstance(x, dict):
        return [x] if isinstance(x.get("metrics"), list) and x.get("id") else [p for y in x.values() for p in _buffer_posts(y)]
    return []


def measure(posts: list[dict], answers: list, now: datetime) -> dict[str, dict]:
    """One row per published post and platform. A number nobody has fetched yet is left out, never read as zero."""
    ours = {v["id"]: p for p in posts for v in (p.get("sent") or {}).values() if isinstance(v, dict) and v.get("id")}
    keep = {k: r for k, r in (settings.learned.get("measured") or {}).items()}
    for b in _buffer_posts(answers):
        p = ours.get(b["id"])
        if not (p and b.get("status") == "sent" and b.get("sentAt") and b.get("metricsUpdatedAt")):
            continue
        sent, read = (datetime.fromisoformat(b[k].replace("Z", "+00:00")) for k in ("sentAt", "metricsUpdatedAt"))
        if read - sent < timedelta(hours=SETTLED):
            continue
        m = {METRICS[x["type"]]: x["value"] for x in b["metrics"] if x.get("type") in METRICS and type(x.get("value")) in (int, float)}
        if m.get("views"):
            keep[b["id"]] = {"post": p["id"], "bucket": p["bucket"], "service": b.get("channelService"), "sent": sent.isoformat(timespec="seconds"),
                             **{k: v for k, v in (p.get("look") or {}).items() if k in ("headline", "visual")}, "m": m}
    return {k: r for k, r in keep.items() if now - datetime.fromisoformat(r["sent"]) <= timedelta(days=WINDOW)}


def scores(rows: dict[str, dict]) -> dict[str, float]:
    """Each post against the average of its own platform: 1 is average. Metrics a platform doesn't report are skipped."""
    by = defaultdict(list)
    for r in rows.values():
        by[r["service"]].append(r)
    got = defaultdict(list)
    for rs in by.values():
        if len(rs) < MIN_EACH:
            continue
        mean = {}
        for k in WEIGHTS:
            values = [r["m"][k] for r in rs if k in r["m"]]
            if len(values) == len(rs) and sum(values):
                mean[k] = sum(values) / len(values)
        total = sum(WEIGHTS[k] for k in mean)
        for r in rs if mean else ():
            got[r["post"]].append(sum(WEIGHTS[k] * min(3.0, r["m"][k] / mean[k]) for k in mean) / total)     # one viral hit isn't a trend
    flat = {p: sum(v) / len(v) for p, v in got.items()}
    average = sum(flat.values()) / len(flat) if flat else 1
    return {p: v / average for p, v in flat.items()}


def _groups(rows: dict[str, dict], score: dict[str, float], field: str) -> dict[str, dict]:
    seen = {r["post"]: r.get(field) for r in rows.values() if r["post"] in score}
    out = {}
    for name in sorted({v for v in seen.values() if v}):
        mine = [score[p] for p, v in seen.items() if v == name]
        out[name] = {"posts": len(mine), "score": round((sum(mine) + PRIOR) / (len(mine) + PRIOR), 3)}
    return out


def adjust(now_at: dict[str, float], base: dict[str, float], found: dict[str, dict]) -> dict[str, float]:
    """Moves each target by what its posts earned, within limits, so that everything stays in the mix."""
    base = share_out(base)
    low = {k: min(v, max(3.0, v / 2)) for k, v in base.items()}
    high = {k: v + 15 if v else 0.0 for k, v in base.items()}
    want = {}
    for k, v in now_at.items():
        f = found.get(k)
        want[k] = v * (min(STEP[1], max(STEP[0], f["score"])) if f and f["posts"] >= MIN_EACH else 1)
    lo, hi = 0.0, 100.0               # one scale for all, found by halving, that makes the limited targets add up to 100
    clip = lambda s: {k: min(high[k], max(low[k], v * s)) for k, v in want.items()}
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if sum(clip(mid).values()) < 100 else (lo, mid)
    out = {k: round(v, 1) for k, v in clip(hi).items()}
    top = max(out, key=out.get)
    out[top] = round(out[top] + 100 - sum(out.values()), 1)
    return out


def review(posts: list[dict], answers: list, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    rows = measure(posts, answers, now)
    score, old, own = scores(rows), targets(), settings.current["targets"]
    found = _groups(rows, score, "bucket")
    dates = [datetime.fromisoformat(r["sent"]) for r in rows.values() if r["post"] in score]
    span = (max(dates) - min(dates)).days if dates else 0
    ready = len(score) >= MIN_POSTS and span >= MIN_DAYS and sum(f["posts"] >= MIN_EACH for f in found.values()) >= MIN_KINDS
    new = adjust(old, own, found) if ready else {k: round(v, 1) for k, v in old.items()}
    note = "Adjusted from results." if ready else \
        f"Not enough results yet ({len(score)} of {MIN_POSTS} posts over {span} of {MIN_DAYS} days, or too few categories). Targets unchanged."
    log = [{"at": now.isoformat(timespec="seconds"), "targets": new, "changed": ready, "posts": len(score)}, *(settings.learned.get("log") or [])][:12]
    seen = {k for r in rows.values() for k in r["m"]}
    return {"base": own, "targets": new, "reviewedAt": now.isoformat(timespec="seconds"), "note": note, "results": found,
            "missing": [k for k in WEIGHTS if k not in seen], "looks": {f: _groups(rows, score, f) for f in ("headline", "visual")},
            "measured": rows, "log": log}


def run_review(posts_path: str, metric_paths: list[str]) -> dict:
    doc = review(load_posts(posts_path), [Path(p).read_text() for p in metric_paths])
    out = config.OUTPUT_DIR / "priorities_new.json"
    out.write_text(json.dumps(doc, ensure_ascii=False))
    version = settings.learned_version
    return {**{k: doc[k] for k in ("note", "targets", "results", "looks", "missing")},
            "save": [{"op": "set", "path": "priorities/main", "file_path": str(out), **({"ifVersion": version} if version else {})}]}
