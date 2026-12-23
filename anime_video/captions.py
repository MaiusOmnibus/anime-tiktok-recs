"""Burned-in captions and labels as an ASS subtitle file."""
from __future__ import annotations
from pathlib import Path

ACCENT, WHITE = "&H0032D7FF&", "&H00FFFFFF&"        # ASS is BGR: warm yellow
HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Anton,124,&H00FFFFFF,&H0,&H00101010,&H80000000,0,0,0,0,100,100,1,0,1,7,3,5,90,150,0,1
Style: Talk,Anton,88,&H00F4E6C8,&H0,&H00101010,&H80000000,0,0,0,0,100,100,1,0,1,6,2,5,90,150,0,1
Style: Name,Anton,76,&H00FFFFFF,&H0,&H00101010,&H80000000,0,0,0,0,100,100,3,0,1,4,2,8,90,90,0,1
Style: Sub,Anton,46,&H0032D7FF,&H0,&H00101010,&H80000000,0,0,0,0,100,100,2,0,1,3,1,8,90,90,0,1
Style: Credit,Anton,36,&H00FFFFFF,&H0,&H00101010,&H80000000,0,0,0,0,100,100,1,0,1,3,1,8,90,90,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
CAP_POS, NAME_Y = (520, 1330), 180                  # clear of the apps' buttons, caption area and top bar


def _t(s: float) -> str:
    cs = max(0, round(s * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def group(words: list[dict], max_words=3, max_chars=15) -> list[list[dict]]:
    out, cur = [], []
    for w in words:
        n = len(" ".join(x["word"] for x in cur + [w]).replace("*", ""))
        if cur and (len(cur) >= max_words or n > max_chars):
            out.append(cur)
            cur = []
        cur.append(w)
        if w["word"].rstrip("*\"'")[-1:] in ".,?!:;":
            out.append(cur)
            cur = []
    return out + ([cur] if cur else [])


def build(path: Path, phrases: list[dict], labels: list[dict]) -> Path:
    """phrases: {words, style}; words carry absolute times, *word* marks the accent colour."""
    ev = []
    for ph in phrases:
        gs = group(ph["words"]) if ph["style"] == "Cap" else group(ph["words"], 4, 20)
        for i, g in enumerate(gs):
            a, b = g[0]["start"], g[-1]["end"] + .12
            if i + 1 < len(gs) and gs[i + 1][0]["start"] - b < .35:
                b = gs[i + 1][0]["start"]           # hold until the next phrase: no flicker
            txt = " ".join(f"{{\\c{ACCENT}}}{w['word'].replace('*', '')}{{\\c{WHITE if ph['style'] == 'Cap' else '&H00F4E6C8&'}}}"
                           if "*" in w["word"] else w["word"] for w in g).upper()
            txt = txt.replace("\\C&H", "\\c&H")
            fx = f"{{\\pos({CAP_POS[0]},{CAP_POS[1]})\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)\\fad(40,0)}}"
            ev.append(f"Dialogue: 1,{_t(a)},{_t(b)},{ph['style']},,0,0,0,,{fx}{txt}")
    for lb in labels:
        fx = f"\\pos(540,{lb['y']})\\fad(200,200)"
        ev.append(f"Dialogue: 0,{_t(lb['start'])},{_t(lb['end'])},{lb['style']},,0,0,0,,{{{fx}}}{lb['text']}")
    path.write_text(HEAD + "\n".join(ev) + "\n", encoding="utf-8")
    return path
