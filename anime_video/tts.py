"""Narration: Kokoro TTS plus word timings from forced alignment."""
from __future__ import annotations
import hashlib, re
from pathlib import Path
import numpy as np
from . import setup_models

SR = 24000
CACHE = Path(__file__).resolve().parent.parent / "data/cache/tts"
_sess = _tok = None


def _load():
    global _sess, _tok
    if _sess is None:
        import onnxruntime as ort
        from kokoro_onnx.tokenizer import Tokenizer
        _sess = ort.InferenceSession(str(setup_models.ensure() / "model.onnx"), providers=ort.get_available_providers())
        _tok = Tokenizer()
    return _sess, _tok


def _say(text: str, pronounce: dict[str, str]) -> str:
    for word, spoken in pronounce.items():
        text = re.sub(rf"\b{re.escape(word)}\b", spoken, text)
    return text


def synth(text: str, voice: str = "am_michael", speed: float = 1.0, pronounce: dict | None = None) -> np.ndarray:
    """One sentence -> mono float32 at 24 kHz, silence trimmed. Cached on disk."""
    key = hashlib.sha1(repr((text, voice, speed, sorted((pronounce or {}).items()))).encode()).hexdigest()
    hit = CACHE / f"{key}.npy"
    if hit.exists():
        return np.load(hit)
    sess, tok = _load()
    ph = tok.phonemize(_say(text, pronounce or {}), "en-us")
    ids = tok.tokenize(ph)
    if len(ids) > 508:
        raise ValueError("sentence too long for one synthesis call; split it")
    pack = np.fromfile(setup_models.MODEL_DIR / "voices" / f"{voice}.bin", np.float32).reshape(-1, 1, 256)
    audio = sess.run(None, {"input_ids": np.array([[0, *ids, 0]], np.int64), "style": pack[len(ids)],
                            "speed": np.array([speed], np.float32)})[0].reshape(-1)
    loud = np.flatnonzero(np.abs(audio) > 0.01)
    pad = int(0.04 * SR)
    audio = audio[max(0, loud[0] - pad): loud[-1] + pad].astype(np.float32)
    CACHE.mkdir(parents=True, exist_ok=True)
    np.save(hit, audio)
    return audio


def _estimate(words: list[str], dur: float) -> list[tuple[float, float]]:
    w = np.array([len(x) + 2 for x in words], float)
    e = np.cumsum(w) / w.sum() * dur
    return list(zip(np.r_[0, e[:-1]].tolist(), e.tolist()))


# espeak IPA -> CMU phones, used only for names missing from the aligner's dictionary.
_IPA = [("tʃ", "CH"), ("dʒ", "JH"), ("eɪ", "EY"), ("aɪ", "AY"), ("ɔɪ", "OY"), ("aʊ", "AW"), ("oʊ", "OW"),
        ("ɚ", "ER"), ("ɜː", "ER"), ("iː", "IY"), ("uː", "UW"), ("ɑː", "AA"), ("ɔː", "AO"), ("ɐ", "AH"), ("ə", "AH"),
        ("ʌ", "AH"), ("ɪ", "IH"), ("i", "IY"), ("ɛ", "EH"), ("e", "EH"), ("æ", "AE"), ("ʊ", "UH"), ("u", "UW"),
        ("ɔ", "AO"), ("o", "OW"), ("ɑ", "AA"), ("a", "AA"), ("ŋ", "NG"), ("ʃ", "SH"), ("ʒ", "ZH"), ("θ", "TH"),
        ("ð", "DH"), ("ɹ", "R"), ("r", "R"), ("ɾ", "T"), ("j", "Y"), ("ɡ", "G"), ("g", "G"), ("x", "K"),
        *[(c, c.upper()) for c in "pbtdkfvszhmnlw"]]


def _phones(word: str) -> str:
    ipa, out = _load()[1].phonemize(word, "en-us"), []
    while ipa:
        for sym, ph in _IPA:
            if ipa.startswith(sym):
                out.append(ph)
                ipa = ipa[len(sym):]
                break
        else:
            ipa = ipa[1:]
    return " ".join(out)


def align(audio: np.ndarray, text: str, pronounce: dict | None = None) -> tuple[list[dict], bool]:
    """Word timings [{word,start,end}], and whether they are measured (True) or estimated."""
    import cv2
    from pocketsphinx import Decoder
    shown, dur = text.split(), len(audio) / SR
    pcm = cv2.resize(audio[None, :], (int(dur * 16000), 1), interpolation=cv2.INTER_AREA)[0]
    pcm = (np.clip(pcm / max(1e-6, np.abs(pcm).max()) * .9, -1, 1) * 32767).astype(np.int16).tobytes()
    dec = Decoder(samprate=16000, loglevel="FATAL")
    tokens, owner = [], []          # a shown word may be spoken as several tokens ("1917", respelt names)
    for i, w in enumerate(shown):
        spoken = _say(w, pronounce or {}).lower()
        for t in re.findall(r"[a-z0-9']+", spoken.replace("-", " ")):
            t = t.strip("'")
            if not t:
                continue
            if dec.lookup_word(t) is None:
                ph = _phones(t)
                if not ph:
                    continue
                dec.add_word(t, ph, True)
            tokens.append(t)
            owner.append(i)
    spans: list = [None] * len(shown)
    try:
        dec.set_align_text(" ".join(tokens))
        dec.start_utt()
        dec.process_raw(pcm, full_utt=True)
        dec.end_utt()
        segs = [s for s in dec.seg() if not s.word.startswith(("<", "["))]
        if len(segs) != len(tokens):
            raise RuntimeError("alignment incomplete")
        for s, i in zip(segs, owner):
            a, b = s.start_frame / 100, (s.end_frame + 1) / 100
            spans[i] = (spans[i][0], b) if spans[i] else (a, b)
        measured = True
    except Exception:
        spans, measured = _estimate(shown, dur), False
    out, prev = [], 0.0
    for w, sp in zip(shown, spans):
        a, b = sp or (prev, prev)
        out.append({"word": w, "start": a, "end": b})
        prev = b
    return out, measured
