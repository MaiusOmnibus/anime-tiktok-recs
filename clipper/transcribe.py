"""Speech to word-level timestamps. Parakeet (English, fast on CPU) or faster-whisper."""
from __future__ import annotations
import functools, math, re
import numpy as np
from . import config, db, models


@functools.cache
def _parakeet():
    import sherpa_onnx
    p = models.path("parakeet")
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(p / "encoder.int8.onnx"), decoder=str(p / "decoder.int8.onnx"), joiner=str(p / "joiner.int8.onnx"),
        tokens=str(p / "tokens.txt"), num_threads=config.THREADS, model_type="nemo_transducer")


@functools.cache
def _whisper_check():
    import sherpa_onnx
    p = models.path("whisper-check")
    return sherpa_onnx.OfflineRecognizer.from_whisper(
        encoder=str(p / "base.en-encoder.int8.onnx"), decoder=str(p / "base.en-decoder.int8.onnx"),
        tokens=str(p / "base.en-tokens.txt"), num_threads=config.THREADS)


def _decode(rec, x):
    s = rec.create_stream()
    s.accept_waveform(16000, x)
    rec.decode_stream(s)
    return s.result


def speech_chunks(x, target=56.0, rate=16000):
    """Cut long audio at its quietest points so words are never split between chunks."""
    hop = rate // 50
    n = len(x) // hop
    rms = np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    smooth = np.convolve(rms, np.ones(30) / 30, "same")
    out, a = [], 0
    while a < n:
        b = min(n, a + int(target * 50))
        if b < n:
            lo = a + int(target * 50 * 0.4)
            b = lo + int(np.argmin(smooth[lo:b]))
        out.append((a * hop, b * hop))
        a = b
    return out


def _words_from_tokens(r, off):
    words = []
    dur = list(r.durations) or [0.08] * len(r.tokens)
    lp = list(r.ys_log_probs) or [0.0] * len(r.tokens)
    for tok, t, d, p in zip(r.tokens, r.timestamps, dur, lp):
        if tok.startswith((" ", "▁")) or not words:
            words.append({"w": tok.strip(" ▁"), "s": off + t, "e": off + t + d, "_p": [p]})
        else:
            words[-1]["w"] += tok
            words[-1]["_p"].append(p)
            if tok.strip(".,?!:;"):
                words[-1]["e"] = off + t + d
    for w in words:
        w["p"] = round(math.exp(min(w.pop("_p"))), 3)
    return [w for w in words if re.search(r"\w", w["w"])]


# Whisper copies the style of its prompt. Without one it can return no punctuation, and sentences cannot be found.
PROMPTS = {"en": "Hello, and welcome. How are you? Good, thank you.", "es": "Hola, ¿qué tal? Bien, gracias.", "fr": "Bonjour, comment ça va ? Bien, merci.",
           "de": "Hallo, wie geht es dir? Gut, danke.", "pt": "Olá, tudo bem? Sim, obrigado.", "it": "Ciao, come stai? Bene, grazie."}


def transcribe(x: np.ndarray, st: dict) -> list[dict]:
    engine = st["transcriber"]
    if engine == "auto":
        engine = "parakeet" if st["language"] == "en" else "faster-whisper"
    words = []
    if engine == "parakeet":
        rec = _parakeet()
        for a, b in speech_chunks(x):
            db.progress("Listening to the speech", b / len(x))
            if np.abs(x[a:b]).max(initial=0) > 0.003:
                words += _words_from_tokens(_decode(rec, x[a:b]), a / 16000)
    else:
        from faster_whisper import WhisperModel
        m = WhisperModel(st["whisper_model"], device="auto", compute_type="auto")
        segs, _ = m.transcribe(x, language=st["language"], word_timestamps=True, vad_filter=True,
                               initial_prompt=PROMPTS.get(st["language"]))
        words = [{"w": w.word.strip(), "s": float(w.start), "e": float(w.end), "p": round(float(w.probability), 3)} for s in segs for w in s.words]
    for a, b in zip(words, words[1:]):             # monotonic, never overlapping, never absurdly long
        a["e"] = max(a["s"] + 0.06, min(a["e"], b["s"], a["s"] + 1.6))
    return apply_replacements(words, st["replacements"])


def second_opinion(x: np.ndarray) -> str:
    rec = _whisper_check()
    return " ".join(_decode(rec, x[a:b]).text.strip() for a, b in speech_chunks(x, 28.0))


def norm(w: str) -> str:
    return re.sub(r"[^\w']", "", w.lower())


def apply_replacements(words, table: dict):
    for old, new in table.items():
        o, n = [norm(t) for t in old.split()], new.split()
        i = 0
        while o and i <= len(words) - len(o):
            if [norm(w["w"]) for w in words[i:i + len(o)]] == o:
                span = words[i:i + len(o)]
                tail = re.search(r"[.,?!:;]*$", span[-1]["w"]).group()
                s, e = span[0]["s"], span[-1]["e"]
                step = (e - s) / max(1, len(n))
                new_words = [{"w": t, "s": s + k * step, "e": s + (k + 1) * step, "p": 1.0} for k, t in enumerate(n)]
                if new_words:
                    new_words[-1]["w"] += tail
                words[i:i + len(o)] = new_words
                i += len(n)
            else:
                i += 1
    return words
