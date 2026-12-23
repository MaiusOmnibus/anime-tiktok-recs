"""Checks on the finished file. Every check measures the MP4 itself where possible."""
from __future__ import annotations
import difflib, json, re, subprocess
from pathlib import Path
import numpy as np

# Licences that allow editing and commercial reposting. NC and ND licences are refused.
OPEN = re.compile(r"^(CC0|Public domain|CC BY(-SA)? \d\.\d)", re.I)


def permission_ok(src: dict) -> bool:
    return bool(OPEN.match(src.get("license", ""))) and all(src.get(k) for k in ("url", "license_url", "attribution"))


def check(path: Path, plan: dict, report: dict) -> dict:
    d = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    dur = float(d["format"]["duration"])
    # one full decode: playback errors, black frames, silence and loudness together
    log = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-vf", "scale=270:-2,blackdetect=d=0.08:pix_th=0.06:pic_th=0.98",
                          "-af", "silencedetect=n=-45dB:d=0.7,ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True)
    err = log.stderr
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", err)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)[-1])
    faces = sum(s["faces"] for s in report["shots"])
    cropped = sum(s["faces_cropped"] for s in report["shots"])
    c = {
        "resolution_1080x1920": (v["width"], v["height"]) == (1080, 1920),
        "duration_30_60s": 30 <= dur <= 60,
        "plays_without_errors": log.returncode == 0 and not re.search(r"error|corrupt|invalid", err, re.I),
        "audio_present": a is not None,
        "loudness": abs(lufs + 14) <= 1.5 and peak <= -.5,
        "no_black_frames": "black_start" not in err,
        "no_silence_gaps": "silence_start" not in err,
        "captions_aligned_to_voice": report["caption_timing"] == "aligned",
        "faces_kept_in_frame": cropped <= .1 * faces,
        "footage_permissions": all(permission_ok(plan["sources"][s["src"]]) for s in report["shots"]),
    }
    return {"passed": all(c.values()), "checks": c, "measured": {"duration": round(dur, 2), "lufs": lufs, "true_peak": peak,
            "faces_seen": faces, "faces_cropped": cropped, "size_mb": round(Path(path).stat().st_size / 1e6, 1)}}


def similarity(script: str, earlier: list[str]) -> float:
    """Highest overlap with any earlier script (0..1)."""
    w = script.lower().split()
    return max((difflib.SequenceMatcher(None, w, e.lower().split(), autojunk=False).ratio() for e in earlier), default=0.0)
