"""Horizontal -> 9:16 with subject tracking. Crops only, never stretches."""
from __future__ import annotations
import subprocess
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np

CASCADE = Path(__file__).resolve().parent.parent / "assets/models/lbpcascade_animeface.xml"


@lru_cache(None)
def probe(path: str) -> dict:
    import json
    d = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    n, m = map(int, v["avg_frame_rate"].split("/"))
    return {"w": v["width"], "h": v["height"], "fps": n / m, "dur": float(d["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in d["streams"])}


def read(path: str, start: float, dur: float, fps: float) -> np.ndarray:
    """Frames [n,h,w,3] BGR; the last frame is held if the source ends early."""
    p, n = probe(path), max(1, round(dur * fps))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", path, "-an", "-vf", f"fps={fps}",
                          "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    f = np.frombuffer(raw, np.uint8).reshape(-1, p["h"], p["w"], 3)
    if not len(f):
        raise ValueError(f"no frames at {start}s in {path}")
    return f if len(f) == n else np.concatenate([f, np.repeat(f[-1:], n - len(f), 0)])


@lru_cache(None)
def content_box(path: str) -> tuple[int, int, int, int]:
    """x,y,w,h without letterbox/pillarbox bars (brightest value seen across the film)."""
    p = probe(path)
    peak = np.zeros((p["h"], p["w"]), np.uint8)
    for t in np.linspace(.1, .9, 12) * p["dur"]:
        peak = np.maximum(peak, read(path, float(t), .04, 24)[0].max(2))
    rows, cols = np.flatnonzero((peak > 28).mean(1) > .1), np.flatnonzero((peak > 28).mean(0) > .1)
    return int(cols[0]), int(rows[0]), int(cols[-1] - cols[0] + 1), int(rows[-1] - rows[0] + 1)


def faces(frame: np.ndarray) -> list[tuple[int, int, int, int]]:
    g = cv2.equalizeHist(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
    k = 540 / g.shape[0]
    det = _cascade().detectMultiScale(cv2.resize(g, None, fx=k, fy=k), 1.1, 5, minSize=(48, 48))
    return [tuple(int(v / k) for v in r) for r in det]


@lru_cache(None)
def _cascade():
    return cv2.CascadeClassifier(str(CASCADE))


def _cuts(small: np.ndarray) -> list[int]:
    """Start index of every scene inside the clip, so the crop jumps with a cut and never slides across one."""
    d = np.abs(np.diff(small.astype(np.int16), axis=0)).mean((1, 2, 3))
    base = np.median(d) + 1
    return [0] + [int(i) + 1 for i in np.flatnonzero((d > 22) & (d > 5 * base))]


def track(frames: np.ndarray, crop_w: float, focus=None) -> tuple[np.ndarray, dict]:
    """Crop centre x per frame. focus: None = automatic, 0..1 = fixed, [a,b] = slow pan."""
    n, h, w = frames.shape[:3]
    lo, hi = crop_w / 2, w - crop_w / 2
    idx = list(range(0, n, 6))
    small = np.stack([cv2.resize(f, (96, 54), interpolation=cv2.INTER_AREA) for f in frames])
    found = {i: faces(frames[i]) for i in idx}
    x = np.empty(n)
    starts = _cuts(small) + [n]
    for a, b in zip(starts, starts[1:]):
        if focus is not None:
            f0, f1 = focus if isinstance(focus, (list, tuple)) else (focus, focus)
            x[a:b] = np.linspace(f0, f1, b - a) * w
            continue
        pts = []
        for i in (i for i in idx if a <= i < b):
            if found[i]:
                fx, _, fw, _ = max(found[i], key=lambda r: r[2])
                pts.append((i, fx + fw / 2))
        if not pts:                       # no face: follow movement and detail
            clip = small[a:b].astype(np.float32)
            motion = np.abs(np.diff(clip, axis=0)).mean((0, 3)) if b - a > 1 else 0
            detail = np.abs(cv2.Laplacian(clip.mean(0).mean(2), cv2.CV_32F))
            col = (motion / (np.max(motion) + 1e-6) + .6 * detail / (detail.max() + 1e-6)).sum(0)
            k = max(1, round(crop_w / w * 96))
            best = np.convolve(col, np.ones(k), "valid").argmax() + k / 2
            pts = [(a, best / 96 * w)]
        px, py = zip(*pts)
        path = np.interp(np.arange(a, b), px, py)
        if np.ptp(path) < crop_w * .22:   # small wobble: lock the camera
            path[:] = np.median(path)
        else:
            s = 14
            k = np.exp(-np.linspace(-3, 3, 6 * s + 1) ** 2 / 2)
            path = np.convolve(np.pad(path, 3 * s, "edge"), k / k.sum(), "valid")
        x[a:b] = path
    x = np.clip(x, lo, hi)
    cut = total = 0
    for i, fs in found.items():
        for fx, _, fw, _ in fs:
            total += 1
            cut += not (x[i] - lo <= fx + fw * .1 and fx + fw * .9 <= x[i] + lo)
    return x, {"faces": total, "faces_cropped": cut, "cuts": len(starts) - 2}


def reframe(path: str, start: float, dur: float, fps: float, size=(1080, 1920), focus=None, zoom=(1.0, 1.05)):
    W, H = size
    bx, by, bw, bh = content_box(path)
    fr = read(path, start, dur, fps)[:, by:by + bh, bx:bx + bw]
    base_w = min(bw, bh * W / H)
    x, info = track(fr, base_w, focus)
    info["scale"] = round(H / (base_w * H / W), 2)

    def gen():
        for i, f in enumerate(fr):
            z = zoom[0] + (zoom[1] - zoom[0]) * i / max(1, len(fr) - 1)
            cw, ch = base_w / z, base_w / z * H / W
            cx = np.clip(x[i], cw / 2, bw - cw / 2)
            m = np.float32([[W / cw, 0, -(cx - cw / 2) * W / cw], [0, H / ch, -(bh - ch) * .42 * H / ch]])
            yield cv2.warpAffine(f, m, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return gen, info
