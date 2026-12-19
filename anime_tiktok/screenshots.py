"""Screenshot collection, analysis and selection.

Sources, in order of preference:
1. Local video files you own or are permitted to use
   (local_videos/<AniList id or title slug>/*.mkv|mp4|...). Frames are
   extracted with FFmpeg from the middle of each episode (skipping opening and
   ending credits) and the final quarter of the series is skipped.
2. Official episode thumbnails published by the licensed streaming service
   (Crunchyroll), as linked from AniList's `streamingEpisodes` field and from
   MyAnimeList's episode-video list (via Jikan). These are real frames from
   the episodes - not posters, key visuals, manga panels, fan art or AI art.

Each candidate is tied to the AniList/MAL id it was listed under, which is how
we verify it belongs to the correct anime.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import imagehash
import numpy as np
from PIL import Image

from . import config, http, jikan

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".ts"}

_face_cascade = None


def face_cascade():
    global _face_cascade
    if _face_cascade is None:
        _face_cascade = cv2.CascadeClassifier(str(config.FACE_CASCADE))
    return _face_cascade


@dataclass
class Candidate:
    path: str
    source: str                 # "crunchyroll_thumbnail" | "local_video"
    source_url: str | None
    episode: float | None
    episode_title: str | None
    width: int = 0
    height: int = 0
    metrics: dict = field(default_factory=dict)
    faces: list = field(default_factory=list)   # [x, y, w, h] in source pixels
    phash: str = ""
    score: float = 0.0
    rejected: str | None = None
    permission: str = ""

    def to_dict(self):
        return asdict(self)


PERMISSION_THUMB = (
    "Official episode thumbnail published by the licensed streaming service "
    "(Crunchyroll) and linked from the AniList/MyAnimeList database APIs. "
    "Copyright belongs to the anime's rights holders; no reuse licence is granted. "
    "Used as a small number of stills for commentary/recommendation (fair use "
    "assumption - review before monetised use)."
)
PERMISSION_LOCAL = (
    "Frame extracted from a local video file supplied by the user, who confirmed "
    "they own or are permitted to use it. Copyright belongs to the rights holders."
)


# --------------------------------------------------------------------------- collect

def _episode_number(title: str | None) -> float | None:
    if not title:
        return None
    m = re.search(r"(?:Episode|Ep\.?|#)\s*(\d+(?:\.\d+)?)", title, re.I)
    return float(m.group(1)) if m else None


def _video_dir_for(media: dict) -> Path | None:
    names = {str(media["id"])}
    for t in (media["title"].get("english"), media["title"].get("romaji")):
        if t:
            names.add(re.sub(r"[^\w]+", "_", t).strip("_").lower())
    if not config.LOCAL_VIDEO_DIR.exists():
        return None
    for d in config.LOCAL_VIDEO_DIR.iterdir():
        if d.is_dir() and re.sub(r"[^\w]+", "_", d.name).strip("_").lower() in names:
            return d
    return None


def _ffprobe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def collect_local(media: dict, dest: Path, total_eps: int, per_file: int = 12) -> list[Candidate]:
    vdir = _video_dir_for(media)
    if not vdir:
        return []
    files = sorted(p for p in vdir.rglob("*") if p.suffix.lower() in VIDEO_EXT)
    cands: list[Candidate] = []
    for idx, f in enumerate(files, start=1):
        ep = _episode_number(f.stem.replace("_", " ")) or float(idx)
        try:
            dur = _ffprobe_duration(f)
        except Exception:
            continue
        # skip OP (first ~20%) and ED/preview (last ~15%)
        for k in range(per_file):
            t = dur * (0.20 + 0.65 * (k + 0.5) / per_file)
            out = dest / f"local_ep{ep:g}_{k:02d}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(f),
                                "-frames:v", "1", str(out)], capture_output=True)
            if r.returncode == 0 and out.exists():
                cands.append(Candidate(str(out), "local_video", f"file://{f}", ep, f.stem,
                                       permission=PERMISSION_LOCAL))
    return cands


def collect_thumbnails(media: dict, dest: Path) -> list[Candidate]:
    seen_urls: set[str] = set()
    items: list[tuple[str, str | None, float | None, str]] = []
    for e in media.get("streamingEpisodes") or []:
        if e.get("thumbnail"):
            items.append((e["thumbnail"], e.get("title"), _episode_number(e.get("title")), "AniList streamingEpisodes"))
    if media.get("idMal"):
        for v in jikan.episode_videos(media["idMal"]):
            img = ((v.get("images") or {}).get("jpg") or {}).get("image_url")
            if img:
                items.append((img, v.get("title") or v.get("episode"), _episode_number(v.get("episode")), "MyAnimeList (Jikan)"))
    # Long series: analyse an even spread of at most MAX_THUMBS episodes.
    MAX_THUMBS = 30
    if len(items) > MAX_THUMBS:
        step = len(items) / MAX_THUMBS
        items = [items[int(i * step)] for i in range(MAX_THUMBS)]
    cands = []
    for url, title, ep, listed_by in items:
        url = url.replace("http://", "https://")
        if url in seen_urls:
            continue
        seen_urls.add(url)
        name = f"thumb_ep{ep:g}" if ep is not None else "thumb_" + hashlib.md5(url.encode()).hexdigest()[:8]
        out = dest / f"{name}{Path(url.split('?')[0]).suffix or '.jpg'}"
        try:
            http.download(url, out)
        except Exception:
            continue
        c = Candidate(str(out), "crunchyroll_thumbnail", url, ep, title, permission=PERMISSION_THUMB)
        c.metrics["listed_by"] = listed_by
        cands.append(c)
    return cands


# --------------------------------------------------------------------------- analyse

def _colorfulness(rgb: np.ndarray) -> float:
    r, g, b = [rgb[..., i].astype(np.float32) for i in range(3)]
    rg, yb = np.abs(r - g), np.abs(0.5 * (r + g) - b)
    return float(np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2))


def _subtitle_score(rgb: np.ndarray) -> float:
    """Burned-in subtitles: many small white glyphs with dark outlines in the
    bottom band. Returns a 0..1 likelihood."""
    h = rgb.shape[0]
    band = rgb[int(h * 0.72): int(h * 0.97)]
    gray = cv2.cvtColor(band, cv2.COLOR_RGB2GRAY)
    white = (band.min(axis=2) > 215).astype(np.uint8)
    dark = cv2.dilate((gray < 50).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2)
    outlined = white & dark
    n, _, stats, _ = cv2.connectedComponentsWithStats(white, 8)
    glyphs = [s for s in stats[1:] if 6 <= s[cv2.CC_STAT_AREA] <= 600 and s[cv2.CC_STAT_HEIGHT] < band.shape[0] * 0.5]
    if len(glyphs) < 8:
        return 0.0
    ys = np.array([s[cv2.CC_STAT_TOP] + s[cv2.CC_STAT_HEIGHT] / 2 for s in glyphs])
    aligned = (np.abs(ys - np.median(ys)) < band.shape[0] * 0.12).mean()
    ratio = outlined.sum() / max(white.sum(), 1)
    return float(min(1.0, aligned * min(1.0, len(glyphs) / 20) * min(1.0, ratio * 3)))


def content_box(rgb: np.ndarray, thresh: float = 14.0) -> list[int]:
    """Bounding box of the picture without black pillar/letterbox bars."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    cols = np.where(gray.mean(axis=0) > thresh)[0]
    rows = np.where(gray.mean(axis=1) > thresh)[0]
    h, w = gray.shape
    if len(cols) < w * 0.5 or len(rows) < h * 0.5:
        return [0, 0, w, h]
    x0, x1, y0, y1 = int(cols[0]), int(cols[-1]) + 1, int(rows[0]), int(rows[-1]) + 1
    # only treat as bars if they are substantial (>2% of the side)
    if x0 < w * 0.02: x0 = 0
    if w - x1 < w * 0.02: x1 = w
    if y0 < h * 0.02: y0 = 0
    if h - y1 < h * 0.02: y1 = h
    return [x0, y0, x1, y1]


def load_content(c: Candidate) -> Image.Image:
    img = Image.open(c.path).convert("RGB")
    box = c.metrics.get("content_box") or content_box(np.asarray(img))
    c.metrics["content_box"] = box
    return img.crop(box) if box != [0, 0, img.width, img.height] else img


def analyse(c: Candidate) -> Candidate:
    img = load_content(c)   # original file is never modified
    c.width, c.height = img.size
    rgb = np.asarray(img)
    small = cv2.resize(rgb, (640, int(640 * c.height / c.width)), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    lap = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    # Tenengrad (gradient energy) - robust sharpness measure for flat-shaded art
    gx, gy = cv2.Sobel(gray, cv2.CV_64F, 1, 0), cv2.Sobel(gray, cv2.CV_64F, 0, 1)
    ten = float(np.mean(gx ** 2 + gy ** 2))
    m = {
        "laplacian_var": round(lap, 1),
        "tenengrad": round(ten, 1),
        "colorfulness": round(_colorfulness(small), 1),
        "contrast": round(float(gray.std()), 1),
        "brightness": round(float(gray.mean()), 1),
        "dark_fraction": round(float((gray < 28).mean()), 3),
        "flat_fraction": round(float((np.abs(cv2.Laplacian(gray, cv2.CV_64F)) < 2).mean()), 3),
        "subtitle_likelihood": round(_subtitle_score(small), 2),
        "letterboxed": bool(gray[:8].mean() < 10 and gray[-8:].mean() < 10 and gray.mean() > 40),
    }
    c.metrics.update(m)
    faces = face_cascade().detectMultiScale(cv2.equalizeHist(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)),
                                            scaleFactor=1.08, minNeighbors=4,
                                            minSize=(max(20, c.width // 30),) * 2)
    c.faces = [list(map(int, f)) for f in faces] if len(faces) else []
    c.phash = str(imagehash.phash(img))
    return c


def _reject_reason(c: Candidate, total_eps: int) -> str | None:
    m = c.metrics
    if c.width < 480:
        return "resolution too low"
    if m["dark_fraction"] > 0.55 or m["brightness"] < 25:
        return "too dark / black or title-card frame"
    if m["contrast"] < 18:
        return "flat / washed-out frame (likely transition)"
    if m["tenengrad"] < 120 and m["laplacian_var"] < 40:
        return "blurry"
    if m["subtitle_likelihood"] >= 0.6:
        return "burned-in subtitles / on-screen text"
    if m["letterboxed"]:
        return "letterboxed frame"
    if c.episode is not None and total_eps >= 4:
        cutoff = max(1, math.floor(total_eps * config.SPOILER_CUTOFF))
        if c.episode > cutoff:
            return f"spoiler guard: episode {c.episode:g} is in the final {100 - int(config.SPOILER_CUTOFF * 100)}% of the series"
    return None


def _norm(v: float, lo: float, hi: float) -> float:
    return float(min(1.0, max(0.0, (v - lo) / (hi - lo))))


def score(c: Candidate, total_eps: int) -> float:
    m = c.metrics
    sharp = _norm(math.log1p(m["tenengrad"]), math.log1p(1500), math.log1p(30000))
    color = _norm(m["colorfulness"], 15, 75)
    contrast = _norm(m["contrast"], 25, 70)
    exposure = 1.0 - min(1.0, abs(m["brightness"] - 120) / 100)
    face_area = sum(w * h for _, _, w, h in c.faces) / max(c.width * c.height, 1)
    character = min(1.0, 0.6 * bool(c.faces) + 6 * face_area)
    early = 1.0 if c.episode is None else 1.0 - 0.4 * min(1.0, (c.episode - 1) / max(total_eps, 1))
    s = (0.26 * sharp + 0.22 * color + 0.14 * contrast + 0.10 * exposure
         + 0.20 * character + 0.08 * early)
    s -= 0.3 * m["subtitle_likelihood"]
    if c.source == "local_video":
        s += 0.05  # native resolution, preferred
    return round(s, 4)


def _eye_lines(c: Candidate) -> list[float]:
    """Approximate eye height of each detected face, as a fraction of frame height."""
    return [(y + 0.35 * h) / c.height for _, y, _, h in c.faces]


def top_safe(c: Candidate) -> bool:      # title band covers the bottom ~20% of the top image
    return all(e < 0.78 for e in _eye_lines(c))


def bottom_safe(c: Candidate) -> bool:   # title/info band covers the top ~30% of the bottom image
    return all(e > 0.34 for e in _eye_lines(c))


def _best_pair(pool: list[Candidate]) -> list[Candidate]:
    """Best [top, bottom] pair: high quality, different episodes, at least one
    with characters, and no character's eyes hidden behind the title text."""
    best, best_val = pool[:2], -1e9
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            for top, bot in ((a, b), (b, a)):
                v = top.score + bot.score
                v += 0.25 if (top_safe(top) and bottom_safe(bot)) else 0
                v += 0.06 if (top.faces or bot.faces) else 0
                v -= 0.08 if (top.episode is not None and top.episode == bot.episode) else 0
                if v > best_val:
                    best, best_val = [top, bot], v
    return best


def select_best(cands: list[Candidate], total_eps: int, n: int = 2) -> tuple[list[Candidate], list[Candidate]]:
    for c in cands:
        try:
            analyse(c)
        except Exception as e:
            c.rejected, c.score = f"unreadable image ({e.__class__.__name__})", 0.0
            continue
        c.rejected = _reject_reason(c, total_eps)
        c.score = score(c, total_eps)
    ok = [c for c in cands if not c.rejected]
    # de-duplicate near-identical scenes (perceptual hash distance)
    ok.sort(key=lambda c: c.score, reverse=True)
    unique: list[Candidate] = []
    for c in ok:
        h = imagehash.hex_to_hash(c.phash)
        if any(h - imagehash.hex_to_hash(u.phash) < 12 for u in unique):
            c.rejected = "duplicate scene"
            continue
        unique.append(c)
    chosen = _best_pair(unique[:10]) if n == 2 else unique[:n]
    return chosen, cands


def gather(media: dict, workdir: Path, total_eps: int) -> list[Candidate]:
    workdir.mkdir(parents=True, exist_ok=True)
    cands = collect_local(media, workdir / "local", total_eps)
    cands += collect_thumbnails(media, workdir / "thumbnails")
    return cands


def has_enough_thumbnails(media: dict) -> bool:
    return len({e.get("thumbnail") for e in media.get("streamingEpisodes") or [] if e.get("thumbnail")}) \
        >= config.MIN_CANDIDATES or _video_dir_for(media) is not None


def save_report(chosen: list[Candidate], cands: list[Candidate], path: Path) -> None:
    path.write_text(json.dumps({
        "selected": [c.to_dict() for c in chosen],
        "all_candidates": [c.to_dict() for c in sorted(cands, key=lambda c: -c.score)],
    }, indent=2))


def copy_originals(chosen: list[Candidate], dest: Path) -> list[str]:
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for i, c in enumerate(chosen, 1):
        p = dest / f"selected_{i}_{Path(c.path).name}"
        shutil.copy2(c.path, p)
        out.append(str(p))
    return out
