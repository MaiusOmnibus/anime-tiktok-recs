"""Renders the 1080x1440 recommendation image.

Layout: two screenshots stacked, each exactly 1080x720 (50%), no borders or
gaps. Title centred horizontally on the seam, episode count + genre below it.
White bold uppercase sans-serif, black outline, soft drop shadow.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config

W, H, HALF = config.CANVAS_W, config.CANVAS_H, config.HALF_H
TARGET_RATIO = W / HALF  # 1.5


# --------------------------------------------------------------------------- crop

def _saliency_x(rgb: np.ndarray) -> np.ndarray:
    """Column-wise visual interest (gradient energy + colour), used when no
    character faces are detected."""
    small = cv2.resize(rgb, (320, int(320 * rgb.shape[0] / rgb.shape[1])))
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    grad = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV).astype(np.float32)
    energy = grad / (grad.mean() + 1e-6) + hsv[..., 1] / 255.0
    col = energy.sum(axis=0)
    col = cv2.GaussianBlur(col.reshape(1, -1), (0, 0), 6).ravel()
    return cv2.resize(col.reshape(1, -1), (rgb.shape[1], 1)).ravel()


def smart_crop_box(img: Image.Image, faces: list[list[int]]) -> tuple[int, int, int, int]:
    """Largest 3:2 window that keeps detected characters (or the most
    visually busy region) inside the frame. Never stretches."""
    w, h = img.size
    if w / h > TARGET_RATIO:          # too wide -> choose horizontal window
        cw, ch = int(round(h * TARGET_RATIO)), h
        if faces:
            weights = np.zeros(w)
            for x, y, fw, fh in faces:
                # pad faces so hair / bodies are kept too
                x0, x1 = max(0, int(x - fw * 0.6)), min(w, int(x + fw * 1.6))
                weights[x0:x1] += fw * fh
        else:
            weights = _saliency_x(np.asarray(img.convert("RGB")))
        csum = np.concatenate([[0], np.cumsum(weights)])
        window = csum[cw:] - csum[:-cw]
        # prefer centred crops slightly when scores are close
        centre_bias = 1 - 0.15 * np.abs(np.arange(len(window)) - (w - cw) / 2) / max((w - cw) / 2, 1)
        x0 = int(np.argmax(window * centre_bias))
        return x0, 0, x0 + cw, ch
    # too tall -> choose vertical window, keep faces, else upper-centre
    cw, ch = w, int(round(w / TARGET_RATIO))
    if faces:
        cy = np.mean([y + fh / 2 for _, y, _, fh in faces])
        y0 = int(np.clip(cy - ch * 0.45, 0, h - ch))
    else:
        y0 = int((h - ch) * 0.4)
    return 0, y0, cw, y0 + ch


def fit_box(img: Image.Image, box, size: tuple[int, int] = (W, HALF)) -> Image.Image:
    crop = img.crop(box)
    small = crop.width < size[0]
    crop = crop.resize(size, Image.LANCZOS)
    return crop.filter(ImageFilter.UnsharpMask(radius=1.4, percent=55, threshold=2)) if small else crop


def fit_half(path: str, faces: list[list[int]], content_box: list[int] | None = None) -> Image.Image:
    img = Image.open(path).convert("RGB")
    if content_box:
        img = img.crop(content_box)   # drop black pillar/letterbox bars
    box = smart_crop_box(img, faces)
    return fit_box(img, box)   # upscaled with Lanczos + gentle unsharp mask when small


# --------------------------------------------------------------------------- text

def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size)


def _splits(words: list[str], n: int):
    """All ways to split words into n consecutive non-empty lines."""
    if n == 1:
        yield [" ".join(words)]
        return
    for i in range(1, len(words) - n + 2):
        for rest in _splits(words[i:], n - 1):
            yield [" ".join(words[:i])] + rest


def _fit_title(text: str, max_w: int, max_size: int = 138):
    """Returns (lines, font). Long titles first shrink, then wrap onto 2 or 3
    balanced lines - whichever keeps the text largest and readable."""
    words = text.split()
    min_ok = {1: 84, 2: 72, 3: 0}
    best = None
    for n in (1, 2, 3):
        if n > len(words):
            break
        for lines in _splits(words, n):
            lo, hi = 24, {1: max_size, 2: min(max_size, 118), 3: 88}[n]
            while lo < hi:                       # largest size that fits
                mid = (lo + hi + 1) // 2
                f = _font(config.TITLE_FONT, mid)
                if max(f.getlength(l) for l in lines) + mid * 0.16 <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            if best is None or lo > best[1] or (n == best[2] and lo == best[1]):
                if best is None or best[2] == n or lo >= min_ok[best[2]] or best[1] < min_ok[best[2]]:
                    best = (lines, lo, n)
        if best and best[1] >= min_ok[n] and best[2] == n:
            break
    lines, size, _ = best
    return lines, _font(config.TITLE_FONT, size)


def _draw_text_block(canvas: Image.Image, lines: list[tuple[str, ImageFont.FreeTypeFont]], center_y: int,
                     first_line_center: bool = True, gap: int = 10) -> None:
    """Draws centred lines; the first line's vertical centre sits on center_y."""
    metrics = []
    for text, f in lines:
        bbox = f.getbbox(text, stroke_width=0)
        metrics.append((text, f, bbox[3] - bbox[1], bbox[1]))
    y = center_y - metrics[0][2] / 2 if first_line_center else center_y
    positions = []
    for text, f, hgt, top in metrics:
        positions.append((text, f, y - top))
        y += hgt + gap

    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for text, f, ty in positions:
        sw = max(3, round(f.size * 0.075))
        x = (W - f.getlength(text)) / 2
        sd.text((x + f.size * 0.04, ty + f.size * 0.05), text, font=f, fill=(0, 0, 0, 150),
                stroke_width=sw, stroke_fill=(0, 0, 0, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=7))
    canvas.alpha_composite(shadow)

    d = ImageDraw.Draw(canvas)
    for text, f, ty in positions:
        sw = max(3, round(f.size * 0.075))
        x = (W - f.getlength(text)) / 2
        d.text((x, ty), text, font=f, fill=(255, 255, 255, 255), stroke_width=sw, stroke_fill=(0, 0, 0, 255))


def render(top_path: str, top_faces, bottom_path: str, bottom_faces, title: str, info_line: str,
           out_path: Path, top_box=None, bottom_box=None) -> Path:
    return render_halves(fit_half(top_path, top_faces, top_box), fit_half(bottom_path, bottom_faces, bottom_box),
                         title, info_line, out_path)


def render_halves(top: Image.Image, bottom: Image.Image, title: str, info_line: str, out_path: Path) -> Path:
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    canvas.paste(top, (0, 0))
    canvas.paste(bottom, (0, HALF))
    return _finish(canvas, title, info_line, out_path)


def render_full(img: Image.Image, faces, title: str, info_line: str, out_path: Path) -> Path:
    """One upright picture over the whole slide, for comics that only have a cover."""
    w, h = img.size
    if w / h > W / H:
        cw = round(h * W / H)
        cx = np.mean([x + fw / 2 for x, _, fw, _ in faces]) if faces else w / 2
        x0 = int(np.clip(cx - cw / 2, 0, w - cw))
        box = (x0, 0, x0 + cw, h)
    else:
        ch = round(w * H / W)
        y0 = int((h - ch) * 0.3)
        if faces:                                # keep the main face out of the title band
            _, y, _, fh = max(faces, key=lambda f: f[2] * f[3])
            y0 = int(np.clip(y + fh / 2 - ch * (0.26 if y + fh / 2 < h * 0.55 else 0.8), 0, h - ch))
        box = (0, y0, w, y0 + ch)
    return _finish(fit_box(img, box, (W, H)).convert("RGBA"), title, info_line, out_path)


def _finish(canvas: Image.Image, title: str, info_line: str, out_path: Path) -> Path:
    title_lines, tf = _fit_title(title.upper(), max_w=W - 90)
    info_size = 58
    info_f = _font(config.INFO_FONT, info_size)
    while info_f.getlength(info_line.upper()) > W - 120 and info_size > 30:
        info_size -= 2
        info_f = _font(config.INFO_FONT, info_size)
    lines = [(t, tf) for t in title_lines] + [(info_line.upper(), info_f)]
    gap = max(14, int(tf.size * 0.17))
    if len(title_lines) == 1:
        _draw_text_block(canvas, lines, HALF, first_line_center=True, gap=gap)
    else:
        # centre the title lines around the seam
        cap_h = tf.getbbox("A")[3] - tf.getbbox("A")[1]
        hgt = cap_h * len(title_lines) + gap * (len(title_lines) - 1)
        _draw_text_block(canvas, lines, int(HALF - hgt / 2), first_line_center=False, gap=gap)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


def _dark(img: Image.Image, keep: float) -> Image.Image:
    return Image.blend(Image.new("RGB", img.size, (8, 8, 12)), img, keep)


CLEAR = 460        # the top of a card, above its title


def opening_base(slides: list[Path], style: str = "strips") -> Image.Image:
    """The picture behind the opening title: a strip from each slide, or large pieces of two ("duo") or four ("mosaic")."""
    n = len(slides)
    canvas = Image.new("RGB", (W, H))
    across = {"duo": 1, "mosaic": 2}.get(style, 0)
    if n < across * 2:
        across = 0
    cw = W // across if across else W
    for i, p in enumerate(slides[:across * 2]):
        img = Image.open(p).convert("RGB")
        w = round(cw * CLEAR / HALF)
        x = max(range(0, W - w + 1, 30), key=lambda x: _detail(img.crop((x, 0, x + w, CLEAR))))
        canvas.paste(img.crop((x, 0, x + w, CLEAR)).resize((cw, HALF), Image.LANCZOS), (i % across * cw, i // across * HALF))
    for i, p in enumerate(slides if not across else []):
        y0, y1 = H * i // n, H * (i + 1) // n
        img = Image.open(p).convert("RGB")
        # the title sits on the middle of a slide, so take the strip from the clear part above or below it
        best = max(range(40, 260, 10), key=lambda y: _detail(img.crop((0, y, W, y + y1 - y0))))
        canvas.paste(img.crop((0, best, W, best + y1 - y0)), (0, y0))
    dark = np.asarray(canvas, dtype=np.float32)
    # darkest behind the title in the middle, clearer towards the top and bottom edges
    dist = np.abs(np.linspace(-1, 1, H))[:, None, None]
    return Image.fromarray((dark * (0.34 + 0.52 * dist ** 1.5)).astype(np.uint8))


def _detail(img: Image.Image) -> float:
    g = np.asarray(img.convert("L").resize((270, 72)), dtype=np.float32)
    return float(np.abs(np.diff(g, axis=1)).mean() + np.abs(np.diff(g, axis=0)).mean())


def _big_text(canvas: Image.Image, title: str, sub: str, out_path: Path) -> Path:
    canvas = canvas.convert("RGBA")
    lines, tf = _fit_title(title.upper(), max_w=W - 110, max_size=150)
    sf = _font(config.INFO_FONT, 56)
    gap = max(18, int(tf.size * 0.2))
    cap = tf.getbbox("A")[3] - tf.getbbox("A")[1]
    total = cap * len(lines) + gap * len(lines) + 56
    _draw_text_block(canvas, [(t, tf) for t in lines] + [(sub.upper(), sf)], int((H - total) / 2),
                     first_line_center=False, gap=gap)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


def opening_slide(base: Image.Image, title: str, count: int, out_path: Path) -> Path:
    return _big_text(base, title, f"Swipe for all {count}", out_path)


def closing_slide(slide: Path, question: str, out_path: Path) -> Path:
    img = Image.open(slide).convert("RGB").filter(ImageFilter.GaussianBlur(26))
    return _big_text(_dark(img, 0.5), question, "Comment below • Save this post", out_path)


def reference_template(out_path: Path) -> Path:
    """A blank layout guide for the Reference Templates folder."""
    canvas = Image.new("RGBA", (W, H), (40, 40, 48, 255))
    d = ImageDraw.Draw(canvas)
    d.rectangle([0, 0, W - 1, HALF - 1], fill=(70, 90, 120, 255))
    d.rectangle([0, HALF, W - 1, H - 1], fill=(110, 80, 100, 255))
    f = _font(config.INFO_FONT, 44)
    d.text((40, 40), "SCREENSHOT 1  -  1080 x 720 (50%)", font=f, fill=(255, 255, 255, 200))
    d.text((40, HALF + 600), "SCREENSHOT 2  -  1080 x 720 (50%)", font=f, fill=(255, 255, 255, 200))
    _draw_text_block(canvas, [("ANIME TITLE", _font(config.TITLE_FONT, 138)),
                              ("12 EPISODES • GENRE", _font(config.INFO_FONT, 62))], HALF, gap=22)
    canvas.convert("RGB").save(out_path, "PNG")
    return out_path
