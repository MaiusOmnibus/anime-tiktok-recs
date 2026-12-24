"""FFmpeg helpers."""
from __future__ import annotations
import functools, hashlib, json, subprocess, wave
from fractions import Fraction
from pathlib import Path
import numpy as np
from . import config


# FFmpeg starts one thread per core it can see, which on a shared cloud machine is far more than it may use
LIMIT = ["-threads", str(config.THREADS)] if config.CLOUD else []


def run(cmd, timeout=3600) -> str:
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {p.stderr.strip()[-800:]}")
    return p.stdout + p.stderr


def probe(path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], capture_output=True, text=True)
    if p.returncode:
        raise ValueError(f"{Path(path).name} could not be read as a video")
    d = json.loads(p.stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video" and not s["disposition"].get("attached_pic")), None)
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    if not v:
        raise ValueError(f"no video stream in {path}")
    w, h = v["width"], v["height"]
    rot = next((abs(int(x["rotation"])) for x in v.get("side_data_list", []) if "rotation" in x), 0)
    if rot % 180 == 90:
        w, h = h, w
    sar = Fraction((v.get("sample_aspect_ratio") or "1:1").replace(":", "/")) if v.get("sample_aspect_ratio") not in (None, "0:1", "N/A") else Fraction(1)
    return {"width": int(round(w * sar / 2)) * 2, "height": h, "duration": float(d["format"]["duration"]),
            "fps": float(Fraction(v["avg_frame_rate"])) if v["avg_frame_rate"] != "0/0" else 30.0,
            "vcodec": v["codec_name"], "audio": bool(a), "interlaced": v.get("field_order", "progressive") not in ("progressive", "unknown")}


def sha256(path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@functools.cache
def encoder() -> tuple[str, list[str]]:
    """First H.264 encoder that really works on this machine, hardware ones first."""
    options = [("h264_nvenc", ["-preset", "p5", "-cq", "20"]), ("h264_videotoolbox", ["-q:v", "62"]),
               ("h264_qsv", ["-global_quality", "21"]), ("libx264", ["-preset", "fast", "-crf", "21", *LIMIT])]
    for name, args in options:
        t = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=640x640:d=0.2", "-c:v", name, *args,
                            "-pix_fmt", "yuv420p", "-f", "null", "-"], capture_output=True)
        if t.returncode == 0:
            return name, args
    raise RuntimeError("no working H.264 encoder")


def make_proxy(src, dst, info, start, dur):
    """Small 10 fps copy of one passage, for face tracking and exact scene cuts."""
    di = "yadif," if info["interlaced"] else ""
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", src, "-map", "0:v:0", "-vf", f"{di}fps=10,{_small(info)}",
         "-an", "-c:v", "libx264", "-preset", "ultrafast", *LIMIT, "-crf", "20", "-g", "20", dst])


def cut(src, dst, start, dur):
    """An exact, visually lossless copy of one passage."""
    part = dst.with_suffix(".part.mp4")
    try:
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", src, "-t", f"{dur:.3f}", "-map", "0:v:0", "-map", "0:a:0", "-c:v", "libx264", "-preset", "veryfast", *LIMIT, "-crf", "16", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "256k", part])
        part.replace(dst)
    finally:
        part.unlink(missing_ok=True)


def _small(info):
    h = min(540, info["height"])
    return f"scale={round(info['width'] * h / info['height'] / 2) * 2}:{h}:flags=bilinear"


def overview(src, info, every=4):
    """Yields (time, frame) through a whole video. Only keyframes are decoded, which is many times faster."""
    w, h = map(int, _small(info).split("=")[1].split(":")[:2])
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-skip_frame", "nokey", "-i", str(src), "-map", "0:v:0", "-vf", f"fps=1/{every},{_small(info)}",
                          "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    try:
        i = 0
        while len(b := p.stdout.read(w * h * 3)) == w * h * 3:
            yield i * every + every / 2, np.frombuffer(b, np.uint8).reshape(h, w, 3)
            i += 1
    finally:
        p.kill(); p.stdout.close(); p.wait()


def grab(src, t):
    """One frame as a tiny 9x8 grey picture, by fast seek."""
    b = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(src), "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=9:8:flags=area,format=gray",
                        "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(b, np.uint8).reshape(8, 9).astype(int) if len(b) == 72 else None


def extract_audio(src, dst, rate=16000, start=None, dur=None):
    seek = ["-ss", f"{start:.4f}"] if start is not None else []
    lim = ["-t", f"{dur:.4f}"] if dur is not None else []
    run(["ffmpeg", "-v", "error", "-y", *seek, *lim, "-i", src, "-vn", "-ac", "1", "-ar", str(rate), dst])


def read_wav(path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768, w.getframerate()


def write_wav(path, x, rate):
    with wave.open(str(path), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def loudness(path, target=-14.0) -> dict:
    out = run(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af", f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"])
    return json.loads(out[out.rindex("{"):out.rindex("}") + 1])
