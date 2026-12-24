"""Ties the steps together: import, analyse, choose, edit, check."""
from __future__ import annotations
import json, shutil, time
from pathlib import Path
from . import analyze, config, copywriter, db, edit, highlights, learn, media, qc, render, rights, styles, transcribe


def import_file(path, title=None, rights_basis="unverified", note="", credit="", platform="file", video_id=None, url=None, move=False) -> int:
    """Registers footage. The same file, or the same pictures in another file, is refused as a duplicate."""
    path = Path(path)
    rights.validate(rights_basis, note, credit)
    info = media.probe(path)
    if not info["audio"]:
        raise ValueError("this video has no audio track, so there is no speech to clip")
    digest = media.sha256(path)
    dup = db.one("SELECT id,title FROM videos WHERE sha256=? AND id IS NOT ?", digest, video_id)
    if dup:
        raise ValueError(f"already imported as video {dup['id']} ({dup['title']})")
    dst = config.dirs()["sources"] / f"{digest[:16]}{path.suffix.lower()}"
    if not dst.exists():
        if move:
            shutil.move(path, dst)
        else:
            try:
                dst.hardlink_to(path)                 # no second copy of a large file on the same disk
            except OSError:
                shutil.copy2(path, dst)
    vals = dict(file=str(dst), sha256=digest, duration=info["duration"], rights=rights_basis, rights_note=note, credit=credit, status="ready", error=None, temp=0)
    if video_id:
        if rights_basis == "unverified":              # keep what is already recorded for a discovered video
            for k in ("rights", "rights_note", "credit"):
                vals.pop(k)
        db.update("videos", video_id, **vals)
    else:
        video_id = db.insert("videos", platform=platform, external_id=digest[:16], title=title or path.stem, url=url, **vals)
    db.log("import", f"video {video_id}: {title or path.name} ({info['duration']:.0f} s)")
    return video_id


def work(video) -> Path:
    p = config.dirs()["work"] / str(video["id"])
    p.mkdir(exist_ok=True)
    return p


def _cached(path, make):
    if path.exists():
        return json.loads(path.read_text())
    v = make()
    path.write_text(json.dumps(v))
    return v


def analyse(video, st):
    """Expensive whole-video signals, cached on disk so a crash or a re-run does not repeat them."""
    d, src = work(video), video["file"]
    info = _cached(d / "info.json", lambda: media.probe(src))
    db.span(0, 0.05); db.progress("Reading the video")
    wav = d / "a16.wav"
    if not wav.exists():
        media.extract_audio(src, d / "a16.part.wav"); (d / "a16.part.wav").rename(wav)
    fp = analyze.fingerprint(src, info["duration"])
    db.update("videos", video["id"], fingerprint=fp)
    for o in db.query("SELECT id,title,fingerprint FROM videos WHERE fingerprint IS NOT NULL AND id<?", video["id"]):
        if analyze.same_video(fp, o["fingerprint"]):
            raise ValueError(f"same footage as video {o['id']} ({o['title']})")
    x, _ = media.read_wav(wav)
    key = "words-" + media.hashlib.sha1(json.dumps([st["transcriber"], st["language"], st["whisper_model"], st["replacements"]], sort_keys=True).encode()).hexdigest()[:8]
    db.span(0.05, 0.25)
    words = _cached(d / f"{key}.json", lambda: transcribe.transcribe(x, st))

    db.span(0.25, 0.4); db.progress("Looking for faces, cuts and reactions")

    def look():
        faces, cuts = analyze.overview(src, info)
        return {"events": analyze.audio_events(x), "cuts": cuts, "faces": faces}
    sig = _cached(d / "signals.json", look)
    sig["energy"] = analyze.energy(x)
    sig["levels"] = edit.levels(x)
    words, broken = edit.drop_broken(words, sig["levels"])
    sig["pauses"] = edit.pauses(words, sig["levels"], st, sig["events"], broken)
    sig["speakers"] = analyze.speakers(x, highlights.sentences(words)) if words else []
    sig["engagement"] = video["engagement"] or []
    return info, words, sig


def make_clips(video_id, count=None) -> list[int]:
    video, st = db.get("videos", video_id), learn.apply(db.settings())
    t = time.time()
    try:
        rights.require(video)
        if not video["file"] or not Path(video["file"]).exists():
            raise ValueError("the footage file is missing; attach it first")
        db.update("videos", video_id, status="processing", error=None)
        db.log("engine", f"video {video_id}: analysing")
        info, words, sig = analyse(video, st)
        db.cost("analysis", time.time() - t, f"video {video_id}")
        have = db.query("SELECT * FROM clips WHERE video_id=? AND origin IS NULL", video_id)
        want = count or st["clips_per_video"]
        found = [c for c in highlights.find(words, sig, st, limit=want + len(have) + 3) if c["score"] >= st["min_score"]]
        # never offer again what was already cut, including clips that were rejected
        found = [c for c in found if all(min(c["end"], h["end"]) - max(c["start"], h["start"]) < 0.3 * (c["end"] - c["start"]) for h in have)][:want]
        db.log("engine", f"video {video_id}: {len(words)} words, {len(found)} moments chosen")
        ids = []
        for n, c in enumerate(found):
            db.span(0.4 + 0.6 * n / len(found), 0.4 + 0.6 * (n + 1) / len(found)); db.progress(f"Editing clip {n + 1} of {len(found)}")
            at, dur = max(0, c["start"] - .5), c["end"] - c["start"] + 1.2
            proxy = work(video) / "passage.mp4"
            media.make_proxy(video["file"], proxy, info, at, dur)
            exact = {**sig, "cuts": analyze.scene_cuts(proxy, at)}
            tracks = analyze.face_tracks(proxy, at, dur, exact["cuts"])
            hook = copywriter.hook(c)
            plan = edit.build(c, words, exact, tracks, info, st, hook)
            meta = copywriter.write(c, video, hook)
            cid = db.insert("clips", video_id=video_id, start=c["start"], end=c["end"], score=c["score"], features=c["features"], transcript=c["text"],
                            plan=plan, status="rendering", **meta)
            ids.append(cid)
            render_clip(cid)
        db.update("videos", video_id, status="processed")
        if video["temp"]:
            release(video_id)
        return ids
    except Exception as e:
        db.update("videos", video_id, status="error", error=str(e))
        db.log("engine", f"video {video_id}: {e}", "error")
        raise


PAD = 2.0


def release(video_id):
    """Footage that was only fetched for clipping: each clip keeps its own few seconds, so it can still be edited, and the rest goes."""
    video = db.get("videos", video_id)
    src = Path(video["file"])
    for c in db.query("SELECT id, plan FROM clips WHERE video_id=? AND source IS NULL AND plan IS NOT NULL", video_id):
        a, b = max(0, c["plan"]["segments"][0][0] - PAD), c["plan"]["segments"][-1][1] + PAD
        dst = config.dirs()["sources"] / f"part-{c['id']}.mp4"
        try:
            media.cut(src, dst, a, b - a)
        except RuntimeError as e:
            db.log("storage", f"clip {c['id']} keeps no footage of its own: {e}", "warn")
            continue
        db.update("clips", c["id"], plan=shift(db.get("clips", c["id"])["plan"], -a), source=str(dst))
    db.update("videos", video_id, file=None)
    src.unlink(missing_ok=True)
    db.log("storage", f"the downloaded original of video {video_id} was deleted")


def shift(plan, by):
    """The same edit for footage that starts at another time. Zooms are in output time and stay."""
    t = lambda x: round(x + by, 3)
    return {**plan, "start": t(plan["start"]), "end": t(plan["end"]), "segments": [[t(s), t(e)] for s, e in plan["segments"]], "words": [{**w, "s": t(w["s"]), "e": t(w["e"])} for w in plan["words"]],
            "shots": [{**x, "s": t(x["s"]), "e": t(x["e"]), "path": [[t(p[0]), *p[1:]] for p in x["path"]]} for x in plan["shots"]]}


def add_finished(video_id, path, item, origin) -> int:
    """A moment that was already cut out elsewhere. It gets the same subtitles, hook, sound, checks and review as every other clip."""
    video, st, t = db.get("videos", video_id), learn.apply(db.settings()), time.time()
    rights.require(video)
    path, info = Path(path), media.probe(path)
    if not info["audio"]:
        raise ValueError("this clip has no sound")
    d = work(video) / path.stem
    d.mkdir(exist_ok=True)
    media.extract_audio(path, d / "a16.wav")
    x, _ = media.read_wav(d / "a16.wav")
    levels, events = edit.levels(x), analyze.audio_events(x)
    words, broken = edit.drop_broken(transcribe.transcribe(x, st), levels)
    if len(words) < 5:
        raise ValueError("nobody speaks in this clip")
    media.make_proxy(path, d / "passage.mp4", info, 0, info["duration"])
    tall = info["width"] / info["height"] < 0.7       # already framed for phones: keep the whole picture, a watermark included
    cuts = analyze.scene_cuts(d / "passage.mp4")
    sig = {"events": events, "cuts": cuts, "faces": analyze.overview(path, info)[0], "energy": analyze.energy(x), "levels": levels, "pauses": edit.pauses(words, levels, st, events, broken), "engagement": []}
    c = highlights.whole(words, sig, st)
    hook = copywriter.hook(c)
    plan = edit.build(c, words, sig, [] if tall else analyze.face_tracks(d / "passage.mp4", 0, info["duration"], cuts), info, st, hook)
    plan.update({"zoom_scale": 0.0} if tall else {}, burned=bool(item.get("burned")))
    meta = copywriter.write(c, video, hook)
    if item.get("title"):
        meta["title"] = item["title"][:95]
    if item.get("description"):
        meta["description"] = "\n".join([item["description"].strip()[:1500], *meta["description"].split("\n")[1:]])
    if item.get("tags"):
        meta["hashtags"] = item["tags"]
    cid = db.insert("clips", video_id=video_id, score=c["score"], features=c["features"], transcript=c["text"], plan=plan, status="rendering", source=str(path), origin=origin, **meta)
    db.cost("analysis", time.time() - t, f"clip {cid}")
    render_clip(cid)
    return cid


def render_clip(clip_id):
    """Renders, checks, and re-renders once if a problem can be corrected automatically."""
    clip, st, t = db.get("clips", clip_id), db.settings(), time.time()
    video = db.get("videos", clip["video_id"])
    try:
        rights.require(video)
        src = video["file"] if clip["source"] is None else clip["source"]
        if not src or not Path(src).exists():
            raise ValueError("the footage of this clip was deleted, so it cannot be made again")
        plan, info = clip["plan"], media.probe(src)
        dst = config.dirs()["clips"] / f"clip_{clip_id:04d}.mp4"
        others = db.query("SELECT id,transcript FROM clips WHERE id<? AND status!='rejected'", clip_id)
        db.update("clips", clip_id, status="rendering", error=None)
        for attempt in (1, 2):
            dur = render.render(plan, src, info, dst, work(video) / f"clip{clip_id}", lambda x: db.progress(f"Rendering clip {clip_id}", 0.85 * x))
            db.progress(f"Checking clip {clip_id}", 0.87)
            q = qc.check(dst, plan, clip, video, st, others)
            if q["status"] == "pass" or not q["fix"] or attempt == 2:
                break
            db.log("quality", f"clip {clip_id}: correcting {', '.join(q['fix'])} and rendering again")
            plan.update(q["fix"])
        q["attempts"] = attempt
        status = "failed_qc" if q["status"] == "fail" else "review"
        db.update("clips", clip_id, plan=plan, file=str(dst), thumb=str(dst.with_suffix(".jpg")), duration=dur, qc=q, status=status)
        db.cost("render", time.time() - t, f"clip {clip_id}")
        db.log("quality", f"clip {clip_id}: {q['status']}, score {clip['score']}, {dur:.0f} s, made in {time.time() - t:.0f} s")
    except Exception as e:
        db.update("clips", clip_id, status="error", error=str(e))
        db.log("render", f"clip {clip_id}: {e}", "error")
        raise


def edit_clip(clip_id, changes: dict):
    """Applies dashboard edits to the stored plan. The caller queues the new render."""
    clip, st = db.get("clips", clip_id), db.settings()
    plan, vals = clip["plan"], {}
    for k in ("title", "description", "hashtags"):
        if k in changes:
            vals[k] = changes[k]
    if "hook" in changes:
        plan["hook"] = str(changes["hook"])[:90]
    if changes.get("style") in styles.STYLES:
        plan["style"] = changes["style"]
    if "captions" in changes:
        new, old = changes["captions"].split(), plan["words"]
        if not new:
            raise ValueError("captions cannot be empty")
        plan["words"] = edit.keywords(retime(old, new))
        vals["transcript"] = " ".join(new)
    if "trim_start" in changes or "trim_end" in changes:
        trim(plan, float(changes.get("trim_start", 0)), float(changes.get("trim_end", 0)))
    edit.rezoom(plan, st)
    db.update("clips", clip_id, plan=plan, **vals)


def retime(old, new):
    """Keeps the timing of unchanged words and spreads changed ones over the time they replace."""
    import difflib
    out = []
    a, b = [w["w"].lower() for w in old], [w.lower() for w in new]
    for tag, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or j - i == l - k:
            out += [{**old[i + n], "w": new[k + n]} for n in range(l - k)]
        elif l > k:
            s = old[i]["s"] if i < len(old) else old[-1]["e"]
            e = old[j - 1]["e"] if j > i else (old[i]["s"] if i < len(old) else s + 0.2 * (l - k))
            s = min(s, out[-1]["e"]) if out and j == i else s
            step = max(0.02, (e - s) / (l - k))
            out += [{"w": new[k + n], "s": s + n * step, "e": s + (n + 1) * step, "p": 1.0} for n in range(l - k)]
    return out


def trim(plan, start, end):
    """Removes seconds of finished video from the start and the end."""
    tl = edit.Timeline(plan["segments"])
    if start < 0 or end < 0 or tl.duration - start - end < 5:
        raise ValueError("a clip must keep at least 5 seconds")
    a, b = tl.to_src(start), tl.to_src(tl.duration - end)
    plan["segments"] = [[max(s, a), min(e, b)] for s, e in plan["segments"] if e > a + .02 and s < b - .02]
    plan["words"] = [w for w in plan["words"] if w["s"] >= a - .05 and w["e"] <= b + .2]
    plan["start"], plan["end"] = a, b
    if not plan["words"]:
        raise ValueError("nothing is said in the part that would be left")
