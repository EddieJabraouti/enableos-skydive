"""Fetches the two small local speech models once, checked against pinned hashes."""
from __future__ import annotations

import hashlib
import os
import tarfile
import urllib.request
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
ASR = "sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06"
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EnableOS" / "models"
FILES = {
    ASR + ".tar.bz2": "c8676e5ff9ac2a85296e53ee0fd4d5fb1db6770e7a7647166eeafe349ade6834",
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
}


def ensure(home: Path = HOME) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    for name, want in FILES.items():
        final = home / name.removesuffix(".tar.bz2")
        if final.exists():
            continue
        print(f"Downloading {name} (first run only)...")
        tmp = home / (name + ".part")
        urllib.request.urlretrieve(BASE + name, tmp)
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
