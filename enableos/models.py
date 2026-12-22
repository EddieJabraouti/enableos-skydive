"""Fetches the small local models once, checked against pinned hashes."""
from __future__ import annotations

import hashlib
import os
import tarfile
import urllib.request
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
ASR = "sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06"
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EnableOS" / "models"
MEANING = "all-MiniLM-L6-v2"
_HF = f"https://huggingface.co/Xenova/{MEANING}/resolve/751bff37182d3f1213fa05d7196b954e230abad9/"
FILES = {       # name on disk: sha256
    ASR + ".tar.bz2": "c8676e5ff9ac2a85296e53ee0fd4d5fb1db6770e7a7647166eeafe349ade6834",
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    MEANING + "/model.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    MEANING + "/tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}
ELSEWHERE = {MEANING + "/model.onnx": _HF + "onnx/model_quantized.onnx",
             MEANING + "/tokenizer.json": _HF + "tokenizer.json"}


def missing(home: Path = HOME) -> bool:
    return any(not (home / name.removesuffix(".tar.bz2")).exists() for name in FILES)


def ensure(home: Path = HOME) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    for name, want in FILES.items():
        final = home / name.removesuffix(".tar.bz2")
        if final.exists():
            continue
        print(f"Downloading {name} (first run only)...")
        tmp = home / (name + ".part")
        tmp.parent.mkdir(exist_ok=True)
        urllib.request.urlretrieve(ELSEWHERE.get(name, BASE + name), tmp)
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != want:
            tmp.unlink()
            raise RuntimeError(f"{name} does not match its expected hash; not using it")
        if name.endswith(".tar.bz2"):
            staging = home / (final.name + ".unpack")
            with tarfile.open(tmp) as t:
                t.extractall(staging, filter="data")
            (staging / final.name).rename(final)
            staging.rmdir()
            tmp.unlink()
        else:
            tmp.rename(final)
    return home
