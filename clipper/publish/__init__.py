"""Approval, scheduling and the posting queue."""
from __future__ import annotations
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from .. import db, http, learn, rights
from . import oauth
from .platforms import METRICS, PUBLISH, Rejected


def approve(clip_id, by="you"):
    c = db.get("clips", clip_id)
    if c["status"] not in ("review", "approved"):
        raise ValueError(f"a clip that is '{c['status']}' cannot be approved")
    rights.require(db.get("videos", c["video_id"]))
    db.update("clips", clip_id, status="approved")
    db.log("review", f"clip {clip_id} approved by {by}")


def next_slot(st, platform, now=None):
    """The next free posting time for a platform, within the daily limit."""
    tz = ZoneInfo(st["timezone"])
    t = datetime.fromtimestamp(now or time.time(), tz)
    taken = [datetime.fromtimestamp(p["due"], tz) for p in db.query("SELECT due FROM posts WHERE platform=? AND status IN('scheduled','publishing','published')", platform)]
    hours = sorted(st["post_hours"]) or [17]
    for day in range(366):
        d = (t + timedelta(days=day)).date()
        if sum(x.date() == d for x in taken) >= st["daily_post_limit"]:
            continue
        for h in hours:
            s = datetime(d.year, d.month, d.day, h, tzinfo=tz)
            if s > t + timedelta(minutes=5) and all(abs(s - x) > timedelta(minutes=30) for x in taken):
                return s.timestamp()
    raise ValueError("no free posting time in the next year")


def schedule(clip_id, platform, due=None):
    if platform not in PUBLISH:
        raise ValueError(f"unknown platform {platform}")
    if db.get("clips", clip_id)["status"] not in ("approved", "published"):
        raise ValueError("approve the clip before scheduling it")
    old = db.one("SELECT * FROM posts WHERE clip_id=? AND platform=?", clip_id, platform)
    if old and old["status"] in ("scheduled", "publishing", "published", "unknown"):
        raise ValueError(f"this clip is already {old['status']} on {platform}")
    now = int(bool(due) and due <= time.time() + 60)      # "post now" also works while automation is paused
    due = due or next_slot(learn.apply(db.settings()), platform)
    if old:
        db.update("posts", old["id"], status="scheduled", due=due, now=now, attempts=0, error=None)
        return old["id"]
    return db.insert("posts", clip_id=clip_id, platform=platform, due=due, now=now)


def auto_queue():
    """Only when approval mode is off: approve strong clean clips and give them times on connected platforms."""
    st = db.settings()
    if st["approval_mode"] or st["automation"] != "running":
        return
    for c in db.query("SELECT * FROM clips WHERE status='review' AND score>=?", st["auto_publish_min_score"]):
        if c["qc"]["status"] != "pass":
            continue
        approve(c["id"], "automation")
        for p in st["auto_platforms"]:
            if oauth.connected(p):
                schedule(c["id"], p)


def reschedule_missed(now=None):
    """Posts whose time passed during a pause get new times, so they do not all go out at once."""
    now, st = now or time.time(), learn.apply(db.settings())
    late = db.query("SELECT * FROM posts WHERE status='scheduled' AND now=0 AND due<? ORDER BY due", now - 600)
    for p in late:
        db.update("posts", p["id"], due=next_slot(st, p["platform"], now))
    return len(late)


def publish_due(now=None, only_asked=False):
    now, st, done = now or time.time(), db.settings(), 0
    for p in db.query("SELECT * FROM posts WHERE status='scheduled' AND due<=? AND (now=1 OR ?) ORDER BY due", now, not only_asked):
        recent = db.one("SELECT COUNT(*) n FROM posts WHERE platform=? AND status IN('published','unknown') AND published>?", p["platform"], now - 86400)["n"]
        if recent >= st["daily_post_limit"]:
            continue
        if not db.execute("UPDATE posts SET status='publishing', attempts=attempts+1 WHERE id=? AND status='scheduled'", p["id"]):
            continue                                  # another worker has it
        _publish(p, st, now)
        done += 1
    return done


def _publish(p, st, now):
    clip, sent = db.get("clips", p["clip_id"]), []
    try:
        rights.require(db.get("videos", clip["video_id"]))       # checked again right before posting
        if clip["status"] not in ("approved", "published"):
            raise Rejected("the clip is no longer approved")
        if not Path(clip["file"] or "").exists():
            raise Rejected("the clip file is missing")
        try:
            db.durable()                              # if the server dies now, it must remember that this post was started
        except Exception as e:
            raise http.Unreachable(f"storage: {e}") from None
        ext, url = PUBLISH[p["platform"]](clip, st, lambda: sent.append(1))
    except Exception as e:
        temporary = isinstance(e, http.Unreachable) or isinstance(e, http.ApiError) and (e.status >= 500 or e.status == 429)
        if sent and not isinstance(e, Rejected) and not (isinstance(e, http.ApiError) and 400 <= e.status < 500):
            v = dict(status="unknown", published=now, error=f"The connection failed during posting. Look on {p['platform']} before trying again. {e}")
        elif temporary and not sent and p["attempts"] < 3:
            v = dict(status="scheduled", due=now + 600 * 3 ** p["attempts"], error=str(e))
        else:
            v = dict(status="failed", error=str(e))
        db.update("posts", p["id"], **v)
        db.log("publish", f"clip {clip['id']} on {p['platform']}: {v['status']}. {e}", "error")
        return
    db.update("posts", p["id"], status="published", external_id=ext, url=url, published=now, error=None)
    db.update("clips", clip["id"], status="published")
    db.log("publish", f"clip {clip['id']} published on {p['platform']}")


def recover():
    """After a crash: posts caught mid-way may or may not be online, so a person decides."""
    db.execute("UPDATE posts SET status='unknown', published=? , error='The program stopped while posting. Look on the platform before trying again.' WHERE status='publishing'", time.time())


def fetch_metrics():
    n = 0
    for p in db.query("SELECT * FROM posts WHERE status='published' AND platform!='export' AND published>?", time.time() - 60 * 86400):
        try:
            m = METRICS[p["platform"]](p)
        except (http.ApiError, http.Unreachable, http.NotConnected, KeyError) as e:
            db.log("analytics", f"{p['platform']} post {p['id']}: {e}", "warn")
            continue
        if m and m.get("views") is not None:
            db.insert("metrics", post_id=p["id"], at=time.time(), **m)
            n += 1
    return n
