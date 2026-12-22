"""Microphone -> live transcript, entirely on this PC, with an endpointer that knows grammar.

A fixed silence timeout has to be long enough for the slowest pause. Here the decider is asked
at every pause whether the words so far already form a complete command: if so we act after
about 200 ms; if the sentence is dangling ("open the...") we wait much longer.
"""
from __future__ import annotations

import collections
import queue
import threading
from pathlib import Path
from typing import Protocol

import numpy as np
import sherpa_onnx

from .models import ASR

RATE_IN = 24000                 # what the Realtime API takes
BLOCK = 768                     # 32 ms at 24 kHz = 512 samples at 16 kHz, one VAD window
MS = 32
COMPLETE, NORMAL, DANGLING = 200, 550, 1200     # ms of silence that ends an utterance
LAST_WORDS = {"and", "then", "the", "a", "an", "to", "my", "open", "in", "on", "of", "for", "with", "it's",
              "set", "go", "make", "um", "uh", "or", "from", "at", "is", "that", "this"}
_n = np.arange(-24, 25)
_FIR = (np.sinc(_n / 1.5 * 0.92) * np.hamming(49)).astype(np.float32)     # keeps < 7.4 kHz
_FIR /= _FIR.sum()


class Listener(Protocol):
    def on_start(self) -> None: ...
    def on_audio(self, pcm: bytes) -> None: ...
    def on_partial(self, text: str) -> None: ...
    def is_complete(self, text: str) -> bool: ...
    def on_final(self, text: str, silence_ms: float) -> None: ...
    def on_level(self, level: float) -> None: ...


class Ears:
    def __init__(self, home: Path, listener: Listener):
        d = home / ASR
        self.asr = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(d / "tokens.txt"), encoder=str(d / "encoder.onnx"), decoder=str(d / "decoder.onnx"),
            joiner=str(d / "joiner.onnx"), num_threads=2)
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(home / "silero_vad.onnx")
        cfg.silero_vad.threshold = 0.5
        cfg.silero_vad.min_silence_duration = 0.05      # raw signal; the timing decisions are ours
        cfg.silero_vad.min_speech_duration = 0.1
        cfg.sample_rate = 16000
        self.vad_cfg = cfg
        self.listener = listener
        self.queue: queue.Queue = queue.Queue(maxsize=300)
        self.mic = None
        self.reset()
        threading.Thread(target=self._loop, daemon=True, name="ears").start()

    # ---- microphone ----
    def start(self) -> None:
        import sounddevice as sd
        if self.mic:
            return
        kw = dict(samplerate=RATE_IN, channels=1, dtype="int16", blocksize=BLOCK, latency="low",
                  callback=self._heard)
        try:
            api = next(a for a in sd.query_hostapis() if "WASAPI" in a["name"])
            mic = sd.InputStream(device=api["default_input_device"],
                                 extra_settings=sd.WasapiSettings(auto_convert=True), **kw)
        except (StopIteration, sd.PortAudioError, ValueError):
            mic = sd.InputStream(**kw)
        self.queue.put("reset")
        mic.start()
        self.mic = mic

    def stop(self) -> None:
        mic, self.mic = self.mic, None
        if mic:
            mic.stop()
            mic.close()
        self.queue.put("reset")

    def _heard(self, data, frames, when, status) -> None:
        try:
            self.queue.put_nowait(data[:, 0].copy())
        except queue.Full:
            pass

    def _loop(self) -> None:
        while True:
            item = self.queue.get()
            if isinstance(item, str):
                self.reset()
            else:
                self.feed(item)

    # ---- recognition ----
    def reset(self) -> None:
        self.vad = sherpa_onnx.VoiceActivityDetector(self.vad_cfg, buffer_size_in_seconds=30)
        self.tail = np.zeros(48, np.float32)
        self.preroll: collections.deque = collections.deque(maxlen=20)     # 640 ms, so first words survive
        self.stream = None
        self.text = ""

    def feed(self, pcm: np.ndarray) -> None:
        """One 32 ms block. Tests call this directly with recorded audio."""
        x = pcm.astype(np.float32) / 32768
        padded = np.concatenate([self.tail, x])
        self.tail = padded[-48:]
        low = np.convolve(padded, _FIR, "valid")
        y = np.interp(np.arange(512) * 1.5, np.arange(BLOCK), low).astype(np.float32)
        self.vad.accept_waveform(y)
        while not self.vad.empty():
            self.vad.pop()
        talking = self.vad.is_speech_detected()
        self.listener.on_level(float(np.sqrt(np.mean(x * x))))

        if self.stream is None:
            self.preroll.append((pcm, y))
            if not talking:
                return
            self.stream, self.text = self.asr.create_stream(), ""
            self.quiet, self.length, self.flushed, self.limit = 0, 0, False, NORMAL
            self.stream.accept_waveform(16000, np.zeros(4800, np.float32))
            self.listener.on_start()
            for p, q in self.preroll:
                self.listener.on_audio(p.tobytes())
                self.stream.accept_waveform(16000, q)
            self.preroll.clear()
        else:
            self.listener.on_audio(pcm.tobytes())
            self.stream.accept_waveform(16000, y)
        self._decode()
        self.length += MS

        if talking:
            self.quiet, self.flushed = 0, False
        else:
            self.quiet += MS
        too_long = self.length > 30000
        if (self.quiet >= COMPLETE or too_long) and not self.flushed:
            # The recogniser holds back about a second waiting for context. Hand it silence now
            # rather than living through it.
            self.stream.accept_waveform(16000, np.zeros(19200, np.float32))
            self._decode()
            self.flushed = True
            self.limit = self._patience()
        if too_long or (self.flushed and self.quiet >= self.limit):
            text, quiet = self.text, self.quiet
            self.stream, self.text = None, ""
            self.listener.on_final(text, quiet)

    def _decode(self) -> None:
        while self.asr.is_ready(self.stream):
            self.asr.decode_stream(self.stream)
        text = self.asr.get_result(self.stream).strip()
        if text != self.text:
            self.text = text
            self.listener.on_partial(text)

    def _patience(self) -> int:
        words = self.text.lower().strip(" .,?!").split()
        if words and words[-1] in LAST_WORDS:
            return DANGLING
        return COMPLETE if self.listener.is_complete(self.text) else NORMAL
