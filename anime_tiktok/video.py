"""Turns a project's finished cards into a vertical video for YouTube Shorts.

Each 1080x1440 card sits on a blurred copy of itself in a 1080x1920 frame, with
the topic above it and a slide between cards. If there is an audio file in
assets/music/ (use only tracks you have the rights to), it is used as the
soundtrack; otherwise music.py composes an original one. Needs ffmpeg.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import config, drive, music as music_mod

W, H = 1080, 1920
CARD_Y = 260            # leaves room for the topic above and Shorts' buttons below
SECONDS_PER_CARD = 4.0  # time each card is on screen, including its slide in
NEWS_SECONDS = 5.5      # news slides have more to read
SLIDE = 0.4
FPS = 30
MUSIC_DIR = config.ASSETS / "music"
MUSIC_TYPES = {".mp3", ".m4a", ".wav", ".ogg", ".flac"}


def _frame(card_path: Path, heading: str, out: Path) -> None:
    card = Image.open(card_path).convert("RGB")
    if card.size == (W, H):      # news slides are already full height and carry their own headline
        card.save(out)
        return
    if card.size != (config.CANVAS_W, config.CANVAS_H):
        card = card.resize((config.CANVAS_W, config.CANVAS_H), Image.LANCZOS)
    scale = H / card.height
    bg = card.resize((round(card.width * scale), H))
    left = (bg.width - W) // 2
    bg = bg.crop((left, 0, left + W, H)).filter(ImageFilter.GaussianBlur(40))
    bg = ImageEnhance.Brightness(bg).enhance(0.45)
    bg.paste(card, (0, CARD_Y))
    size = 96
    font = ImageFont.truetype(str(config.TITLE_FONT), size)
    while font.getlength(heading) > W - 120 and size > 40:
        size -= 2
        font = ImageFont.truetype(str(config.TITLE_FONT), size)
    ImageDraw.Draw(bg).text((W / 2, CARD_Y / 2 + 10), heading, font=font, fill="white",
                            anchor="mm", stroke_width=6, stroke_fill="black")
    bg.save(out)


def find_music() -> Path | None:
    if not MUSIC_DIR.is_dir():
        return None
    tracks = sorted(p for p in MUSIC_DIR.iterdir() if p.suffix.lower() in MUSIC_TYPES)
    return tracks[0] if tracks else None


def youtube_text(caption: str) -> str:
    """The TikTok caption with TikTok-only hashtags dropped and #shorts added."""
    body, _, tags = caption.strip().rpartition("\n\n")
    kept = [t for t in tags.split() if "tiktok" not in t and not t.endswith("tok") and t != "#fyp"]
    return body + "\n\n" + " ".join(["#shorts"] + kept)


def build(project: str, heading: str | None = None) -> Path:
    """Writes short.mp4 and youtube.txt (the description) into
    <Ready to Post>/<project>/ and returns the video path."""
    folder = drive.STAGING_ROOT / "Ready to Post" / project
    # the opening (00) and closing (99) slides are for swiping; the video has its own heading
    cards = [c for c in sorted(folder.glob("[0-9][0-9]_*.jpg")) if c.name[:2] not in ("00", "99")]
    record = drive.STAGING_ROOT / "Anime Information" / project / "project.json"
    saved = json.loads(record.read_text()) if record.exists() else {}
    news = saved.get("news") or saved.get("feature")
    if news:                     # the headline slide is part of the story
        cards = [c for c in sorted(folder.glob("[0-9][0-9]_*.jpg")) if c.name[:2] != "99"]
    if not cards:
        raise RuntimeError(f"No finished cards in {folder}")
    if not heading and record.exists():
        heading = json.loads(record.read_text()).get("topic")
    heading = (heading or re.sub(r" \(\d+\)$", "", project.split(" - ", 1)[-1])).upper()
    out = render(cards, heading, folder / "short.mp4", project, NEWS_SECONDS if news else SECONDS_PER_CARD)
    (folder / "youtube.txt").write_text(youtube_text((folder / "caption.txt").read_text()))
    return out


def render(cards: list[Path], heading: str, out: Path, seed: str, seconds: float = SECONDS_PER_CARD) -> Path:
    step = seconds - SLIDE
    total = step * len(cards) + SLIDE
    music = find_music()

    with tempfile.TemporaryDirectory() as tmp:
        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        for i, card in enumerate(cards):
            frame = Path(tmp) / f"{i:02d}.png"
            _frame(card, heading, frame)
            cmd += ["-loop", "1", "-framerate", str(FPS), "-t", str(seconds), "-i", str(frame)]
        if music:
            cmd += ["-stream_loop", "-1", "-i", str(music)]
        else:
            cmd += ["-i", str(music_mod.write(Path(tmp) / "music.wav", total, seed))]
        parts, last = [], "0:v"
        for i in range(1, len(cards)):
            parts.append(f"[{last}][{i}:v]xfade=transition=slideleft:duration={SLIDE}:offset={step * i:.2f}[v{i}]")
            last = f"v{i}"
        parts.append(f"[{last}]format=yuv420p[v]")
        # YouTube's playback level, then a fade so the end isn't abrupt
        parts.append(f"[{len(cards)}:a]atrim=0:{total:.2f},loudnorm=I=-14:TP=-1.5:LRA=11,"
                     f"afade=t=out:st={total - 1:.2f}:d=1[a]")
        cmd += ["-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
                "-r", str(FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True)
    return out
