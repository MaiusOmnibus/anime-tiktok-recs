"""Layouts for formats.py, 1080x1920. Built from the news slides' pieces so everything looks like one channel;
each group has its own colour, and the opening and the picture position change from post to post."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from . import news_slides as sl
from .news_slides import BOTTOM, H, INK, LEFT, MID, RIGHT, TOP, W, WHITE, WIDE, _big, _body, _card, _chip, _headline, \
    _para, _save, _source, backdrop, fit



# --------------------------------------------------------------------------- openings and endings

def _slanted(canvas: Image.Image, arts: list[Image.Image], tall: int) -> None:
    """Upright pictures as leaning panels."""
    n, lean = len(arts), 90
    step = (W + lean) / n
    for i, a in enumerate(arts):
        x = round(i * step) - lean
        w = round(step) + lean + 4
        mask = Image.new("L", (w * 2, tall * 2), 0)
        ImageDraw.Draw(mask).polygon([(lean * 2, 0), (w * 2, 0), ((w - lean) * 2, tall * 2), (0, tall * 2)], fill=255)
        canvas.paste(sl._cover_fit(a, (w, tall), 0.15), (x, 0), mask.resize((w, tall), Image.LANCZOS))
        if i:
            ImageDraw.Draw(canvas).line([(x + lean, 0), (x, tall)], fill=INK, width=12)


def opening(arts: list[Image.Image], style: int, chip: str, title: str, hook: str, accent, out: Path) -> Path:
    arts = [a for a in arts if a is not None]
    if not arts:                     # words only: the group's colour fills the slide
        c = Image.new("RGB", (W, H), accent)
        d = ImageDraw.Draw(c)
        for y in range(0, H, 40):
            for x in range(0, W, 40):
                d.ellipse([x, y, x + 9, y + 9], fill=tuple(int(v * 0.86) for v in accent))
        y = _chip(c, chip, 560, accent=INK, ink=WHITE)
        y = _headline(c, title, y + 40, 620, top=170)
        if hook:
            _para(c, hook, y + 24, 160, top=50, fill=INK)
        return _save(c, out)
    elif len(arts) == 1 or style == 1:
        c = backdrop(arts[0])
        _card(c, arts[0], (LEFT, TOP, RIGHT, 1000))
    elif style == 2:
        c = Image.new("RGB", (W, H), INK)
        _slanted(c, arts[:4], 1180)
        c = sl._shade(c, 640, 1120)
    else:
        c = Image.new("RGB", (W, H), INK)
        row = arts[:6] if len(arts) != 5 else arts[:4]
        cols = {1: 1, 2: 2, 3: 3, 4: 2, 6: 3}[len(row)]
        tall = 1180 // (len(row) // cols)
        for i, a in enumerate(row):
            c.paste(sl._cover_fit(a, (W // cols, tall), 0.15), (i % cols * (W // cols), i // cols * tall))
        c = sl._shade(c, 640, 1120)
    y = _chip(c, chip, 985, accent=accent)
    y = _headline(c, title, y + 22, 340, top=124)
    if hook:
        _para(c, hook, y + 14, 110, fill=accent)
    return _save(c, out)


def spoilers(art: Image.Image | None, text: str, accent, out: Path) -> Path:
    c = backdrop(art)
    y = _chip(c, "Spoiler warning", 520, accent=accent)
    y = _headline(c, "This post contains spoilers", y + 30, 300, top=110)
    _para(c, f"Covers: {text}", y + 30, 240, top=46)
    return _save(c, out)


def closing(art: Image.Image | None, question: str, save_for: str, sources: list[str], note: str, accent, out: Path) -> Path:
    c = backdrop(art)
    y = _headline(c, question, 360, 420, top=110)
    y = _para(c, f"Comment below and save this for your {save_for}", y + 16, 130, top=42, fill=accent) + 80
    if sources:
        ImageDraw.Draw(c).text((MID, y), "SOURCES", font=_big(48), fill=WHITE, anchor="mm")
        _para(c, "  •  ".join(sources), y + 44, 260, top=36, low=22)
    _para(c, note, BOTTOM - 170, 165, top=28, low=18)
    return _save(c, out)


# --------------------------------------------------------------------------- one thing per slide

def point(art: Image.Image | None, chip: str, heading: str, text: str, foot: str, accent, flip: bool, out: Path) -> Path:
    c = backdrop(art)
    if flip and art is not None:                 # words first, picture underneath
        y = _chip(c, chip, TOP + 10, accent=accent)
        y = _headline(c, heading, y + 18, 230, top=88, low=44) + 10
        y = _para(c, text, y, 330) + 36
        k = min(WIDE / art.width, (BOTTOM - 70 - y) / art.height)
        _card(c, art, (LEFT, y, RIGHT, y + round(art.height * k)))
    else:
        if art is not None:
            _card(c, art, (LEFT, TOP, RIGHT, 820))
        y = _chip(c, chip, 805 if art is not None else 480, accent=accent)
        y = _headline(c, heading, y + 18, 240, top=88, low=44) + 14
        _para(c, text, y, BOTTOM - 50 - y)
    _source(c, foot)
    return _save(c, out)


def pick(card: Image.Image, chip: str, reason: str, accent, out: Path) -> Path:
    """A finished recommendation card in a full-height frame, with the reason under it."""
    c = backdrop(card)
    tall = 1120
    w = round(card.width * tall / card.height)
    c.paste(card.resize((w, tall), Image.LANCZOS), (MID - w // 2, TOP))
    y = _chip(c, chip, TOP + tall - 14, accent=accent)
    _para(c, reason, y + 16, BOTTOM - y - 16, top=42, low=28, fill=WHITE)
    return _save(c, out)


# --------------------------------------------------------------------------- two sides

def _pair(c: Image.Image, a, b, y0: int, y1: int, accent, size: int = 120) -> None:
    gap = 40
    _card(c, a, (LEFT, y0, MID - gap // 2, y1))
    _card(c, b, (MID + gap // 2, y0, RIGHT, y1))
    wide = MID - gap // 2 - LEFT
    low = min(round(x.height * min(wide / x.width, (y1 - y0) / x.height)) for x in (a, b))
    d, cy, r = ImageDraw.Draw(c), y1 - low // 2, size // 2         # beside the shorter picture
    d.ellipse([MID - r, cy - r, MID + r, cy + r], fill=accent, outline=INK, width=8)
    d.text((MID, cy), "VS", font=_big(round(size * 0.5)), fill=INK, anchor="mm")


def _column(c: Image.Image, text: str, x0: int, x1: int, y: int, height: int, font, sizes, lead, fill) -> int:
    lines, f, step = fit(text, font, x1 - x0, height, sizes, lead)
    d = ImageDraw.Draw(c)
    for line in lines:
        d.text(((x0 + x1) / 2, y + step / 2), line, font=f, fill=fill, anchor="mm")
        y += step
    return y


def versus(a, b, names: tuple[str, str], chip: str, heading: str, texts: tuple[str, str] | None, foot: str, accent, out: Path) -> Path:
    c = backdrop(a)
    y1 = 760 if texts else 900
    _pair(c, a, b, TOP, y1, accent)
    half, gutter = MID, 24
    bottoms = [_column(c, n.upper(), x0, x1, y1 + 22, 130, _big, range(60, 26, -2), 1.2, WHITE)
               for n, x0, x1 in zip(names, (LEFT, half + gutter), (half - gutter, RIGHT))]
    y = _chip(c, chip, max(bottoms) + 26, accent=accent)
    if not texts:
        _headline(c, heading, y + 24, BOTTOM - y - 90, top=112)
    else:
        y = _headline(c, heading, y + 16, 110, top=74, low=36) + 18
        ImageDraw.Draw(c).line([(MID, y + 6), (MID, BOTTOM - 80)], fill=accent, width=4)
        for t, x0, x1 in zip(texts, (LEFT, half + gutter), (half - gutter, RIGHT)):
            _column(c, t, x0, x1, y, BOTTOM - 70 - y, _body, range(38, 23, -1), 1.32, WHITE)
    _source(c, foot)
    return _save(c, out)
