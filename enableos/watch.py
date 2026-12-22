"""Listens for Windows' own "something changed" signals about the active window.

It reads nothing and sends nothing: it only lets the rest of the app know when a description of the
screen is out of date, and when the screen has gone quiet after an action.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes as w

from . import win32

_PROC = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
# window switched; created..focused; state, name, description, value changed. Not: moved, caret, cursor.
_RANGES = ((0x0003, 0x0003), (0x8000, 0x8005), (0x800A, 0x800A), (0x800C, 0x800E))
_signal = threading.Condition()
count = 0               # goes up with every change
_last = 0.0
_thread: threading.Thread | None = None


def start() -> None:
    global _thread
    if not _thread:
        _thread = threading.Thread(target=_run, daemon=True, name="watch")
        _thread.start()


def _heard(hook, event, hwnd, obj, child, thread, ms) -> None:
    global count, _last
    if obj in (-8, -9) or not hwnd:         # text caret, mouse cursor
        return
    if event != 0x0003 and win32.user32.GetAncestor(w.HWND(hwnd), 2) != win32.foreground():
        return
    with _signal:
        count += 1
        _last = time.monotonic()
        _signal.notify_all()


_callback = _PROC(_heard)       # must outlive the hooks


def _run() -> None:
    u = win32.user32
    u.SetWinEventHook.restype = w.HANDLE
    u.SetWinEventHook.argtypes = [w.DWORD, w.DWORD, w.HMODULE, _PROC, w.DWORD, w.DWORD, w.DWORD]
    u.GetAncestor.restype = w.HWND
    u.GetAncestor.argtypes = [w.HWND, w.UINT]
    for lo, hi in _RANGES:
        u.SetWinEventHook(lo, hi, None, _callback, 0, 0, 2)      # ignore our own windows
    msg = w.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.DispatchMessageW(ctypes.byref(msg))


def wait_change(since: int, timeout: float) -> bool:
    with _signal:
        return _signal.wait_for(lambda: count != since, timeout)


def wait_quiet(gap: float = 0.05, limit: float = 0.25) -> None:
    """Returns once nothing has changed for `gap`, so a half-drawn dialog is not described."""
    end = time.monotonic() + limit
    while (now := time.monotonic()) < end and now - _last < gap:
        time.sleep(min(gap - (now - _last), end - now) + 0.001)
