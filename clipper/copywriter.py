"""Hooks, titles, descriptions and hashtags. Everything is taken from what was actually said."""
from __future__ import annotations
import re
from collections import Counter
from .highlights import BACKCHANNEL, CONNECT, CONTRAST, EMOTION, QUESTION, STOP, is_question
from .transcribe import norm

LEAD = re.compile(r"^(?:(?:well|okay|ok|so|and|but|because|yeah|oh|wow|you know|i mean|i think|of course|in spite of that|actually)[, ]+)+", re.I)


def _clauses(clip):
    """Short phrases that read well alone."""
    for s in clip["sentences"]:
        q = is_question(s)
        pieces = re.split(r"(?<=[,;:.])\s+|\s+(?=(?:and|but|because|that we|that you|that you'd|during|when you|which|so that|as much)\b)", s)
        for i, p in enumerate(pieces):
            p = LEAD.sub("", p.strip()).strip(" ,;:.?!")
            # "the thing I miss most from Earth" sits inside a longer clause: start at the strong part
            m = re.search(r"\b(the (?:thing|first|only|worst|best|biggest|most|reason)\b.*|what i\b.*|imagine\b.*)", p, re.I)
            for c in {p, m.group(1) if m else p}:
                yield c, q and i == 0


def hook(clip, max_words=9):
    if clip.get("llm_hook"):
        return clip["llm_hook"].strip().strip('"')
    best, score = None, -9.0
    for text, q in _clauses(clip):
        t = [norm(w) for w in text.split()]
        if not 4 <= len(t) <= max_words:
            continue
        v = 0.25 * min(2, sum(w in EMOTION for w in t)) + 0.35 * min(2, len(CONTRAST.findall(text))) + 0.08 * min(4, sum(w not in STOP for w in t))
        q = q and t[0] in QUESTION
        v += 0.55 if q else 0
        v -= 0.5 if t[0] in CONNECT | BACKCHANNEL | {"it", "that", "this", "they", "them", "to", "of", "out", "from", "with", "for"} else 0
        v -= 0.6 if t[-1] in STOP and t[-1] not in {"here", "there", "back", "again"} else 0
        if v > score:
            best, score = text + ("?" if q else "..."), v
    if best is None:
        first = LEAD.sub("", clip["sentences"][0]).split()
        best = " ".join(first[:max_words]).strip(" ,;:.?!") + "..."
    return best[0].upper() + best[1:]


PLAIN = set("""different people first last next second during whatever little around another person someone everyone maybe probably especially
today year years month months week weeks days time times part place question moments moment land feel told heard called used using
requires require required needs works worked keeps makes having doing getting taking looking comes""".split())


def write(clip, video, hook_text):
    """Title, description and hashtags."""
    title = clip.get("llm_title") or hook_text.rstrip(".").rstrip()
    names = Counter()
    dull = STOP | PLAIN | {"talks", "interview", "episode", "podcast", "full", "video"}
    subject = [n for n in (norm(w) for w in (video.get("title") or "").split()) if len(n) > 4 and n not in dull][:2]
    for s in clip["sentences"]:
        ws = s.split()
        for i, w in enumerate(ws):
            n = norm(w)
            short = w.strip(".,?!:;")
            if n and n not in STOP | PLAIN and (len(n) > 3 or len(n) > 1 and short.isupper()) and "'" not in n and not n.endswith("ly"):
                names[n] += 2.0 if i and w[0].isupper() else 1.0 + 0.1 * min(len(n), 8)
    topics = [w for w, _ in names.most_common(3)] + subject
    tags = list(dict.fromkeys([re.sub(r"\W", "", t) for t in topics] + ["shorts", "clips", "fyp"]))[:8]
    best = max(clip["sentences"], key=lambda s: len(CONTRAST.findall(s)) + sum(norm(w) in EMOTION for w in s.split()) - 0.02 * len(s.split()))
    if is_question(clip["sentences"][0]):
        best = clip["sentences"][0]                   # the question says what the clip is about
    lines = [LEAD.sub("", best).strip()]
    lines[0] = lines[0][:1].upper() + lines[0][1:]
    if video.get("title"):
        lines.append(f"From: {video['title']}")
    if video.get("credit"):
        lines.append(f"Credit: {video['credit']}")
    return {"title": title[:95], "description": "\n".join(lines), "hashtags": tags}
