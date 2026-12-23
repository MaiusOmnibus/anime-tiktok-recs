"""Fetch the Kokoro-82M voice model (Apache-2.0) from the npm registry.

The registry is reachable from cloud sessions where Hugging Face often is not.
Weights are data only (ONNX + raw float32 voice packs): no package code is run.
"""
from __future__ import annotations
import base64, hashlib, io, json, tarfile, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent.parent / "assets/models/kokoro"
SHARDS = ["kokoro-fp32a-shards", "kokoro-fp32b-shards", "kokoro-fp32c-shards"]
VERSIONS = {**{s: "1.0.0" for s in SHARDS}, "kokoro-js": "1.2.1"}


def _package(name: str) -> dict[str, bytes]:
    meta = json.load(urllib.request.urlopen(f"https://registry.npmjs.org/{name}/{VERSIONS[name]}", timeout=60))
    blob = urllib.request.urlopen(meta["dist"]["tarball"], timeout=300).read()
    algo, want = meta["dist"]["integrity"].split("-", 1)
    if base64.b64encode(hashlib.new(algo, blob).digest()).decode() != want:
        raise ValueError(f"{name}: integrity check failed")
    with tarfile.open(fileobj=io.BytesIO(blob)) as t:
        return {m.name: t.extractfile(m).read() for m in t if m.isfile() and m.name.endswith(".bin")}


def ensure() -> Path:
    model = MODEL_DIR / "model.onnx"
    if model.exists() and (MODEL_DIR / "voices").exists():
        return MODEL_DIR
    (MODEL_DIR / "voices").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        *shards, js = ex.map(_package, SHARDS + ["kokoro-js"])
    for name, data in js.items():
        if "/voices/" in name:
            (MODEL_DIR / "voices" / Path(name).name).write_bytes(data)
    parts = {int(n.split("part")[1].split(".")[0]): d for s in shards for n, d in s.items()}
    if sorted(parts) != list(range(19)):
        raise ValueError("incomplete model shards")
    tmp = model.with_suffix(".tmp")
    tmp.write_bytes(b"".join(parts[i] for i in range(19)))
    tmp.rename(model)
    return MODEL_DIR


if __name__ == "__main__":
    print(ensure())
