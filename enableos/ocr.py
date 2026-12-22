"""Reads text off the active window with the recogniser built into Windows. Nothing leaves the PC.

For apps that expose no controls (Steam, many games): the model still gets numbered, clickable text.
"""
from __future__ import annotations

import asyncio
import threading

from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

_local = threading.local()
Rect = tuple[int, int, int, int]


def read(pixels: bytes, width: int, height: int, left: int, top: int) -> list[tuple[str, Rect]]:
    """`pixels` is BGRA, with its top-left corner at (left, top) on the desktop."""
    if not hasattr(_local, "engine"):
        _local.engine = OcrEngine.try_create_from_user_profile_languages()
        _local.loop = asyncio.new_event_loop()
    if not _local.engine:       # no language pack with text recognition installed
        return []
    writer = DataWriter()
    writer.write_bytes(pixels)
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8,
                                                    width, height)

    async def recognise():
        return await _local.engine.recognize_async(bitmap)
    lines = []
    for line in _local.loop.run_until_complete(recognise()).lines:
        words = [(w.text, w.bounding_rect) for w in line.words]
        lines += split([(t, (r.x, r.y, r.x + r.width, r.y + r.height)) for t, r in words])
    return [(t, (round(l) + left, round(a) + top, round(r) + left, round(b) + top)) for t, (l, a, r, b) in lines]


def split(words: list[tuple[str, tuple]]) -> list[tuple[str, tuple]]:
    """One visual line often holds several labels ("STORE   LIBRARY"); a wide gap separates them."""
    out: list[tuple[str, tuple]] = []
    for text, (l, t, r, b) in words:
        if out:
            prev, (pl, pt, pr, pb) = out[-1]
            if l - pr < 0.9 * max(b - t, pb - pt):
                out[-1] = (f"{prev} {text}", (pl, min(pt, t), r, max(pb, b)))
                continue
        out.append((text, (l, t, r, b)))
    return out
