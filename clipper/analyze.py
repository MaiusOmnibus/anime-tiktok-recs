"""Whole-video signals: loudness, laughter/reactions, scene cuts and face tracks."""
from __future__ import annotations
import csv, functools
import cv2
import numpy as np
from . import config, media, models

REACTIONS = {"Laughter": 1.0, "Giggle": 1.0, "Chuckle, chortle": 1.0, "Belly laugh": 1.0, "Baby laughter": .8, "Applause": .9,
             "Cheering": .9, "Crowd": .3, "Gasp": .8, "Screaming": .8, "Shout": .6, "Yell": .6, "Whoop": .8, "Crying, sobbing": .8}


def energy(x, rate=16000, hz=10):
    n = rate // hz
    k = len(x) // n
    return 20 * np.log10(np.sqrt((x[:k * n].reshape(k, n) ** 2).mean(1)) + 1e-5)


def audio_events(x, rate=16000, win=2.0, hop=1.0):
    """[(time, label, strength)] for laughter, applause, shouting and similar reactions."""
    import sherpa_onnx as so
    p = models.path("tagger")
    tagger = so.AudioTagging(so.AudioTaggingConfig(
        model=so.AudioTaggingModelConfig(zipformer=so.OfflineZipformerAudioTaggingModelConfig(model=str(p / "model.int8.onnx")), num_threads=min(4, config.THREADS)),
        labels=str(p / "class_labels_indices.csv"), top_k=8))
    out = []
    for a in range(0, max(1, len(x) - int(win * rate)), int(hop * rate)):
        seg = x[a:a + int(win * rate)]
        if np.abs(seg).max(initial=0) < 0.01:
            continue
        s = tagger.create_stream()
        s.accept_waveform(rate, seg)
        for e in tagger.compute(s):
            if e.name in REACTIONS and e.prob > 0.15:
                out.append((round(a / rate + win / 2, 2), e.name, round(float(e.prob * REACTIONS[e.name]), 3)))
    return out


def speakers(x, sents, rate=16000, threshold=0.45):
    """Speaker number for every sentence, from clustered voice embeddings. Very short ones inherit."""
    import sherpa_onnx as so
    ex = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(models.path("speaker")), num_threads=min(4, config.THREADS)))
    centres, counts, out = [], [], []
    for s in sents:
        seg = x[int(s["s"] * rate):int(min(s["e"], s["s"] + 8) * rate)]
        if len(seg) < rate:
            out.append(None); continue
        st = ex.create_stream()
        st.accept_waveform(rate, seg); st.input_finished()
        v = np.array(ex.compute(st)); v /= np.linalg.norm(v) + 1e-9
        sims = [float(v @ c / np.linalg.norm(c)) for c in centres]
        k = int(np.argmax(sims)) if sims else -1
        if k < 0 or sims[k] < threshold:
            centres.append(v.copy()); counts.append(1); k = len(centres) - 1
        else:
            centres[k] += v; counts[k] += 1
        out.append(k)
    prev = 0
    for i, k in enumerate(out):
        if k is None:
            out[i] = prev
        prev = out[i]
    return out


def scene_cuts(proxy, offset=0.0):
    from scenedetect import AdaptiveDetector, detect
    return [offset + s[0].seconds for s in detect(str(proxy), AdaptiveDetector(min_scene_len=8))][1:]


@functools.cache
def _mp():
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision
    det = vision.FaceDetector.create_from_options(vision.FaceDetectorOptions(
        base_options=BaseOptions(model_asset_path=str(models.path("face"))), min_detection_confidence=0.5))
    lm = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(models.path("landmarks"))), output_face_blendshapes=True, num_faces=1,
        min_face_detection_confidence=0.3))
    return mp, det, lm


def detect_faces(bgr):
    """Faces as [cx, cy, w, h] fractions of the frame. The detector is built for close faces, so
    overlapping square tiles are searched as well as the full frame."""
    mp, det, _ = _mp()
    h, w = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    tiles = [(0, 0, w, h)]
    for side in {min(h, w), int(min(h, w) * 0.6)}:
        xs = np.linspace(0, w - side, max(1, int(np.ceil((w - side) / (side * 0.5))) + 1)).astype(int)
        ys = np.linspace(0, h - side, max(1, int(np.ceil((h - side) / (side * 0.5))) + 1)).astype(int)
        tiles += [(int(a), int(b), side, side) for a in xs for b in ys]
    found = []
    for x0, y0, tw, th in dict.fromkeys(tiles):
        img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb[y0:y0 + th, x0:x0 + tw]))
        for d in det.detect(img).detections:
            b = d.bounding_box
            found.append((d.categories[0].score, x0 + b.origin_x + b.width / 2, y0 + b.origin_y + b.height / 2, b.width, b.height))
    keep = []
    for f in sorted(found, reverse=True):
        if all(abs(f[1] - k[1]) > 0.5 * max(f[3], k[3]) or abs(f[2] - k[2]) > 0.5 * max(f[4], k[4]) for k in keep):
            keep.append(f)
    return [[f[1] / w, f[2] / h, f[3] / w, f[4] / h] for f in keep if f[0] > 0.6]


def expression(bgr, face):
    """(mouth opening, smile) of one face, 0..1 each; None when the face mesh does not fit."""
    mp, _, lm = _mp()
    h, w = bgr.shape[:2]
    cx, cy, s = face[0] * w, face[1] * h, max(face[2] * w, face[3] * h)
    x0, x1, y0, y1 = int(max(0, cx - s)), int(min(w, cx + s)), int(max(0, cy - s)), int(min(h, cy + s))
    crop = bgr[y0:y1, x0:x1]
    if min(crop.shape[:2]) < 20:
        return None
    crop = cv2.cvtColor(cv2.resize(crop, (256, 256), interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2RGB)
    r = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop))
    if not r.face_blendshapes:
        return None
    b = {c.category_name: c.score for c in r.face_blendshapes[0]}
    return b["jawOpen"], (b["mouthSmileLeft"] + b["mouthSmileRight"]) / 2


def frames(path, start, end, fps):
    """Yields (time, frame) from a video at a fixed sampling rate."""
    cap = cv2.VideoCapture(str(path))
    try:
        rate = cap.get(cv2.CAP_PROP_FPS) or 30
        first = max(0, int(start * rate))
        cap.set(cv2.CAP_PROP_POS_FRAMES, first)
        nxt, i = start, first
        while i / rate < end:
            if not cap.grab():
                break
            if i / rate >= nxt - 1e-6:
                ok, f = cap.retrieve()
                if ok:
                    yield i / rate, f
                nxt += 1 / fps
            i += 1
    finally:
        cap.release()


def overview(src, info):
    """Sparse look at the whole video: faces as [(time, number, largest smile)] and rough picture changes."""
    faces, cuts, prev = [], [], None
    for t, f in media.overview(src, info):
        ex = [e for e in (expression(f, x) for x in detect_faces(f)[:4]) if e]   # no mesh: not a real face
        faces.append((t, len(ex), round(max((e[1] for e in ex), default=0.0), 3)))
        g = cv2.cvtColor(cv2.resize(f, (32, 18), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(float)
        if prev is not None and np.abs(g - prev).mean() > 28:
            cuts.append(t)
        prev = g
    return faces, cuts


def face_tracks(proxy, offset, duration, cuts, fps=5):
    """`proxy` starts at source time `offset`; all times returned are source times. Dense tracks for one clip: list of {t[], box[], jaw[], smile[]}. Tracks never cross a scene cut."""
    tracks, live, last = [], [], None
    for t, f in frames(proxy, 0, duration, fps):
        t += offset
        if last is not None and any(last < c <= t for c in cuts):
            live = []
        last = t
        free = list(live)
        for face in detect_faces(f):
            best = min(free, key=lambda k: np.hypot(k["box"][-1][0] - face[0], k["box"][-1][1] - face[1]), default=None)
            if best is None or np.hypot(best["box"][-1][0] - face[0], best["box"][-1][1] - face[1]) > max(0.08, 1.2 * face[2]):
                best = {"t": [], "box": [], "jaw": [], "smile": [], "mesh": 0}
                tracks.append(best); live.append(best)
            else:
                free.remove(best)
            ex = expression(f, face)
            best["mesh"] += ex is not None
            ex = ex or (0.0, 0.0)
            best["t"].append(round(t, 3)); best["box"].append([round(float(v), 4) for v in face])
            best["jaw"].append(round(float(ex[0]), 3)); best["smile"].append(round(float(ex[1]), 3))
        live = [k for k in live if t - k["t"][-1] < 1.5]
    need = max(2, int(0.6 * fps))
    return [k for k in tracks if len(k["t"]) >= need and k["mesh"] >= 0.4 * len(k["t"])]


def fingerprint(src, duration, n=16):
    """Perceptual hashes of evenly spaced frames, used to spot re-uploads of the same footage."""
    out = []
    for t in np.linspace(duration * .03, duration * .97, n):
        g = media.grab(src, t)
        out.append("0" * 16 if g is None else f"{int(''.join('1' if b else '0' for b in (g[:, 1:] > g[:, :-1]).ravel()), 2):016x}")
    return " ".join(out)


def same_video(a: str, b: str) -> bool:
    A, B = a.split(), b.split()
    if len(A) != len(B) or not A:
        return False
    close = sum((int(p, 16) ^ int(q, 16)).bit_count() <= 8 for p, q in zip(A, B))
    return close >= 0.8 * len(A)
