import numpy as np
import pytest
from clipper import analyze, config, copywriter, edit, highlights, pipeline, rights, transcribe

ST = config.merged({"use_ollama": False})


def words(text, start=0.0, step=0.36, gap=None):
    out, t = [], start
    for w in text.split():
        out.append({"w": w, "s": round(t, 3), "e": round(t + step * .85, 3), "p": .95})
        t += step + (0.3 if w[-1] in ".?!" else 0)
    return out


GOOD = ("What is the worst thing that ever happened to you up there? The worst thing was the day the alarm went off and nobody knew why. "
        "I was terrified, and I thought we would die in that tiny room. We closed every hatch and waited for the answer from the ground. "
        "Imagine sitting in the dark with your best friends and hearing nothing at all. After an hour we learned that the sensor was broken. "
        "The only real danger was the disaster in our own heads. I still laugh about it with the crew today, because fear is a strange thing. "
        "You learn who your friends are in the dark. That night changed my life forever.")
DULL = ("And so we have the thing over there. It was then moved to the other side of that. They did it again later on. " * 5)


def test_finds_the_good_moment_and_scores_in_range():
    w = words(DULL) ; w += words(GOOD, w[-1]["e"] + 1.0) ; w += words(DULL, w[-1]["e"] + 1.0)
    n = int(w[-1]["e"]) + 2
    sig = {"events": [], "cuts": [], "faces": [], "energy": np.zeros(n * 10), "pauses": [None] * len(w)}
    c = highlights.find(w, sig, ST)
    assert c[0]["text"].startswith("What is the worst thing")
    assert all(0 <= k["score"] <= 100 for k in c)
    assert all(ST["clip_min_s"] <= k["length"] <= ST["clip_max_s"] for k in c)
    assert c[0]["score"] > 1.2 * highlights.score_window(w, highlights.sentences(w)[:12], None, sig, __import__("collections").Counter(), ST)["score"]


def test_clip_opens_on_its_point():
    w = words("But the thing I miss most is a hot shower.")
    s = highlights.clean_start(highlights.sentences(w)[0], w)
    assert s["text"].startswith("The thing") and s["a"] == 1


def test_audience_signal_raises_score():
    w = words(GOOD)
    base = {"events": [], "cuts": [], "faces": [], "energy": np.zeros(900), "pauses": [None] * len(w)}
    a = highlights.find(w, dict(base), ST, 1)[0]["score"]
    b = highlights.find(w, {**base, "engagement": [{"t": 20, "weight": 5}]}, ST, 1)[0]["score"]
    assert b > a


def test_no_words_no_clips():
    assert highlights.find([], {}, ST) == []


def test_silence_is_cut_but_speech_and_laughter_stay():
    w = [{"w": "One", "s": 1.0, "e": 1.4, "p": 1}, {"w": "two", "s": 3.4, "e": 3.8, "p": 1}, {"w": "three.", "s": 4.0, "e": 4.4, "p": 1}]
    x = np.random.default_rng(0).normal(0, .001, 16000 * 6).astype(np.float32)
    for k in w:
        x[int(k["s"] * 16000):int(k["e"] * 16000)] += np.sin(np.arange(int(k["e"] * 16000) - int(k["s"] * 16000)) / 8) * .3
    segs = edit.keep_segments(w, edit.pauses(w, edit.levels(x), ST), ST)
    assert len(segs) == 2 and all(any(a <= k["s"] and k["e"] <= b + .01 for a, b in segs) for k in w)
    assert edit.Timeline(segs).duration < 2.2
    assert len(edit.keep_segments(w, edit.pauses(w, edit.levels(x), ST, [(2.4, "Laughter", .8)]), ST)) == 1


def test_sentence_torn_by_lost_signal_is_removed():
    w = words(GOOD)
    i = next(i for i, k in enumerate(w) if k["w"] == "Imagine") + 3
    for k in w[i:]:
        k["s"] += 2; k["e"] += 2
    x = np.full(16000 * 70, .05, np.float32)
    assert edit.drop_broken(w, edit.levels(x))[1] == []       # a plain pause is fine
    x[int(w[i - 1]["e"] * 16000):int(w[i]["s"] * 16000)] = 0
    kept, spans = edit.drop_broken(w, edit.levels(x))
    assert len(spans) == 1 and "Imagine" not in [k["w"] for k in kept] and "nothing" not in [k["w"] for k in kept]
    segs = edit.keep_segments(kept, edit.pauses(kept, edit.levels(x), ST, (), spans), ST)
    assert not any(a < w[i]["s"] < b for a, b in segs) and all(any(a <= k["s"] <= b for a, b in segs) for k in kept)


def test_timeline_round_trip():
    tl = edit.Timeline([[10, 12], [15, 18]])
    assert tl.duration == 5 and tl.to_out(16) == 3 and tl.to_src(3) == 16 and tl.to_out(13) == 2


def _track(x, talk, n=100):
    r = np.random.default_rng(1)
    return {"t": [i / 5 for i in range(n)], "box": [[x, .35, .08, .15]] * n, "smile": [0] * n, "mesh": n,
            "jaw": [float(r.random() * .6) if talk(i / 5) else .02 for i in range(n)]}


INFO = {"width": 1920, "height": 1080, "duration": 60}


def test_camera_follows_the_person_who_speaks():
    shots = edit.camera([_track(.25, lambda t: t < 10), _track(.75, lambda t: t >= 10)], [], 0, 19.8, INFO)
    assert [round(s["path"][0][1], 2) for s in shots] == [.25, .75]
    assert abs(shots[1]["s"] - 10) < 1.2
    assert shots[0]["e"] == shots[1]["s"]


def test_camera_without_faces_shows_the_whole_picture_and_streamer_layout():
    assert edit.camera([], [], 0, 10, INFO)[0]["mode"] == "fit"
    t = _track(.1, lambda t: True); t["box"] = [[.1, .15, .06, .1]] * 100
    assert edit.camera([t], [], 0, 19, INFO)[0]["mode"] == "split"


def test_camera_splits_at_scene_cuts():
    s = edit.camera([_track(.5, lambda t: True)], [7.0], 0, 19.8, INFO)
    assert len(s) == 2 and s[0]["e"] == 7.0


def test_caption_cards_are_short_ordered_and_complete(clip):
    from clipper import db
    p = db.get("clips", clip)["plan"]
    ch = edit.caption_chunks(p)
    assert [c["w"] for k in ch for c in k] == [w["w"] for w in p["words"]]
    assert all(len(k) <= 3 for k in ch)
    t = [c["s"] for k in ch for c in k]
    assert t == sorted(t)


def test_replacements_keep_time_and_punctuation():
    w = words("this is coin tv. Thanks")
    out = transcribe.apply_replacements(w, {"coin tv": "KOIN TV"})
    assert [x["w"] for x in out] == ["this", "is", "KOIN", "TV.", "Thanks"]
    assert out[3]["e"] <= out[4]["s"]


def test_retime_after_caption_edit():
    old = words("one two three four")
    new = pipeline.retime(old, "one 2 three and four".split())
    assert [x["w"] for x in new] == "one 2 three and four".split()
    assert new[1]["s"] == old[1]["s"] and new[4]["s"] == old[3]["s"]
    assert all(a["s"] <= b["s"] for a, b in zip(new, new[1:]))


def test_trim(clip):
    from clipper import db
    p = db.get("clips", clip)["plan"]
    pipeline.trim(p, 1.0, 1.0)
    assert abs(edit.Timeline(p["segments"]).duration - 7) < .01 and p["words"][0]["s"] >= .9
    with pytest.raises(ValueError):
        pipeline.trim(p, 5, 5)


def test_rights_gate():
    for bad in ({"rights": "unverified"}, {"rights": "permission", "rights_note": ""}, {"rights": "cc_by", "rights_note": "x", "credit": ""}):
        with pytest.raises((rights.NotAuthorized, ValueError)):
            rights.require({"id": 1, "rights_note": "", "credit": "", **bad})
    rights.require({"id": 1, "rights": "owned", "rights_note": None, "credit": None})


def test_unverified_video_is_never_processed(home):
    from clipper import db
    v = db.insert("videos", platform="file", external_id="z", title="z", file="/nope")
    with pytest.raises(rights.NotAuthorized):
        pipeline.make_clips(v)
    assert db.query("SELECT * FROM clips") == []


def test_hook_is_short_and_from_the_transcript():
    c = {"sentences": ["So the thing I miss most from Earth is my dog.", "And then we left."]}
    h = copywriter.hook(c)
    assert "thing I miss most" in h and len(h.split()) <= 10


def test_same_video_and_similar_text():
    a = " ".join(f"{i:016x}" for i in range(1000, 1016))
    assert analyze.same_video(a, a) and not analyze.same_video(a, " ".join(["ffffffffffffffff"] * 16))
    assert highlights.similar(GOOD, GOOD) == 1 and highlights.similar(GOOD, DULL) < .1


def test_local_model_cannot_sink_scores_or_invent_hooks(monkeypatch):
    from clipper import highlights as h
    text = "The thing I miss most from earth is running water and a sink"
    def run(answers):
        it = iter(answers)
        monkeypatch.setattr(h, "ollama", lambda *a, **k: next(it))
        pool = [{"text": text, "score": 86.0}, {"text": text, "score": 70.0}]
        h.rerank(pool, ST)
        return pool
    flat = run([{"score": 20, "hook": "The cosmic price of space travel", "title": "Miss running water"}] * 2)
    assert [c["score"] for c in flat] == [86.0, 70.0]
    assert "llm_hook" not in flat[0] and flat[0]["llm_title"] == "Miss running water"
    assert [c["score"] for c in run([{"score": 0}, {"score": 100}])] == [74.0, 82.0]
    assert [c["score"] for c in run([{"score": "bad"}, None])] == [86.0, 70.0]
