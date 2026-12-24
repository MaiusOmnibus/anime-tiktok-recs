"""Renders an edit plan to a 1080x1920 MP4."""
from __future__ import annotations
import subprocess
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from . import config, media, styles
from .edit import ASPECT, Timeline, caption_chunks

W, H, FPS = config.W, config.H, config.FPS
SEAM = 0.40                                           # split layout: facecam above, gameplay below


def _ts(t):
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _col(rgb):
    return f"&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&"


def write_ass(plan, path):
    s = styles.STYLES[plan["style"]]
    font = ImageFont.truetype(str(config.FONTS / s["file"]), s["em"])
    asc, desc = font.getmetrics()
    size = asc + desc                                 # libass sizes fonts by full line height, not em
    tl = Timeline(plan["segments"])
    y = int(H * 0.70)
    lines = [f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{s['font']},{size},{_col(s['base'])},{_col(s['base'])},&H00000000,&H78000000,0,0,0,0,100,100,1,0,1,{s['outline']},{s['shadow']},5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""]
    clean = lambda w: w.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")
    for ch in () if plan.get("burned") else caption_chunks(plan):      # burned: the footage already has subtitles
        toks = [clean(c["w"]) for c in ch]
        if s["upper"]:
            toks = [t.upper().rstrip(".,;:") for t in toks]
        total = font.getlength(" ".join(toks))
        scale = 100
        brk = None
        if total > 900 and len(toks) > 1:             # two balanced lines
            brk = min(range(1, len(toks)), key=lambda i: abs(font.getlength(" ".join(toks[:i])) - font.getlength(" ".join(toks[i:]))))
            total = max(font.getlength(" ".join(toks[:brk])), font.getlength(" ".join(toks[brk:])))
        if total > 900:
            scale = int(100 * 900 / total)
        mode = next((x["mode"] for x in plan["shots"] if x["s"] <= tl.to_src(ch[0]["s"]) < x["e"]), "track")
        pos = f"\\pos({W // 2},{int(H * SEAM) if mode == 'split' else y})\\fscx{scale}\\fscy{scale}"
        for i, c in enumerate(ch):
            a, b = c["s"], ch[i + 1]["s"] if i + 1 < len(ch) else c["e"]
            if b - a < 0.01:
                continue
            pop = f"\\fscx{int(scale * .82)}\\fscy{int(scale * .82)}\\t(0,90,\\fscx{scale}\\fscy{scale})" if s["pop"] and i == 0 else ""
            parts = []
            for k, t in enumerate(toks):
                col = s["keyword"] if ch[k]["kw"] and k <= i else s["active"] if k == i else s["base"]
                parts.append(("\\N" if k == brk else " " if k else "") + f"{{\\c{_col(col)}}}{t}")
            lines.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{{pos}{pop}}}" + "".join(parts))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def hook_card(text):
    """White rounded card with black text, as an RGBA array."""
    font = ImageFont.truetype(str(config.FONTS / "Montserrat-ExtraBold.ttf"), 58)
    lines, cur = [], ""
    for w in text.split():
        if cur and font.getlength(cur + " " + w) > 780:
            lines.append(cur); cur = w
        else:
            cur = (cur + " " + w).strip()
    lines.append(cur)
    lh, pad = 74, 34
    w = int(max(font.getlength(l) for l in lines)) + 2 * pad + 12
    h = lh * len(lines) + 2 * pad - 10
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), 28, fill=(255, 255, 255, 245))
    for i, l in enumerate(lines):
        d.text((w / 2, pad - 5 + lh * (i + .5)), l, font=font, fill=(12, 12, 14, 255), anchor="mm")
    return np.array(img)


def watermark(text):
    font = ImageFont.truetype(str(config.FONTS / "Montserrat-ExtraBold.ttf"), 34)
    img = Image.new("RGBA", (int(font.getlength(text)) + 16, 56), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((8, 28), text, font=font, fill=(255, 255, 255, 165), anchor="lm", stroke_width=2, stroke_fill=(0, 0, 0, 110))
    return np.array(img)


def paste(frame, rgba, cx, cy, scale=1.0, alpha=1.0):
    if scale != 1.0:
        rgba = cv2.resize(rgba, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = rgba.shape[:2]
    x, y = int(cx - w / 2), int(cy - h / 2)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    src = rgba[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
    a = src[..., 3:] / 255 * alpha
    frame[y0:y1, x0:x1] = (frame[y0:y1, x0:x1] * (1 - a) + src[..., 2::-1] * a).astype(np.uint8)


def crop_to(f, cx, cy, ch, out_w, out_h):
    """Sub-pixel crop, clamped to the picture. ch is the crop height as a fraction of the frame."""
    h, w = f.shape[:2]
    ph = ch * h
    pw = ph * out_w / out_h
    if pw > w:
        ph, pw = ph * w / pw, w
    x = min(max(cx * w - pw / 2, 0), w - pw)
    y = min(max(cy * h - ph / 2, 0), h - ph)
    s = pw / out_w
    m = np.float32([[s, 0, x + s / 2 - .5], [0, s, y + s / 2 - .5]])
    interp = cv2.INTER_CUBIC if s < 1 else cv2.INTER_AREA
    if s > 1.4:                                       # large source: shrink properly first
        return cv2.resize(f[int(y):int(y + ph), int(x):int(x + pw)], (out_w, out_h), interpolation=cv2.INTER_AREA)
    return cv2.warpAffine(f, m, (out_w, out_h), flags=(interp if interp == cv2.INTER_CUBIC else cv2.INTER_LINEAR) | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)


def compose(f, shot, t, zoom):
    h, w = f.shape[:2]
    if shot["mode"] == "track":
        p = np.array(shot["path"])
        cx, cy, ch = (np.interp(t, p[:, 0], p[:, c]) for c in (1, 2, 3))
        # zoom towards the face, which sits a little above the crop centre
        out = crop_to(f, cx, cy - 0.14 * ch * (1 - 1 / zoom), ch / zoom, W, H)
        soft = cv2.GaussianBlur(out, (0, 0), 1.6)
        return cv2.addWeighted(out, 1.35, soft, -0.35, 0)
    if shot["mode"] == "split":
        top = int(H * SEAM)
        cx, cy, fw, fh = shot["cam"]
        out = np.empty((H, W, 3), np.uint8)
        out[:top] = crop_to(f, cx, cy, min(1.0, fh * 2.2), W, top)
        out[top:] = crop_to(f, 0.5, 0.5, 1 / zoom, W, H - top)
        return out
    small = cv2.GaussianBlur(crop_to(cv2.resize(f, (w // 4, h // 4), interpolation=cv2.INTER_AREA), .5, .5, 1, W // 4, H // 4), (0, 0), 9)
    out = (cv2.resize(small, (W, H), interpolation=cv2.INTER_LINEAR) * 0.55).astype(np.uint8)
    fh = min(H, int(H * 0.42))                        # wide footage without a face keeps most of its width
    fh = max(fh, int(W * h / w))
    out[(H - fh) // 2 - 60:(H - fh) // 2 - 60 + fh] = crop_to(f, 0.5, 0.5, 1 / zoom, W, fh)
    return out


def zoom_curve(plan, n, push):
    """Zoom for every output frame."""
    z = np.ones(n)
    keys = plan["zooms"]
    for i, (t, level, ramp) in enumerate(keys):
        a, b = int(t * FPS), int(keys[i + 1][0] * FPS) if i + 1 < len(keys) else n
        prev = keys[i - 1][1] if i else level
        k = np.arange(max(0, b - a)) / FPS
        u = np.clip(k / ramp, 0, 1) if ramp else np.ones_like(k)
        u = u * u * (3 - 2 * u)
        z[a:b] = (prev + (level - prev) * u + push * np.clip(k / 6, 0, 1))[:max(0, min(b, n) - a)]
    return 1 + (z - 1) * plan["zoom_scale"]


def audio(plan, src, out_wav, tmp):
    rate = 48000
    a, b = plan["segments"][0][0], plan["segments"][-1][1]
    media.extract_audio(src, tmp, rate, a, b - a + 0.1)
    x, _ = media.read_wav(tmp)
    parts, f = [], int(0.008 * rate)
    ramp = np.linspace(0, 1, f, dtype=np.float32)
    for s, e in plan["segments"]:
        p = x[int((s - a) * rate):int((e - a) * rate)].copy()
        p = np.pad(p, (0, max(0, int((e - s) * rate) - len(p))))
        if len(p) > 2 * f:
            p[:f] *= ramp; p[-f:] *= ramp[::-1]
        parts.append(p)
    media.write_wav(tmp, np.concatenate(parts), rate)
    chain = "highpass=f=75,afftdn=nr=8:nf=-35,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=160"
    pre = str(tmp) + ".pre.wav"
    media.run(["ffmpeg", "-v", "error", "-y", "-i", tmp, "-af", chain, pre])
    m = media.loudness(pre, plan["lufs"])
    gain = plan["lufs"] - float(m["input_i"])
    # a plain gain plus limiter keeps the speech natural; loudnorm's dynamic mode can pump
    media.run(["ffmpeg", "-v", "error", "-y", "-i", pre, "-af", f"volume={gain:.2f}dB,alimiter=limit=0.82:level=false:attack=3:release=60", "-ar", rate, out_wav])
    second = media.loudness(out_wav, plan["lufs"])
    fix = plan["lufs"] - float(second["input_i"])
    if abs(fix) > 0.4:
        media.run(["ffmpeg", "-v", "error", "-y", "-i", pre, "-af", f"volume={gain + fix * 1.4:.2f}dB,alimiter=limit=0.82:level=false:attack=3:release=60", "-ar", rate, out_wav])
    Path(pre).unlink(missing_ok=True)


def render(plan, src, info, dst, workdir, on_part=lambda x: None):
    dst, workdir = Path(dst), Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    tl = Timeline(plan["segments"])
    n = int(tl.duration * FPS)
    ass, wav = workdir / "captions.ass", workdir / "audio.wav"
    write_ass(plan, ass)
    audio(plan, src, wav, workdir / "raw.wav")
    a, b = plan["segments"][0][0], plan["segments"][-1][1]
    sw, sh = info["width"], info["height"]
    if sh > 1440:
        sw, sh = round(sw * 1440 / sh / 2) * 2, 1440
    di = "yadif," if info.get("interlaced") else ""
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{a:.4f}", "-i", str(src), "-t", f"{b - a + 0.2:.3f}", "-map", "0:v:0", "-vf",
                            f"{di}fps={FPS},scale={sw}:{sh}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE, bufsize=sw * sh * 3)
    name, args = media.encoder()
    esc = lambda p: str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    part = dst.with_suffix(".part.mp4")
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", str(wav),
                            "-vf", f"ass='{esc(ass)}':fontsdir='{esc(config.FONTS)}',scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                            "-c:v", name, *args, "-maxrate", "8M", "-bufsize", "16M", "-g", str(FPS * 2), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                            "-c:a", "aac", "-b:a", "192k", "-t", f"{n / FPS:.4f}", "-movflags", "+faststart", str(part)], stdin=subprocess.PIPE)
    z = zoom_curve(plan, n, styles.STYLES[plan["style"]]["push"])
    hook = hook_card(plan["hook"]) if plan["hook"] else None
    mark = watermark(plan["watermark"]) if plan["watermark"] else None
    split_top = plan["shots"][0]["mode"] == "split"
    size, have, frame = sw * sh * 3, -1, None
    try:
        for i in range(n):
            if i % 15 == 0:
                on_part(i / n)
            t = tl.to_src(i / FPS)
            want = int(round((t - a) * FPS))
            while have < want:
                buf = dec.stdout.read(size)
                if len(buf) < size:
                    break
                frame, have = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3), have + 1
            if frame is None:
                raise RuntimeError("source produced no frames for this range")
            shot = next((s for s in plan["shots"] if s["s"] <= t < s["e"]), plan["shots"][-1])
            out = compose(frame, shot, t, z[i])
            sec = i / FPS
            if hook is not None and sec < plan["hook_seconds"]:
                k = min(1.0, sec / 0.18)
                paste(out, hook, W / 2, H * (0.80 if split_top else 0.145), 0.85 + 0.15 * k * (2 - k), min(1.0, 0.4 + k, (plan["hook_seconds"] - sec) / 0.2))
            if mark is not None:
                paste(out, mark, W / 2, H * 0.60 if not split_top else H * 0.95)
            enc.stdin.write(out.tobytes())
    finally:
        dec.kill(); dec.stdout.close(); dec.wait()
        enc.stdin.close()
        code = enc.wait()
    if code:
        raise RuntimeError("encoding failed")
    part.replace(dst)
    media.run(["ffmpeg", "-v", "error", "-y", "-ss", "1.2", "-i", dst, "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", dst.with_suffix(".jpg")])
    return tl.duration
