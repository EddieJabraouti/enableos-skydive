"""Watches ordinary use of the PC and grows the graph. Everything stays on this PC, and no model is involved.

It steps aside while the user is talking to the agent or the agent is working. It never looks at what is typed. It notes
which app, page or folder is in front, and the names of buttons, tabs and menu items pressed; never list rows, links or
text, which can be messages and names of people.
"""
from __future__ import annotations

import ctypes
import logging
import re
import threading
import time
from ctypes import wintypes

from . import places, screen, win32
from .graph import Graph, site, tidy_title

log = logging.getLogger(__name__)
PRESSABLE = {50000, 50002, 50003, 50011, 50013, 50019, 50031}      # button, checkbox, combobox, menu item, radio, tab
SENSITIVE = re.compile(r"\b(?:bank(?:ing)?|log ?in|sign ?in|signin|password|passwords|2fa|verification|checkout|payment|billing|paypal|wallet|"
                       r"credit card|health|medical|patient|therapy|clinic|porn\w*|xxx|onlyfans|dating|tinder)\b", re.I)
VAULTS = re.compile(r"1password|bitwarden|keepass|lastpass|dashlane|nordpass|protonpass|enpass|credential|lockapp|logonui", re.I)
SEARCHES = re.compile(r"[?&](?:q|query|search|search_query|p|text)=", re.I)
LOOK, AWAY, GIVE_UP = 1.0, 5.0, 6       # seconds between looks, idle seconds before it dozes, nameless clicks before it stops asking


class _Last(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


def idle() -> float:
    l = _Last(ctypes.sizeof(_Last))
    win32.user32.GetLastInputInfo(ctypes.byref(l))
    return ((win32.kernel32.GetTickCount() & 0xFFFFFFFF) - l.time & 0xFFFFFFFF) / 1000


def full_screen(h: int) -> bool:
    """Games. Asking what is under every click could make them stutter."""
    r = wintypes.RECT()
    win32.user32.GetWindowRect(wintypes.HWND(h), ctypes.byref(r))
    return r.left <= 0 and r.top <= 0 and r.right >= win32.user32.GetSystemMetrics(0) and r.bottom >= win32.user32.GetSystemMetrics(1)


def allowed(p: places.Place | None) -> bool:
    return bool(p) and p.kind not in ("private", "shell") and not VAULTS.search(p.exe) \
        and not SENSITIVE.search(re.sub(r"[/._-]+", " ", f"{p.about} {p.target}"))


def stable(url: str) -> str:
    """The address, or "" for one that is not a place to go back to, such as search results."""
    u = url.partition("#")[0]
    return "" if SEARCHES.search(u) or len(u) > 300 else u


def button_at(x: int, y: int, exe: str) -> str:
    """The name of the button under the mouse, or ""."""
    if win32.exe(win32.user32.GetAncestor(win32.user32.WindowFromPoint(win32.w.POINT(x, y)), 2) or 0) != exe:
        return ""           # the taskbar, or another window
    kinds = PRESSABLE - {50019} if exe in places.BROWSERS else PRESSABLE        # browser tabs are named after pages
    try:
        uia = screen._uia()
        el, walker = uia.ElementFromPoint(win32.w.POINT(x, y)), uia.ControlViewWalker
        for _ in range(3):
            if not el or el.CurrentIsPassword:
                return ""
            if el.CurrentControlType in kinds:
                name = " ".join((el.CurrentName or "").split())
                ok = 1 < len(name) <= 40 and "@" not in name and sum(c.isdigit() for c in name) < 3 and not SENSITIVE.search(name)
                return name if ok else ""
            el = walker.GetParentElement(el)
    except Exception:
        pass
    return ""


class Habits:
    """`busy()` is true while the user is dealing with the agent, or the agent is using the PC."""

    def __init__(self, graph: Graph, catalog, busy):
        self.graph, self.catalog, self.busy = graph, catalog, busy
        self.here = ""              # the app or website now in front
        self.seen: places.Place | None = None
        self.counted = False
        self.blind: dict[str, int] = {}     # apps that do not name their buttons
        self.over = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="habits").start()

    def _run(self) -> None:
        u = win32.user32
        left = 2 if u.GetSystemMetrics(23) else 1
        was, look, pressed, resumed, paused, checked = True, 0.0, 0.0, True, self.graph.paused, 0.0
        while not self.over.wait(0.2 if paused or idle() > AWAY else 0.015):
            now = time.monotonic()
            try:
                if now - checked > 1:
                    paused, checked = self.graph.paused, now
                if paused or self.busy() or now - win32.last_injected < 1:
                    was = resumed = True
                    continue
                if now - look >= LOOK and idle() < AWAY:
                    look = now
                    self._look(count=not resumed)
                    resumed = False
                down = bool(u.GetAsyncKeyState(left) & 0x8000)
                edge, was = down and not was, down
                if edge and now - pressed > 0.25 and self._pressed():
                    pressed = now
            except Exception:
                log.debug("habits", exc_info=True)

    def _look(self, count: bool = True) -> None:
        """A place counts once it has stayed in front for two looks, so passing through is not a visit."""
        h = win32.foreground()
        if win32.exe(h) == places.ROBLOX:       # finding out which game means reading its log; not every second
            p = places.Place("app", "Roblox Player", "Roblox", places.ROBLOX)
        else:
            p = places.current(self.catalog, time.time())
        if not allowed(p):
            self.here, self.seen = "", None
            return
        self.here = site(p.target) if p.kind == "url" else p.exe
        if p != self.seen:
            self.seen, self.counted = p, not count      # where the agent left things is not the user's doing
            return
        if self.counted:
            return
        self.counted = True
        if p.kind == "url":
            page = stable(p.target)
            deep = page and page.rstrip("/").count("/") > 2
            self.graph.visit(self.here, self.here.rsplit(".", 1)[0], f"https://{site(p.target)}/", page if deep else "",
                             tidy_title(win32.title(h)))
        elif p.kind == "folder":
            self.graph.visit(self.here, "File Explorer", "", p.target, p.about)
        else:
            self.graph.visit(self.here, p.target or p.exe.removesuffix(".exe"), p.target)

    def _pressed(self) -> bool:
        h = win32.foreground()
        if not self.here or not h or win32.is_mine(h) or self.blind.get(self.here, 0) >= GIVE_UP or full_screen(h) \
                or not self.seen or win32.exe(h) != self.seen.exe:
            return False
        name = button_at(*win32.cursor(), win32.exe(h))
        self.blind[self.here] = 0 if name else self.blind.get(self.here, 0) + 1
        if name:
            self.graph.press(self.here, win32.exe(h), name)
        return True
