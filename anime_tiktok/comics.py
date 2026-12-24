"""Slides for manga, manhwa and manhua.

Images are the official cover and banner art that AniList publishes for the exact
entry. Nothing is taken from reading sites, paid chapters or fan art."""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from . import anilist, compose, config, drive, http, info as info_mod, media as media_mod, screenshots

PERMISSION = ("Official cover or banner art of this series, as published on its AniList page. Copyright belongs to "
              "the author and publisher; no reuse licence is granted. Used to recommend the series (fair use "
              "assumption - review before monetised use).")
MIN_CHAPTERS = 10
TOP_TARGET, BOTTOM_TARGET = 0.42, 0.66     # where a face should sit so the title never covers it


def script_matches(m: dict) -> bool:
    """A second check on the media type: the original title must be written in that country's script."""
    native = (m.get("title") or {}).get("native") or ""
    hangul, kana = re.search(r"[\uac00-\ud7a3]", native), re.search(r"[\u3040-\u30ff]", native)
    kind = media_mod.of(m).key
    if kind == "manhwa":
        return bool(hangul) or not re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", native)
    return not hangul and not (kind == "manhua" and kana)


def usable(m: dict) -> bool:
    cover = (m.get("coverImage") or {}).get("extraLarge") or ""
    return (not m.get("isAdult") and m.get("format") == "MANGA" and "Ecchi" not in (m.get("genres") or [])
            and m["status"] in ("FINISHED", "RELEASING", "HIATUS") and not info_mod.is_sequel(m)
            and ((m.get("chapters") or 0) >= MIN_CHAPTERS or (m["status"] != "FINISHED" and not m.get("chapters")))
            and script_matches(m) and bool(m["title"].get("english"))      # otherwise viewers can't find it
            and bool(cover) and "default" not in cover and bool((m.get("startDate") or {}).get("year")))


def latest_chapter(progress: list[int], agree: int = 3, ahead: int = 3) -> int | None:
    """The newest chapter that several up-to-date readers agree on. Numbers above it that only a stray reader or
    two logged are typos or jokes; if many are ahead, the readers who agree are simply not caught up."""
    counts = Counter(p for p in progress if p > 0)
    above = 0
    for chapter in sorted(counts, reverse=True):
        if counts[chapter] >= agree:
            return chapter
        above += counts[chapter]
        if above > ahead:
            return None
    return None


def current_chapters(m: dict) -> int | None:
    """Chapters out so far for a comic that is still running. AniList leaves its own count empty until a series ends."""
    if m["status"] == "FINISHED" or m.get("chapters"):
        return m.get("chapters")
    if "chapters_now" not in m:
        found = [latest_chapter(p) for p in anilist.reader_progress(m["id"]).values()]
        m["chapters_now"] = max((n for n in found if n), default=None)
    return m["chapters_now"]


def _load(url: str | None, dest: Path, kind: str) -> screenshots.Candidate | None:
    if not url:
        return None
    try:
        http.download(url, dest)
        c = screenshots.analyse(screenshots.Candidate(str(dest), kind, url, None, None, permission=PERMISSION))
    except Exception:
        return None
    m = c.metrics
    c.score = screenshots.score(c, 1)
    if m["contrast"] < 18 or m["brightness"] < 22 or m["dark_fraction"] > 0.8:
        c.rejected = "too dark or flat"
    elif kind == "official_cover" and c.width < 400:
        c.rejected = "resolution too low"
    elif kind == "official_banner" and (c.height < 300 or c.width < c.height * 1.6):
        c.rejected = "resolution too low"
    return c


def _half(c: screenshots.Candidate, target: float) -> tuple[Image.Image, float]:
    """A 1080x720 crop and how well its faces stay clear of the title (0 best)."""
    img = Image.open(c.path).convert("RGB").crop(c.metrics["content_box"])
    w, h = img.size
    if w / h > compose.TARGET_RATIO:
        box = compose.smart_crop_box(img, c.faces)
    else:
        ch = round(w / compose.TARGET_RATIO)
        if c.faces:
            _, y, _, fh = max(c.faces, key=lambda f: f[2] * f[3])
            y0 = y + fh / 2 - ch * target
        else:                                   # busiest band, leaning to the upper part of a cover
            rows = compose._saliency_x(np.asarray(img).transpose(1, 0, 2).copy())
            s = np.convolve(rows, np.ones(ch), "valid")
            pos = np.arange(len(s)) / max(len(s) - 1, 1)
            y0 = int(np.argmax(s / (s.max() + 1e-6) - 0.25 * np.abs(pos - 0.3)))
        y0 = int(np.clip(y0, 0, h - ch))
        box = (0, y0, w, y0 + ch)
    cost = 0.0
    for x, y, fw, fh in c.faces:
        eye = (y + 0.35 * fh - box[1]) / (box[3] - box[1])
        if box[0] <= x + fw / 2 <= box[2] and 0 <= eye <= 1:
            cost = max(cost, eye - 0.76 if target < 0.5 else 0.36 - eye)
    return compose.fit_box(img, box), max(cost, 0.0)


def make_slide(media: dict, info, out: Path, orig_dir: Path, info_line: str) -> list[dict] | None:
    """Renders the slide. Returns the sources used, or None if the art isn't good enough."""
    cover = _load(media["coverImage"].get("extraLarge"), orig_dir / "cover.jpg", "official_cover")
    banner = _load(media.get("bannerImage"), orig_dir / "banner.jpg", "official_banner")
    if not cover or cover.rejected:
        shutil.rmtree(orig_dir, ignore_errors=True)
        return None
    used = [cover]
    if banner and not banner.rejected:
        used.append(banner)
        (a, ca), (b, cb) = _half(banner, TOP_TARGET), _half(cover, BOTTOM_TARGET)
        (c, cc), (d, cd) = _half(cover, TOP_TARGET), _half(banner, BOTTOM_TARGET)
        top, bottom = (a, b) if ca + cb <= cc + cd + 0.02 else (c, d)
        compose.render_halves(top, bottom, info.display_title, info_line, out)
    else:
        img = Image.open(cover.path).convert("RGB").crop(cover.metrics["content_box"])
        compose.render_full(img, cover.faces, info.display_title, info_line, out)
    return [{"file": Path(c.path).name, "source_url": c.source_url, "source_type": c.source,
             "permission": c.permission, "score": c.score} for c in used]


def write_sources(info, selected: list[dict], orig_dir: Path) -> None:
    (orig_dir / "sources.json").write_text(json.dumps(
        {"title": info.display_title, "media": info.media, "anilist_id": info.anilist_id,
         "official_pages": info.official_links, "selected": selected}, indent=2, ensure_ascii=False))
