"""Downloads the free local models on first use."""
from __future__ import annotations
import tarfile, urllib.request
from . import config

GH = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
MP = "https://storage.googleapis.com/mediapipe-models/"
SOURCES = {
    "parakeet": (GH + "asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2", "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"),
    "whisper-check": (GH + "asr-models/sherpa-onnx-whisper-base.en.tar.bz2", "sherpa-onnx-whisper-base.en"),
    "tagger": (GH + "audio-tagging-models/sherpa-onnx-zipformer-small-audio-tagging-2024-04-15.tar.bz2", "sherpa-onnx-zipformer-small-audio-tagging-2024-04-15"),
    "speaker": (GH + "speaker-recongition-models/wespeaker_en_voxceleb_CAM++.onnx", "wespeaker_en_voxceleb_CAM++.onnx"),
    "face": (MP + "face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite", "blaze_face_short_range.tflite"),
    "landmarks": (MP + "face_landmarker/face_landmarker/float16/1/face_landmarker.task", "face_landmarker.task"),
}


def path(name):
    url, rel = SOURCES[name]
    dst = config.MODELS / rel
    if dst.exists():
        return dst
    config.MODELS.mkdir(parents=True, exist_ok=True)
    print(f"[models] downloading {name}", flush=True)
    tmp = config.MODELS / (url.rsplit("/", 1)[1] + ".part")
    urllib.request.urlretrieve(url, tmp)
    if url.endswith(".tar.bz2"):
        with tarfile.open(tmp) as t:
            t.extractall(config.MODELS, filter="data")
        tmp.unlink()
    else:
        tmp.rename(dst)
    return dst
