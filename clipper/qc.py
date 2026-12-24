"""Checks on the finished file. Each check is pass, warn or fail; one fail blocks approval."""
from __future__ import annotations
import difflib, re, subprocess
from pathlib import Path
import cv2
import numpy as np
from . import analyze, config, media, rights, transcribe
from .edit import Timeline
from .highlights import similar

norm = transcribe.norm


def _ff(path, *args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), *args, "-f", "null", "-"], capture_output=True, text=True).stderr


def _align(ref, hyp):
    """Fraction of matching words, plus matched index pairs."""
    sm = difflib.SequenceMatcher(None, ref, hyp, autojunk=False)
    pairs = [(b.a + k, b.b + k) for b in sm.get_matching_blocks() for k in range(b.size)]
    return len(pairs) / max(1, len(ref), len(hyp)), pairs, sm


def check(path, plan, clip, video, st, others=()) -> dict:
    res, fix = [], {}
    add = lambda name, status, detail: res.append({"name": name, "status": status, "detail": detail})
    grade = lambda ok, warn=False: "pass" if ok else "warn" if warn else "fail"
    try:
        rights.require(video)
        add("rights", "pass", f"{rights.AUTHORIZED[video['rights']]}. {video['rights_note'] or ''}".strip())
    except (rights.NotAuthorized, ValueError) as e:
        add("rights", "fail", str(e))

    i = media.probe(path)
    add("format", grade((i["width"], i["height"]) == (config.W, config.H) and i["audio"]), f"{i['width']}x{i['height']}, {i['vcodec']}, audio {'yes' if i['audio'] else 'missing'}")
    tl = Timeline(plan["segments"])
    lo, hi = min(st["clip_min_s"], 30) - 2, st["clip_max_s"] + 1.5
    add("length", grade(lo <= i["duration"] <= hi, True), f"{i['duration']:.1f} s")
    add("complete render", grade(abs(i["duration"] - tl.duration) < 0.25), f"planned {tl.duration:.1f} s")

    err = _ff(path, "-vf", "blackdetect=d=0.1:pix_th=0.08,freezedetect=n=0.0005:d=2", "-af", "silencedetect=n=-45dB:d=1.5")
    black = [float(x) for x in re.findall(r"black_duration:([\d.]+)", err)]
    freeze = re.findall(r"freeze_duration: ([\d.]+)", err)
    quiet = [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", err)]
    add("black frames", grade(not black), "none" if not black else f"{sum(black):.1f} s of black")
    add("frozen picture", grade(not freeze, True), "none" if not freeze else f"{len(freeze)} freezes")
    add("dead air", grade(not quiet, True), "none" if not quiet else f"longest {max(quiet):.1f} s")
    l = media.loudness(path, plan["lufs"])
    add("loudness", grade(abs(float(l["input_i"]) - plan["lufs"]) < 1.5 and float(l["input_tp"]) < -0.3, True), f"{l['input_i']} LUFS, peak {l['input_tp']} dBTP")

    # subtitles: listen to the finished file again and compare it with the captions
    tmp = str(path) + ".qc.wav"
    media.extract_audio(path, tmp)
    x, _ = media.read_wav(tmp)
    Path(tmp).unlink()
    # "freeze-dried" and "freeze dried" are the same speech, so hyphens are split; only first parts are timed
    split = lambda ws, at: [(norm(t), at(w) if k == 0 else None) for w in ws for k, t in enumerate(w["w"].replace("-", " ").split()) if norm(t)]
    cap = split(plan["words"], lambda w: tl.to_out(w["s"] + plan["caption_shift"]))
    heard = split(transcribe.transcribe(x, st), lambda w: w["s"])
    match, pairs, _ = _align([c[0] for c in cap], [h[0] for h in heard])
    timed = [heard[b][1] - cap[a][1] for a, b in pairs if heard[b][1] is not None and cap[a][1] is not None]
    off = np.array(timed or [9.0])
    med, p90 = float(np.median(off)), float(np.percentile(np.abs(off), 90))
    add("subtitle timing", grade(abs(med) < 0.12 and p90 < 0.3, abs(med) < 0.2), f"median offset {med * 1000:+.0f} ms, 90% within {p90 * 1000:.0f} ms")
    if abs(med) >= 0.12:
        fix["caption_shift"] = plan["caption_shift"] + med
    doubtful = []
    if st["language"] == "en":
        other = [t for t in (norm(w) for w in transcribe.second_opinion(x).replace("-", " ").split()) if t]
        ref = [c[0] for c in cap]
        agree, _, sm = _align(ref, other)
        doubtful = [f"{' '.join(ref[a:b])} / {' '.join(other[c:d])}" for tag, a, b, c, d in sm.get_opcodes() if tag == "replace" and d - c <= 4][:8]
        detail = f"{agree:.0%} agreement with a second speech model" + (f". Check: {'; '.join(doubtful)}" if doubtful else "")
        add("subtitle accuracy", grade(agree >= 0.93, agree >= 0.8), detail)
    else:
        add("subtitle accuracy", grade(match >= 0.93, match >= 0.8), f"{match:.0%} match when transcribed again")

    # faces: measured on the rendered picture, inside the shots that track a face
    seen = bad = total = low = 0
    for t, f in analyze.frames(path, 0.5, i["duration"] - 0.3, 0.5):
        src = tl.to_src(t)
        if next((s["mode"] for s in plan["shots"] if s["s"] <= src < s["e"]), "track") != "track":
            continue
        total += 1
        small = cv2.resize(f, (540, 960), interpolation=cv2.INTER_AREA)
        real = [b for b in analyze.detect_faces(small) if b[3] > 0.06 and analyze.expression(small, b)]
        if not real:
            continue
        cx, cy, w, h = max(real, key=lambda b: b[2])
        seen += 1
        bad += cx - w / 2 < 0.03 or cx + w / 2 > 0.97 or cy - h / 2 < 0.02
        low += cy + h / 2 > 0.66
    if total:
        ok = seen >= 0.7 * total and bad <= 0.1 * total and low <= 0.1 * total
        add("face framing", grade(ok, bad <= 0.25 * total and seen >= 0.4 * total), f"face found in {seen} of {total} samples, {bad} cropped, {low} under the subtitles")
        if not ok and plan["zoom_scale"] > 0:
            fix["zoom_scale"] = 0.0
    else:
        add("face framing", "pass", "no tracked face in this layout")

    f, chosen = clip["features"], clip.get("origin") is not None    # a moment that a service chose is yours to judge
    add("context", grade(f["standalone"] >= 0.6, f["standalone"] >= 0.45 or chosen), f"stand-alone score {f['standalone']:.2f}")
    add("score", grade(clip["score"] >= st["min_score"], chosen), f"{clip['score']} (minimum {st['min_score']})")
    twin = max(((similar(clip["transcript"], o["transcript"] or ""), o["id"]) for o in others), default=(0, None))
    add("duplicate", grade(twin[0] < 0.5), "unique" if twin[0] < 0.5 else f"{twin[0]:.0%} the same as clip {twin[1]}")
    status = "fail" if any(r["status"] == "fail" for r in res) else "warn" if any(r["status"] == "warn" for r in res) else "pass"
    return {"status": status, "checks": res, "fix": fix, "doubtful": doubtful}
