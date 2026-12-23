"""Turns a chosen moment into an edit plan: cuts, camera path, zooms and captions.

The plan is plain JSON stored with the clip, so it can be changed in the dashboard and rendered again.
All times inside a plan are source times except `zooms`, which use output time.
"""
from __future__ import annotations
import bisect
import numpy as np
from . import config, styles
from .highlights import EMOTION, FILLERS, STOP, sentences
from .transcribe import norm

ASPECT = config.W / config.H


def levels(x16):
    """Loudness in dB for every 10 ms, lightly smoothed."""
    n = len(x16) // 160
    db = 20 * np.log10(np.sqrt((x16[:n * 160].reshape(n, 160) ** 2).mean(1)) + 1e-6)
    return np.convolve(db, np.ones(3) / 3, "same")


def drop_broken(words, db):
    """Removes inner sentences that were torn by a lost signal: digital silence between their words, or
    right after a last word that was barely recognised."""
    dead = lambda a, b: (db[int(a["e"] * 100):int(b["s"] * 100)] < -90).sum() > 40
    bad = []
    for s in sentences(words, pause=99)[1:-1]:        # by punctuation only, the gap itself must not split them
        ws = words[s["a"]:s["b"] + 1]
        unsure = min(w["p"] for w in ws[-3:]) < 0.35
        if any(dead(a, b) for a, b in zip(ws, ws[1:])) or unsure and dead(ws[-1], words[s["b"] + 1]):
            bad.append(s)
    gone = {i for s in bad for i in range(s["a"], s["b"] + 1)}
    return [w for i, w in enumerate(words) if i not in gone], [(s["s"] - 0.05, words[s["b"] + 1]["s"] - 0.06) for s in bad]


def pauses(words, db, st, events=(), broken=()):
    """For the gap after each word, the range that can be cut, or None. Only audio that is really quiet is
    removed, and people laughing is left in. Selection and editing both use this, so lengths agree."""
    out, n = [], len(db)
    for a, b in zip(words, words[1:]):
        torn = [r for r in broken if r[0] >= a["e"] - 0.1 and r[1] <= b["s"]]
        out.append((a["e"] + 0.12, b["s"] - 0.06) if torn else None)
        if torn or b["s"] - a["e"] <= st["silence_max_gap_s"]:
            continue
        near = db[max(0, int(a["e"] * 100) - 2000):int(b["s"] * 100) + 2000]
        live = near[near > -90]                       # a lost signal is not the room's background level
        speech, floor = (np.percentile(live, 85), np.percentile(live, 5)) if len(live) else (-20, -60)
        i, j = int(a["e"] * 100), min(n, int(b["s"] * 100) - 4)
        gap = db[i:j]
        if any(a["e"] - 0.8 < e[0] < b["s"] + 0.8 for e in events):
            quiet = gap < -90
        else:
            quiet = gap < min(speech - 8, max(speech - 16, floor + 3))
        for k in range(1, len(quiet) - 8):            # ignore clicks and breaths up to 70 ms
            if quiet[k - 1] and not quiet[k] and quiet[k:k + 8].any():
                quiet[k] = True
        best, run = (0, 0), None
        for k, q in enumerate([*quiet, False]):
            if q:
                run = k if run is None else run
            elif run is not None:
                best, run = max(best, (k - run, run)), None
        if best[0] / 100 > st["silence_max_gap_s"] - 0.1:
            half, at = st["silence_keep_s"] / 2, a["e"] + best[1] / 100
            out[-1] = (at + half, at + best[0] / 100 - half)
    return out


def keep_segments(words, cuts, st):
    """Source ranges to keep."""
    drop = [c for c in cuts if c]
    if st["remove_fillers"]:
        drop += [(w["s"], w["e"]) for w in words if norm(w["w"]) in FILLERS and w["e"] - w["s"] < 0.9]
    segs, t = [], max(0.0, words[0]["s"] - 0.08)
    for a, b in sorted(drop):
        if a - t > 0.25:
            segs.append([round(t, 3), round(a, 3)]); t = b
        else:
            t = max(t, b)
    segs.append([round(t, 3), round(words[-1]["e"] + 0.35, 3)])
    return segs


class Timeline:
    """Maps between source time and output time for a list of kept segments."""
    def __init__(self, segs):
        self.segs = segs
        self.out = [0.0]
        for a, b in segs:
            self.out.append(self.out[-1] + b - a)
        self.duration = self.out[-1]

    def to_out(self, t):
        for (a, b), o in zip(self.segs, self.out):
            if t < a:
                return o
            if t <= b:
                return o + t - a
        return self.duration

    def to_src(self, o):
        i = min(len(self.segs) - 1, max(0, bisect.bisect_right(self.out, o) - 1))
        return self.segs[i][0] + o - self.out[i]


def active_track(tracks, t0, t1, prev):
    """The face that is most likely speaking: the one whose mouth moves most in this window."""
    best, score = None, -1.0
    for k, tr in enumerate(tracks):
        idx = [i for i, t in enumerate(tr["t"]) if t0 <= t <= t1]
        if not idx:
            continue
        jaw = [tr["jaw"][i] for i in idx]
        size = np.mean([tr["box"][i][3] for i in idx])
        s = float(np.std(jaw)) + 0.3 * float(np.mean(np.abs(np.diff(jaw)))) if len(jaw) > 1 else 0.0
        s += 0.15 * size + (0.03 if k == prev else 0)
        if s > score:
            best, score = k, s
    return best


def _smooth(v, sigma):
    if len(v) < 3 or sigma <= 0:
        return v
    r = int(3 * sigma) + 1
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    return np.convolve(np.pad(v, r, "edge"), k / k.sum(), "valid")


def camera(tracks, cuts, start, end, info, fps=5):
    """Shots with a virtual-camera path. Each point is [t, centre x, centre y, crop height] in frame fractions."""
    src_ratio = info["width"] / info["height"]
    max_zoom = max(1.0, info["height"] / (config.H / 2.3))
    bounds = [start, *[c for c in cuts if start + 0.3 < c < end - 0.3], end]
    shots = []
    for s0, s1 in zip(bounds, bounds[1:]):
        ts = np.arange(s0, s1 + 1e-6, 1 / fps)
        here = [k for k in tracks if k["t"][-1] >= s0 and k["t"][0] < s1]
        covered = sum(any(k["t"][0] - .5 <= t <= k["t"][-1] + .5 for k in here) for t in ts) / len(ts)
        if not here or covered < 0.35:
            shots.append({"s": round(s0, 3), "e": round(s1, 3), "mode": "fit" if src_ratio > 0.7 else "track",
                          "path": [[round(s0, 3), 0.5, 0.5, 1.0]]})
            continue
        # who is on camera, decided in short windows and held for at least 1.6 s
        picks, prev, held = [], None, 9.0
        for t in ts:
            k = active_track(here, t - 1.0, t + 1.0, prev)
            if k is None:
                k = prev
            elif prev is not None and k != prev:
                prev_live = here[prev]["t"][0] <= t <= here[prev]["t"][-1] + 0.5
                if held < 1.6 and prev_live:
                    k = prev
            held = held + 1 / fps if k == prev else 0.0
            prev = k
            picks.append(k)
        first = next(k for k in picks if k is not None)
        picks = [first if k is None else k for k in picks]
        # one sub-shot per speaker, so a change of speaker is a clean cut and not a slow pan
        i = 0
        while i < len(ts):
            j = i
            while j < len(ts) and picks[j] == picks[i]:
                j += 1
            tr, span = here[picks[i]], ts[i:j]
            box = np.array(tr["box"])
            cx, cy, fh = (np.interp(span, tr["t"], box[:, c]) for c in (0, 1, 3))
            cam = facecam(tr, here, info)
            sub = {"s": round(float(span[0]), 3), "e": round(float(ts[j]) if j < len(ts) else s1, 3), "mode": "split" if cam else "track"}
            if cam:
                sub.update(cam=cam, path=[[sub["s"], 0.5, 0.5, 1.0]])
            else:
                crop_h = 1 / float(np.clip(0.17 / max(1e-3, np.median(fh)), 1.0, max_zoom))
                x, y = _smooth(cx, 0.5 * fps), _smooth(cy, 0.8 * fps)
                crop_w = crop_h * ASPECT / src_ratio
                if np.ptp(x) < 0.07 * crop_w:
                    x = np.full_like(x, np.median(x))
                if np.ptp(y) < 0.12 * crop_h:
                    y = np.full_like(y, np.median(y))
                sub["path"] = [[round(float(t), 3), round(float(a), 4), round(float(b) + 0.14 * crop_h, 4), round(crop_h, 4)]
                               for t, a, b in zip(span, x, y)]
            shots.append(sub)
            i = j
    return shots


def facecam(track, here, info):
    """Streamer layout: one small, still face in an outer corner of a wide frame. Returns its box or None."""
    box = np.array(track["box"])
    cx, cy, w, h = np.median(box, axis=0)
    corner = (cx < 0.25 or cx > 0.75) and (cy < 0.35 or cy > 0.65)
    if len(here) == 1 and info["width"] > 1.5 * info["height"] and h < 0.2 and corner and np.ptp(box[:, 0]) < 0.08:
        return [round(float(v), 4) for v in (cx, cy, w, h)]
    return None


def keywords(words):
    """Marks at most one word in every few for the highlight colour."""
    last = -9
    for i, w in enumerate(words):
        t = norm(w["w"])
        strong = t in EMOTION or any(c.isdigit() for c in t) or (len(t) >= 7 and t not in STOP and not t.endswith("ly")) or (w["w"][:1].isupper() and i and words[i - 1]["w"][-1] not in ".?!:" and len(t) > 3 and t not in STOP)
        w["kw"] = bool(strong and i - last >= 3)
        if w["kw"]:
            last = i
    return words


def zooms(words, tl, style, dynamic):
    """[(output time, zoom level, ramp seconds)]. Jump cuts change framing at once; key words get a soft punch."""
    if not dynamic:
        return [[0.0, 1.0, 0.0]]
    punch = styles.STYLES[style]["punch"]
    z, level, last = [[0.0, 1.0, 0.0]], 1.0, 0.0
    for t in tl.out[1:-1]:
        if t - last >= 1.8:
            level = punch if level == 1.0 else 1.0
            z.append([round(t, 3), level, 0.0]); last = t
    for w in words:
        t = tl.to_out(w["s"])
        if norm(w["w"]) in EMOTION and all(abs(t - a[0]) > 3.0 for a in z) and t < tl.duration - 1.5:
            before = [a for a in z if a[0] < t][-1][1]
            z += [[round(t, 3), punch if before == 1.0 else 1.0, 0.22]]
            z.sort()
    return z


def build(clip, words, sig, tracks, info, st, hook, style=None):
    ws = [dict(w) for w in words[clip["a"]:clip["b"] + 1]]
    ev = [e for e in sig["events"] if clip["start"] <= e[0] <= clip["end"]]
    ws[0]["w"] = ws[0]["w"][:1].upper() + ws[0]["w"][1:]
    segs = keep_segments(ws, sig["pauses"][clip["a"]:clip["b"]], st)
    segs[-1][1] = min(segs[-1][1], info["duration"])
    following = words[clip["b"] + 1]["s"] if clip["b"] + 1 < len(words) else 1e9
    segs[-1][1] = max(ws[-1]["e"] + 0.02, min(segs[-1][1], following - 0.05))
    if st["remove_fillers"]:
        ws = [w for w in ws if norm(w["w"]) not in FILLERS]
    tl = Timeline(segs)
    if style in (None, "auto"):
        style = st["style"] if st["style"] != "auto" else st.get("style_hint") or styles.choose(clip["features"], sum(e[2] for e in ev), len(ws) / tl.duration)
    return {"start": segs[0][0], "end": segs[-1][1], "segments": segs, "words": keywords(ws), "style": style,
            "hook": hook if st["hook_text"] else "", "hook_seconds": st["hook_seconds"], "watermark": st["watermark_text"],
            "shots": camera(tracks, sig["cuts"], segs[0][0], segs[-1][1], info),
            "zooms": zooms(ws, tl, style, st["dynamic_zoom"]), "caption_shift": 0.0, "zoom_scale": 1.0,
            "lufs": st["loudness_lufs"]}


def rezoom(plan, st):
    """Recomputes style-dependent parts after a dashboard edit."""
    plan["zooms"] = zooms(plan["words"], Timeline(plan["segments"]), plan["style"], st["dynamic_zoom"])
    return plan


def caption_chunks(plan):
    """Groups words into short caption cards in output time."""
    sty, tl = styles.STYLES[plan["style"]], Timeline(plan["segments"])
    ends = {s["b"] for s in sentences(plan["words"])}
    out, cur = [], []
    ws = plan["words"]
    for i, w in enumerate(ws):
        cur.append({"w": w["w"], "kw": w.get("kw", False), "s": tl.to_out(w["s"] + plan["caption_shift"]), "e": tl.to_out(w["e"] + plan["caption_shift"])})
        nxt = ws[i + 1] if i + 1 < len(ws) else None
        chars = sum(len(c["w"]) + 1 for c in cur)
        if (nxt is None or i in ends or len(cur) >= sty["words"] or chars + len(nxt["w"]) > sty["chars"] or w["w"][-1] in ",;:"
                or tl.to_out(nxt["s"]) - tl.to_out(w["e"]) > 0.5):
            out.append(cur); cur = []
    for a, b in zip(out, out[1:] + [None]):           # hold a card until the next one unless there is a real pause
        limit = b[0]["s"] if b else tl.duration
        a[-1]["e"] = limit if limit - a[-1]["e"] < 0.6 else a[-1]["e"] + 0.25
    return out
