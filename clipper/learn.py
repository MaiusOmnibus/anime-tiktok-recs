"""Learns from results. Changes stay small until there is real evidence, and everything can be undone."""
from __future__ import annotations
import math, time
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo
import numpy as np
from . import config, db

MIN_POSTS, MIN_AGE_H = 8, 48


def rows():
    """The newest numbers for each post that has been online long enough to judge."""
    out = []
    for r in db.query("""SELECT p.id, p.platform, p.published, c.features, c.plan, c.duration, m.* FROM posts p JOIN clips c ON c.id=p.clip_id
                         JOIN metrics m ON m.id=(SELECT id FROM metrics WHERE post_id=p.id ORDER BY at DESC LIMIT 1) WHERE p.status='published'"""):
        if r["at"] - r["published"] >= MIN_AGE_H * 3600 and r["views"]:
            out.append(r)
    return out


def rewards(rs):
    """One result per post, compared only with other posts on the same platform."""
    raw = []
    for r in rs:
        v = max(1, r["views"])
        eng = ((r["likes"] or 0) + 2 * (r["comments"] or 0) + 3 * (r["shares"] or 0) + 5 * (r["followers"] or 0)) / v
        ret = r["retention"] if r["retention"] is not None else r["watch_s"] / r["duration"] if r["watch_s"] and r["duration"] else None
        raw.append([math.log10(v), math.log10(eng + 0.005), min(1.5, ret) if ret is not None else np.nan])
    raw, out = np.array(raw, float), np.zeros(len(rs))
    for p in {r["platform"] for r in rs}:
        i = np.array([r["platform"] == p for r in rs])
        z = np.zeros((i.sum(), 3))
        for c in range(3):
            col = raw[i, c]
            ok = ~np.isnan(col)
            if ok.sum() > 2 and col[ok].std() > 1e-9:
                z[ok, c] = (col[ok] - col[ok].mean()) / col[ok].std()
        out[i] = z @ [0.45, 0.25, 0.30]
    return out


def _best(groups, need=3, margin=0.25):
    """The group with the best average, pulled towards zero when it has few posts."""
    s = {k: sum(v) / (len(v) + 3) for k, v in groups.items() if len(v) >= need}
    if len(s) < 2:
        return None
    top = sorted(s, key=s.get, reverse=True)
    return top[0] if s[top[0]] - s[top[1]] >= margin * 0.5 else None


def update():
    rs = rows()
    if len(rs) < MIN_POSTS:
        return {"ready": False, "posts": len(rs), "needed": MIN_POSTS}
    y, st = rewards(rs), db.settings()
    trust = len(rs) / (len(rs) + 30)                  # 8 posts: about 20 percent; 30 posts: half
    w = {}
    for k, base in config.DEFAULTS["weights"].items():
        x = np.array([r["features"].get(k, np.nan) for r in rs], float)
        ok = ~np.isnan(x)
        c = float(np.corrcoef(x[ok], y[ok])[0, 1]) if ok.sum() >= MIN_POSTS and x[ok].std() > 1e-6 and y[ok].std() > 1e-6 else 0.0
        w[k] = base * float(np.clip(1 + 1.5 * trust * c, 0.4, 2.0))
    total = sum(w.values())
    out = {"ready": True, "posts": len(rs), "at": time.time(), "weights": {k: round(v / total, 4) for k, v in w.items()}}
    styles, lengths, hours = defaultdict(list), defaultdict(list), defaultdict(list)
    for r, v in zip(rs, y):
        styles[r["plan"]["style"]].append(v)
        lengths["30-40" if r["duration"] < 40 else "40-50" if r["duration"] < 50 else "50-60"].append(v)
        hours[datetime.fromtimestamp(r["published"], ZoneInfo(st["timezone"])).hour].append(v)
    out["style"], out["length"] = _best(styles), _best(lengths)
    rated = sorted((h for h, v in hours.items() if len(v) >= 2), key=lambda h: -sum(hours[h]) / (len(hours[h]) + 3))
    if len(rated) >= 3:
        good = [h for h in rated if sum(hours[h]) > 0][:2]
        out["hours"] = sorted(set(good + [h for h in st["post_hours"] if h not in rated[-1:]]))[:4]   # keep trying other times
    db.save_settings({"learned": out})
    db.log("learning", f"updated from {len(rs)} posts: style {out['style'] or 'no clear winner'}, length {out['length'] or 'no clear winner'}")
    return out


def apply(st):
    """Settings with the learned preferences on top. A choice the user made by hand always wins."""
    l = st["learned"] if st["use_learning"] else {}
    if not l.get("ready"):
        return st
    st = {**st, "style_hint": l.get("style"), "length_hint": l.get("length")}
    if st["weights"] == config.DEFAULTS["weights"]:
        st["weights"] = l["weights"]
    if l.get("hours") and st["post_hours"] == config.DEFAULTS["post_hours"]:
        st["post_hours"] = l["hours"]
    return st
