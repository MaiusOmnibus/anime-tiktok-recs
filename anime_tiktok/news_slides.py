"""News slides, 1080x1920. Same lettering as the recommendation cards (compose.py), with room for a few sentences.

Everything readable stays inside the area TikTok and Shorts leave free: below the top bar, above the caption, and
left of the button column."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import compose, config

W, H = 1080, 1920
LEFT, RIGHT, TOP, BOTTOM = 80, 940, 130, 1540
MID, WIDE = (LEFT + RIGHT) // 2, RIGHT - LEFT
SUN, INK, WHITE, SOFT = (255, 210, 31), (22, 19, 12), (255, 255, 255), (226, 221, 208)
BODY = config.ASSETS / "fonts" / "Inter-SemiBold.ttf"


def _big(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(config.TITLE_FONT), size)


def _body(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(BODY), size)


def _greedy(words: list[str], font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines, line = [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if font.getlength(trial) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line] if line else lines


def wrap(text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """Lines of about equal length. "Season 4" and "April 3," never split."""
    words = [w.replace("\0", " ") for w in re.sub(r"(?i)\b(season|part|cour|january|february|march|april|may|june|july|august|"
             r"september|october|november|december) (?=\d)", lambda m: m[1] + "\0", text).split(" ") if w]
    best = _greedy(words, font, width)
    lo, hi = max(font.getlength(w) for w in words), width
    while hi - lo > 6:                 # the narrowest column that needs no extra line
        mid = (lo + hi) / 2
        trial = _greedy(words, font, mid)
        if len(trial) == len(best):
            best, hi = trial, mid
        else:
            lo = mid
    return best


def fit(text: str, make, width: int, height: int, sizes: range, lead: float) -> tuple[list[str], ImageFont.FreeTypeFont, int]:
    """The largest size at which the text fits the box: (lines, font, line height)."""
    for size in sizes:
        f = make(size)
        lines = wrap(text, f, width)
        step = round(size * lead)
        if len(lines) * step <= height and max(f.getlength(l) for l in lines) <= width:
            return lines, f, step
    raise ValueError(f"Too much text for its space: {text[:60]!r}")


def _cover_fit(img: Image.Image, size: tuple[int, int], focus: float = 0.35) -> Image.Image:
    w, h = size
    k = max(w / img.width, h / img.height)
    img = img.resize((max(w, round(img.width * k)), max(h, round(img.height * k))), Image.LANCZOS)
    x, y = (img.width - w) // 2, round((img.height - h) * focus)
    return img.crop((x, y, x + w, y + h))


def backdrop(art: Image.Image | None) -> Image.Image:
    if art is None:                  # industry news without a series: the dashboard's dotted print look
        base = Image.new("RGB", (W, H), INK)
        d = ImageDraw.Draw(base)
        for y in range(0, H, 36):
            for x in range(0, W, 36):
                d.ellipse([x, y, x + 6, y + 6], fill=(58, 51, 30))
        return base
    bg = _cover_fit(art, (W // 4, H // 4)).filter(ImageFilter.GaussianBlur(14)).resize((W, H), Image.BICUBIC)
    return ImageEnhance.Brightness(bg).enhance(0.34)


def _shade(canvas: Image.Image, start: int, full: int, dark: float = 0.94) -> Image.Image:
    """Darkens from `start` down to `full`, so text below reads on any art."""
    y = np.clip((np.arange(H) - start) / max(full - start, 1), 0, 1)[:, None, None]
    a = np.asarray(canvas, dtype=np.float32)
    return Image.fromarray((a * (1 - y * dark) + np.array(INK, dtype=np.float32) * y * dark).astype(np.uint8))


def _card(canvas: Image.Image, art: Image.Image, box: tuple[int, int, int, int]) -> None:
    """The art itself, whole and sharp, as large as the box allows."""
    x0, y0, x1, y1 = box
    k = min((x1 - x0) / art.width, (y1 - y0) / art.height)
    img = art.resize((round(art.width * k), round(art.height * k)), Image.LANCZOS)
    if k > 1:
        img = img.filter(ImageFilter.UnsharpMask(radius=1.4, percent=55, threshold=2))
    x, y = (x0 + x1 - img.width) // 2, y1 - img.height
    shadow = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(shadow).rectangle([x - 6, y + 4, x + img.width + 6, y + img.height + 16], fill=190)
    canvas.paste(Image.new("RGB", canvas.size, (0, 0, 0)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(18)))
    canvas.paste(Image.new("RGB", (img.width + 12, img.height + 12), WHITE), (x - 6, y - 6))
    canvas.paste(img, (x, y))


def _chip(canvas: Image.Image, text: str, y: int, x: int | None = None, accent=SUN, ink=INK) -> int:
    """A yellow label. Returns the y just below it."""
    f = _big(46)
    w = f.getlength(text.upper()) + 52
    x = MID - w / 2 if x is None else x
    d = ImageDraw.Draw(canvas)
    d.rectangle([x, y, x + w, y + 74], fill=accent)
    d.text((x + w / 2, y + 37), text.upper(), font=f, fill=ink, anchor="mm")
    return y + 74


def _headline(canvas: Image.Image, text: str, y: int, height: int, top: int = 104, low: int = 50) -> int:
    lines, f, step = fit(text.upper(), _big, WIDE, height, range(top, low, -2), 1.22)
    d = ImageDraw.Draw(canvas)
    for l in lines:
        d.text((MID, y + step / 2), l, font=f, fill=WHITE, anchor="mm", stroke_width=max(3, round(f.size * 0.06)),
               stroke_fill=(0, 0, 0))
        y += step
    return y


def _para(canvas: Image.Image, text: str, y: int, height: int, top: int = 44, low: int = 30, fill=SOFT) -> int:
    lines, f, step = fit(text, _body, WIDE, height, range(top, low, -1), 1.36)
    d = ImageDraw.Draw(canvas)
    for l in lines:
        d.text((MID, y + step / 2), l, font=f, fill=fill, anchor="mm")
        y += step
    return y


def _save(canvas: Image.Image, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, "PNG", optimize=True)
    return out


def headline_slide(art: Image.Image | None, chip: str, headline: str, sub: str, source: str, out: Path) -> Path:
    c = backdrop(art)
    if art is not None:
        _card(c, art, (LEFT, TOP, RIGHT, 1000))
    y = _chip(c, chip, 985 if art is not None else 560)
    y = _headline(c, headline, y + 22, 330)
    if sub:
        ImageDraw.Draw(c).text((MID, y + 44), sub, font=_fit_line(sub, 46), fill=SUN, anchor="mm")
    _source(c, source)
    return _save(c, out)


def _fit_line(text: str, size: int, width: int = WIDE) -> ImageFont.FreeTypeFont:
    f = _body(size)
    while f.getlength(text) > width and size > 22:
        size -= 1
        f = _body(size)
    return f


def _source(c: Image.Image, text: str) -> None:
    ImageDraw.Draw(c).text((MID, BOTTOM - 18), text, font=_fit_line(text, 34), fill=SOFT, anchor="mm")


def facts_slide(art: Image.Image | None, title: str, points: list[str], source: str, out: Path) -> Path:
    """What is known, one point per line."""
    c = backdrop(art)
    y = TOP + 20
    if art is not None and art.width > art.height:
        _card(c, art, (LEFT, y, RIGHT, y + 520))
        y += 570
    elif art is not None:
        _card(c, art, (LEFT, y, RIGHT, y + 640))
        y += 690
    y = _headline(c, title, y, 130, top=84) + 14
    room = BOTTOM - 70 - y
    size = 44
    while True:                      # one size for all points
        f, gap = _body(size), round(size * 0.62)
        blocks = [wrap(p, f, WIDE - 46) for p in points]
        tall = sum(len(b) for b in blocks) * round(size * 1.34) + gap * (len(blocks) - 1)
        if tall <= room or size <= 28:
            break
        size -= 1
    if tall > room:
        raise ValueError("Too much text for the facts slide")
    d = ImageDraw.Draw(c)
    y += min(40, (room - tall) // 2)
    for b in blocks:
        d.rectangle([LEFT, y + size * 0.42, LEFT + 18, y + size * 0.42 + 18], fill=SUN)
        for l in b:
            d.text((LEFT + 46, y), l, font=f, fill=WHITE)
            y += round(size * 1.34)
        y += gap
    _source(c, source)
    return _save(c, out)


def story_slide(art: Image.Image | None, chip: str, headline: str, summary: str, when: str, source: str, out: Path) -> Path:
    """One story of a recap, complete on its own."""
    c = backdrop(art)
    top = 480
    if art is not None:
        _card(c, art, (LEFT, TOP, RIGHT, 820))
        top = 805
    y = _chip(c, chip, top)
    y = _headline(c, headline, y + 18, 270, top=84, low=44) + 14
    if when:
        ImageDraw.Draw(c).text((MID, y + 26), when, font=_fit_line(when, 42), fill=SUN, anchor="mm")
        y += 64
    _para(c, summary, y, BOTTOM - 50 - y)
    _source(c, source)
    return _save(c, out)


def cover_slide(arts: list[Image.Image], chip: str, title: str, sub: str, out: Path) -> Path:
    """The opening of a recap: the covers of its stories, then the title."""
    c = Image.new("RGB", (W, H), INK)
    arts = [a for a in arts if a is not None][:6]
    if not arts:
        c = backdrop(None)
    else:
        cols = 2 if len(arts) in (2, 4) else 3 if len(arts) >= 3 else 1
        rows = [arts[i:i + cols] for i in range(0, len(arts), cols)]
        if len(rows) == 2 and len(rows[1]) == 1:
            rows = [arts]
        tall = 1180 // len(rows)
        for r, row in enumerate(rows):
            w = W // len(row)
            for i, a in enumerate(row):
                x = i * w
                c.paste(_cover_fit(a, (W - x if i == len(row) - 1 else w, tall), 0.2), (x, r * tall))
        c = _shade(c, 620, 1120)
    y = _chip(c, chip, 985)
    y = _headline(c, title, y + 22, 340, top=124)
    if sub:
        _para(c, sub, y + 14, 110, fill=SUN)
    return _save(c, out)


def sources_slide(art: Image.Image | None, question: str, sources: list[str], note: str, out: Path) -> Path:
    c = backdrop(art)
    y = _headline(c, question, 360, 420, top=110)
    y = _para(c, "Tell me in the comments", y + 16, 70, fill=SUN) + 90
    d = ImageDraw.Draw(c)
    d.text((MID, y), "SOURCES", font=_big(48), fill=WHITE, anchor="mm")
    y = _para(c, "  •  ".join(sources), y + 44, 300, top=38, low=24)
    _para(c, note, BOTTOM - 130, 120, top=28, low=20)
    return _save(c, out)
