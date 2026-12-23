"""Composes an original, royalty-free backing track in code (no samples).

A mellow lo-fi groove: electric-piano chords, bass, a plucked melody and drums.
The seed picks the key, tempo, chords and melody, so every video sounds a bit
different, and the same project always gets the same track.
"""
from __future__ import annotations

import wave
import zlib
from pathlib import Path

import numpy as np

SR = 44100
# Chords as (semitones above the key, chord tones); all stay in the major key.
MAJ7, MIN7, DOM7 = (0, 4, 7, 11), (0, 3, 7, 10), (0, 4, 7, 10)
PROGRESSIONS = [
    [(5, MAJ7), (7, DOM7), (4, MIN7), (9, MIN7)],   # IV V iii vi, common in anime songs
    [(5, MAJ7), (4, MIN7), (2, MIN7), (0, MAJ7)],
    [(9, MIN7), (5, MAJ7), (0, MAJ7), (7, DOM7)],
    [(2, MIN7), (7, DOM7), (0, MAJ7), (9, MIN7)],
]
PENTATONIC = [0, 2, 4, 7, 9, 12, 14, 16]


def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * SR)) / SR


def _edges(x: np.ndarray, attack: float = 0.005, release: float = 0.03) -> np.ndarray:
    """Short fades so notes never click."""
    a, r = int(attack * SR), min(int(release * SR), len(x))
    x[:a] *= np.linspace(0, 1, a)
    x[-r:] *= np.linspace(1, 0, r)
    return x


def _keys(midi: float, dur: float) -> np.ndarray:
    t, f = _t(dur), _hz(midi)
    x = np.sin(2 * np.pi * f * t + 1.1 * np.exp(-t * 4) * np.sin(2 * np.pi * 2 * f * t))
    return _edges(x * np.exp(-t * 1.1), 0.012, 0.12)


def _pluck(midi: float, dur: float) -> np.ndarray:
    t, f = _t(dur), _hz(midi)
    x = np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t) * np.exp(-t * 9)
    return _edges(x * np.exp(-t * 5), 0.004, 0.05)


def _bass(midi: float, dur: float) -> np.ndarray:
    t, f = _t(dur), _hz(midi)
    x = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) + 0.1 * np.sin(6 * np.pi * f * t)
    return _edges(x * np.exp(-t * 0.9), 0.008, 0.06)


def _kick() -> np.ndarray:
    t = _t(0.28)
    return _edges(np.sin(2 * np.pi * (48 * t + 5.5 * (1 - np.exp(-t * 28)))) * np.exp(-t * 13), 0.002)


def _snare(rng) -> np.ndarray:
    t = _t(0.2)
    noise = np.diff(rng.standard_normal(len(t) + 1)) * 0.5
    return _edges(noise * np.exp(-t * 24) + 0.5 * np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30), 0.001)


def _hat(rng) -> np.ndarray:
    t = _t(0.06)
    return _edges(np.diff(rng.standard_normal(len(t) + 2), 2) * 0.3 * np.exp(-t * 75), 0.001)


def compose(seconds: float, seed: int) -> np.ndarray:
    """Stereo float track, shape (samples, 2), peaks below 1."""
    rng = np.random.default_rng(seed)
    bpm = int(rng.integers(82, 97))
    key = 57 + int(rng.integers(0, 8))          # A3 to E4
    chords = PROGRESSIONS[rng.integers(len(PROGRESSIONS))]
    beat = 60 / bpm
    bar = 4 * beat
    n = int(seconds * SR)
    buf = {k: np.zeros((n + 3 * SR, 2)) for k in ("keys", "melody", "bass", "drums")}

    def add(track: str, x: np.ndarray, at: float, gain: float, pan: float = 0.0) -> None:
        i = int(at * SR)
        if i >= n:
            return
        x = x[: len(buf[track]) - i]
        buf[track][i:i + len(x), 0] += x * gain * np.sqrt((1 - pan) / 2)
        buf[track][i:i + len(x), 1] += x * gain * np.sqrt((1 + pan) / 2)

    # A two-bar melody rhythm that repeats, so it is catchy rather than random.
    rhythm = [s for s in range(16) if rng.random() < (0.6 if s % 2 == 0 else 0.3)] or [0, 6, 10]
    contour = rng.integers(-2, 3, size=len(rhythm))
    start_note = int(rng.integers(2, 5))

    for b in range(int(np.ceil(seconds / bar))):
        t0 = b * bar
        root, shape = chords[b % 4]
        for i, tone in enumerate(shape):
            midi = key + root + tone
            midi -= 12 if midi > key + 14 else 0
            pan = (i - 1.5) * 0.25
            add("keys", _keys(midi, 2.4 * beat), t0 + i * 0.012, 0.20, pan)
            add("keys", _keys(midi, 1.4 * beat), t0 + 2.5 * beat + i * 0.012, 0.13, pan)
        low = key + root - 24
        low += 12 if low < 33 else 0
        for at, dur in ((0, 1.4), (1.5, 0.9), (2.5, 1.3)):
            add("bass", _bass(low, dur * beat), t0 + at * beat, 0.42)
        if b >= 1:
            note = start_note
            for s, move in zip(rhythm, contour):
                if s // 8 != b % 2:             # first half on odd bars, second on even
                    continue
                note = int(np.clip(note + move, 0, len(PENTATONIC) - 1))
                add("melody", _pluck(key + 12 + PENTATONIC[note], 1.2 * beat),
                    t0 + (s % 8) * beat / 2, 0.22, 0.2)
        swing = 0.08 * beat
        for at in (0, 2.5):
            add("drums", _kick(), t0 + at * beat, 0.95)
        for at in (1, 3):
            add("drums", _snare(rng), t0 + at * beat, 0.42)
        for e in range(8):
            add("drums", _hat(rng), t0 + e * beat / 2 + (swing if e % 2 else 0),
                0.22 if e % 2 else 0.32, 0.25)

    d = int(0.75 * beat * SR)                   # soft echo on the melody
    buf["melody"][d:] += 0.35 * buf["melody"][:-d, ::-1].copy()
    mix = sum(buf.values())[:n]
    mix = np.tanh(mix * 1.1)
    mix *= 0.85 / np.abs(mix).max()
    fade = min(int(1.2 * SR), n)
    mix[-fade:] *= np.linspace(1, 0, fade)[:, None]
    return mix


def write(path: Path, seconds: float, name: str) -> Path:
    data = (compose(seconds, zlib.crc32(name.encode())) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())
    return path
