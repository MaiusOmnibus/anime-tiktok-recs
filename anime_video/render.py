"""Edit plan (JSON) -> finished 1080x1920 MP4.

plan = {"anime","label","voice","speed","pronounce":{},"fps","credit","sources":{id:{path,...}},
  "segments":[
    {"say":"Words with *emphasis*.","gap":0.25,"shots":[{"src":id,"in":12.0,"focus":null,"at":"word","audio":1.0}]},
    {"dialogue":"Words the character says","src":id,"in":30.1,"out":33.0,"focus":null}]}
"at" cuts to that shot when the narrator reaches the given word. Shots without it share the time evenly.
"""
from __future__ import annotations
import json, re, subprocess, tempfile
from pathlib import Path
import numpy as np
from . import captions, reframe, tts

SR = 48000
FONTS = Path(__file__).resolve().parent.parent / "assets/fonts"


def _audio(path: str, start: float, dur: float) -> np.ndarray:
    n = round(dur * SR)
    if not reframe.probe(path)["audio"]:
        return np.zeros((n, 2), np.float32)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path, "-vn", "-ac", "2",
                          "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.float32).reshape(-1, 2)[:n].copy()
    f = min(len(a) // 2, int(.04 * SR))
    if f:
        a[:f] *= np.linspace(0, 1, f)[:, None]
        a[-f:] *= np.linspace(1, 0, f)[:, None]
    return np.pad(a, ((0, n - len(a)), (0, 0)))


def _up(a: np.ndarray) -> np.ndarray:
    return np.interp(np.arange(len(a) * 2) / 2, np.arange(len(a)), a).astype(np.float32)


def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9']", "", w.lower())


def timeline(plan: dict) -> dict:
    """Synthesise narration, place everything in time."""
    fps, t = plan.get("fps", 24), 0.0
    shots, voice, phrases, measured = [], [], [], []
    for seg in plan["segments"]:
        if "say" in seg:
            text = seg["say"].replace("*", "")
            a = tts.synth(text, plan.get("voice", "am_michael"), seg.get("speed", plan.get("speed", 1.0)), plan.get("pronounce"))
            words, ok = tts.align(a, text, plan.get("pronounce"))
            measured.append(ok)
            for w, raw in zip(words, seg["say"].split()):
                w.update(word=raw, start=w["start"] + t, end=w["end"] + t)
            dur = len(a) / tts.SR + seg.get("gap", .22)
            voice.append((t, a))
            phrases.append({"words": words, "style": "Cap"})
            ss, starts, pos = seg["shots"], [], 0
            for i, s in enumerate(ss):
                if i == 0:
                    starts.append(t)
                elif "at" in s:
                    k = next((k for k in range(pos, len(words)) if _norm(words[k]["word"]) == _norm(s["at"])), None)
                    if k is None:
                        raise ValueError(f"cue word {s['at']!r} not in: {text}")
                    pos = k + 1
                    starts.append(words[k]["start"])
                else:
                    starts.append(t + dur * i / len(ss))
        else:
            dur = seg["out"] - seg["in"]
            n = seg["dialogue"].split()
            ts = tts._estimate(n, dur - .15)
            phrases.append({"words": [{"word": w, "start": t + x, "end": t + y} for w, (x, y) in zip(n, ts)], "style": "Talk"})
            ss, starts = [{**seg, "audio": 1.0, "solo": True}], [t]
        ends = starts[1:] + [t + dur]
        shots += [{**s, "t": a, "dur": b - a} for s, a, b in zip(ss, starts, ends)]
        t += dur
    # snap to frames so picture and sound never drift apart
    edges = [round(s["t"] * fps) for s in shots] + [round(t * fps)]
    for s, a, b in zip(shots, edges, edges[1:]):
        if b - a < fps * .4:
            raise ValueError(f"shot shorter than 0.4s: {s['src']} at {s['t']:.2f}")
        s.update(t=a / fps, dur=(b - a) / fps)
    return {"fps": fps, "dur": edges[-1] / fps, "shots": shots, "voice": voice, "phrases": phrases, "measured": all(measured)}


def mix(plan: dict, tl: dict) -> np.ndarray:
    n = round(tl["dur"] * SR)
    v, bed = np.zeros(n, np.float32), np.zeros((n, 2), np.float32)
    for t, a in tl["voice"]:
        a, i = _up(a), round(t * SR)
        a = a * (.12 / np.sqrt(np.mean(a[np.abs(a) > .02] ** 2)))
        m = min(len(a), n - i)
        v[i:i + m] += a[:m]
    gain = np.full(n, plan.get("bed_gain", 1.0), np.float32)
    for t, a in tl["voice"]:                       # duck under every narrated sentence
        i, j = round((t - .12) * SR), round((t + len(a) / tts.SR + .15) * SR)
        gain[max(0, i):j] = plan.get("duck", .22)
    k = int(.12 * SR)
    c = np.cumsum(np.pad(gain, (k, k), "edge"), dtype=np.float64)
    gain = ((c[2 * k:] - c[:-2 * k]) / (2 * k))[:n].astype(np.float32)
    for s in tl["shots"]:
        i = round(s["t"] * SR)
        clip = _audio(plan["sources"][s["src"]]["path"], s["in"], s["dur"]) * s.get("audio", 1.0)
        m = min(len(clip), n - i)
        if s.get("solo"):                          # level spoken anime lines like the narration
            clip = clip * min(4, .13 / (np.sqrt(np.mean(clip ** 2)) + 1e-6))
        bed[i:i + m] += clip[:m]
    out = bed * gain[:, None] + v[:, None]
    f = int(.5 * SR)
    out[-f:] *= np.linspace(1, 0, f)[:, None]
    return out


def _loudnorm(src: Path, dst: Path) -> None:
    base = "acompressor=threshold=-18dB:ratio=2.5:attack=8:release=120,loudnorm=I=-14:TP=-1.5:LRA=9"
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", src, "-af", base + ":print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, check=True).stderr
    m = json.loads(r[r.rindex("{"):r.rindex("}") + 1])
    f2 = base + ":linear=true:" + ":".join(f"measured_{a}={m['input_' + b]}" for a, b in
                                           (("I", "i"), ("TP", "tp"), ("LRA", "lra"), ("thresh", "thresh"))) + f":offset={m['target_offset']}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-af", f2, "-ar", str(SR), dst], check=True)


def render(plan: dict, out: Path, preset: str = "medium", size=(1080, 1920)) -> dict:
    import soundfile as sf
    tl = timeline(plan)
    out.parent.mkdir(parents=True, exist_ok=True)
    report = {"duration": tl["dur"], "caption_timing": "aligned" if tl["measured"] else "estimated", "shots": []}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sf.write(td / "raw.wav", mix(plan, tl), SR, subtype="FLOAT")
        _loudnorm(td / "raw.wav", td / "mix.wav")
        end = tl["dur"]
        labels = [{"style": "Name", "y": captions.NAME_Y, "start": 0, "end": end, "text": plan["anime"].upper()}]
        if plan.get("label"):
            labels.append({"style": "Sub", "y": captions.NAME_Y + 104, "start": 0, "end": end, "text": plan["label"].upper()})
        if plan.get("credit"):
            labels.append({"style": "Credit", "y": 1500, "start": max(0, end - 4), "end": end, "text": plan["credit"]})
        ass = captions.build(td / "c.ass", tl["phrases"], labels)
        enc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}", "-r", str(tl["fps"]),
             "-i", "-", "-i", td / "mix.wav", "-vf", f"ass={ass}:fontsdir={FONTS},format=yuv420p", "-c:v", "libx264", "-preset", preset,
             "-crf", "18", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", out], stdin=subprocess.PIPE)
        for i, s in enumerate(tl["shots"]):
            zoom = s.get("zoom") or ((1.0, 1.06) if i % 2 == 0 else (1.06, 1.0))
            gen, info = reframe.reframe(plan["sources"][s["src"]]["path"], s["in"], s["dur"], tl["fps"], size, s.get("focus"), zoom)
            report["shots"].append({"t": round(s["t"], 2), "dur": round(s["dur"], 2), "src": s["src"], "in": s["in"], **info})
            for f in gen():
                enc.stdin.write(f.tobytes())
        enc.stdin.close()
        if enc.wait():
            raise RuntimeError("encoding failed")
    return report
