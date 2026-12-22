"""The screen as text, with the working-out already done.

Windows UI Automation gives every control's name, type, state and position, so the model picks
`[12] button "Library"` and we already know where that is. Around that list the code answers what the
model would otherwise have to reason out: what has focus, what changed, and what the user likely meant.
"""
from __future__ import annotations

import base64
import ctypes
import io
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field

import comtypes
import comtypes.client
from rapidfuzz import fuzz

from . import win32
from .catalog import squash, words

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

TYPES = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50007: "item",
         50011: "menuitem", 50013: "radio", 50019: "tab", 50024: "treeitem", 50031: "button", 50030: "document",
         50029: "row", 50015: "slider"}
TEXT = 50020
CONTROLS, TEXT_CHARS = 200, 6000        # budget per screen; anything cut is counted, never silent
SPARSE = 8                              # fewer items than this and the app is not really telling us anything
CHROME = {"system", "minimize", "minimise", "maximize", "maximise", "restore", "close"}
STOPWORDS = set("the a an my this that it to in on of for and then with please click press select open choose go tap "
                "hit button link tab icon menu item".split())
_local = threading.local()
_awake: set[int] = set()


def _uia():
    if not hasattr(_local, "uia"):
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass    # this thread already chose a mode
        _local.uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        try:
            # A press that opens a dialog may not return until it closes; do not wait for that.
            _local.uia.QueryInterface(U.IUIAutomation2).TransactionTimeout = 3000
        except comtypes.COMError:
            pass
    return _local.uia


@dataclass
class Element:
    kind: str
    name: str
    rect: tuple[int, int, int, int]
    ref: object = None
    state: str = ""         # what a glance would tell you: focused, checked, current value...

    def line(self) -> str:
        return f'{self.kind} "{self.name}"' + (f" ({self.state})" if self.state else "")


@dataclass
class Snapshot:
    title: str = ""
    exe: str = ""
    elements: list[Element] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    body: list[int | str] = field(default_factory=list)     # reading order: element ids and plain text
    cut: int = 0
    ocr: bool = False
    locked: bool = False    # runs as administrator, so Windows ignores us
    hwnd: int = 0
    rect: tuple = ()

    def text(self, said: str = "", before: "Snapshot | None" = None) -> str:
        lines = [f"Active window: {self.title or 'desktop'}" + (f" ({self.exe})" if self.exe else "")]
        if before is not None:
            lines.append("Since your last step: " + self.changes(before))
        if likely := self.likely(said):
            lines.append("Named by the user, probably: " + ", ".join(f"[{i}]" for i in likely))
        if self.ocr:
            lines.append("(this app hides its controls; these are words read off the screen, clickable by number)")
        body = self.body or range(len(self.elements))
        lines += [f"[{x}] {self.elements[x].line()}" if isinstance(x, int) else f"  {x}" for x in body]
        if self.locked:
            lines.append("(this app runs as administrator, so it cannot be controlled; tell the user)")
        elif not self.elements and self.exe:
            lines.append("(nothing readable here; use look, then click_at)")
        if self.cut:
            lines.append(f"({self.cut} more items not listed; scroll or look if you need them)")
        if self.others:
            lines.append("Other windows: " + "; ".join(self.others))
        return "\n".join(lines)

    def lines(self) -> list[str]:
        return [self.elements[x].line() if isinstance(x, int) else x for x in self.body]

    def changes(self, before: "Snapshot") -> str:
        """What a person would notice, so the model need not compare two screens."""
        if self.hwnd != before.hwnd:
            return f"a different window is active, was {before.title or 'desktop'}"
        old, new = before.lines(), self.lines()
        was, now = set(old), set(new)
        added, gone = [x for x in new if x not in was], [x for x in old if x not in now]
        parts = [f"title was {before.title}"] if self.title != before.title else []
        if len(added) > 25 and len(added) > len(new) / 2:
            parts.append("most of the content is new")
        else:
            # The same control in a new state is one change, not an arrival and a departure.
            bare = lambda x: x.split('" (')[0].rstrip('"')
            kept = {bare(x) for x in added} & {bare(x) for x in gone}
            now_ = [x for x in added if bare(x) in kept]
            added = [x for x in added if bare(x) not in kept]
            gone = [x for x in gone if bare(x) not in kept]
            for label, items in (("new", added), ("gone", gone), ("now", now_)):
                if items:
                    more = f" and {len(items) - 6} more" if len(items) > 6 else ""
                    parts.append(f"{label}: " + ", ".join(x[:80] for x in items[:6]) + more)
        return "; ".join(parts) or "nothing visible changed, so it may not have worked"

    def likely(self, said: str) -> list[int]:
        """Items whose name the user actually spoke. Only a hint: the model still decides."""
        spoken = [w for w in words(said) if w not in STOPWORDS]
        if not spoken:
            return []
        found = []
        for i, e in enumerate(self.elements):
            name = [w for w in words(e.name) if w not in STOPWORDS]
            if not name or len("".join(name)) < 3 or len(name) > 8:
                continue
            hits = sum(any(w == s or (len(w) > 4 and fuzz.ratio(w, s) >= 85) for s in spoken) for w in name)
            if hits == len(name) or squash(" ".join(name)) in squash(" ".join(spoken)):
                found.append((-len(name), i))
            elif hits >= 2 and hits >= len(name) / 2:
                found.append((0, i))
        found.sort()
        return [i for rank, i in found if rank == found[0][0]][:4]


def snapshot() -> Snapshot:
    h = win32.foreground()
    snap = Snapshot()
    if h and not win32.is_mine(h):
        r = wintypes.RECT()
        win32.user32.GetWindowRect(wintypes.HWND(h), ctypes.byref(r))
        snap = Snapshot(win32.title(h)[:120], win32.exe(h), hwnd=h, rect=(r.left, r.top, r.right, r.bottom),
                        locked=win32.elevated(h))
    snap.others = [win32.title(o)[:60] for o in win32.windows() if o != h][:12]
    if snap.exe:
        try:
            _read_controls(snap)
            if h not in _awake and win32.class_name(h).startswith(("Chrome_WidgetWin", "Mozilla")):
                # Browsers and Electron apps start describing a page only once someone asks. Ask twice.
                _awake.add(h)
                time.sleep(0.4)
                snap.elements, snap.body, snap.cut = [], [], 0
                _read_controls(snap)
        except comtypes.COMError:
            pass    # the window closed or refuses automation
        if sum(isinstance(x, str) or snap.elements[x].name.lower() not in CHROME for x in snap.body) < SPARSE:
            _read_pixels(snap)
    return snap


def settled(before: Snapshot, stop: threading.Event, patience: float = 0.7) -> Snapshot:
    """The screen once the last action shows up on it, so the model never has to guess a wait."""
    end = time.monotonic() + patience
    while True:
        stop.wait(0.12)
        snap = snapshot()
        if stop.is_set() or time.monotonic() > end or snap.hwnd != before.hwnd or snap.title != before.title \
                or snap.lines() != before.lines():
            return snap


def _request(uia):
    if not hasattr(_local, "query"):
        req = uia.CreateCacheRequest()
        for p in (U.UIA_NamePropertyId, U.UIA_ControlTypePropertyId, U.UIA_BoundingRectanglePropertyId,
                  U.UIA_IsEnabledPropertyId, U.UIA_HasKeyboardFocusPropertyId, U.UIA_IsPasswordPropertyId,
                  U.UIA_ValueValuePropertyId, U.UIA_ToggleToggleStatePropertyId,
                  U.UIA_SelectionItemIsSelectedPropertyId, U.UIA_ExpandCollapseExpandCollapseStatePropertyId):
            req.AddProperty(p)
        kinds = uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, TEXT)
        for t in TYPES:
            kinds = uia.CreateOrCondition(kinds, uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, t))
        _local.query = req, uia.CreateAndCondition(
            kinds, uia.CreatePropertyCondition(U.UIA_IsOffscreenPropertyId, False))
    return _local.query


def _state(el, kind: str, name: str) -> str:
    get = el.GetCachedPropertyValue
    out = []
    if el.CachedHasKeyboardFocus:
        out.append("focused")
    if not el.CachedIsEnabled:
        out.append("disabled")
    if kind in ("checkbox", "button", "menuitem") and (t := get(U.UIA_ToggleToggleStatePropertyId)) in (0, 1):
        out.append("on" if t else "off")
    if get(U.UIA_SelectionItemIsSelectedPropertyId):
        out.append("selected")
    if (x := get(U.UIA_ExpandCollapseExpandCollapseStatePropertyId)) in (0, 1):
        out.append("open" if x else "closed")
    if el.CachedIsPassword:
        out.append("password")          # never its value
    elif kind in ("edit", "combobox", "document", "slider"):
        value = " ".join(str(get(U.UIA_ValueValuePropertyId) or "").split())
        if value and value != name:
            out.append(f'contains "{value[:300]}{"..." if len(value) > 300 else ""}"')
        elif kind == "edit":
            out.append("empty")
    return ", ".join(out)


def _read_controls(snap: Snapshot) -> None:
    uia = _uia()
    req, cond = _request(uia)
    # One cross-process call returns everything, properties included.
    found = uia.ElementFromHandle(snap.hwnd).FindAllBuildCache(U.TreeScope_Descendants, cond, req)
    seen, chars, texts = set(), 0, []
    for i in range(min(found.Length, 1500)):
        el = found.GetElement(i)
        r, kind = el.CachedBoundingRectangle, TYPES.get(el.CachedControlType, "text")
        name = " ".join((el.CachedName or "").split())
        rect = (r.left, r.top, r.right, r.bottom)
        if r.right - r.left < 3 or r.bottom - r.top < 3 or (name, rect) in seen:
            continue
        if not name and kind not in ("edit", "document"):
            continue
        seen.add((name, rect))
        if kind == "text":
            if chars + len(name) > TEXT_CHARS:
                snap.cut += 1
            else:
                chars += len(name)
                texts.append((len(snap.body), name, rect))
                snap.body.append(name)
        elif len(snap.elements) >= CONTROLS:
            snap.cut += 1
        else:
            snap.body.append(len(snap.elements))
            snap.elements.append(Element(kind, name[:100], rect, el, _state(el, kind, name)))
    snap.cut += max(0, found.Length - 1500)
    # A button's own label arrives again as text inside it: drop the echo.
    echo = {at for at, name, (l, t, r, b) in texts if any(
        name in e.name and e.rect[0] <= l and e.rect[1] <= t and e.rect[2] >= r and e.rect[3] >= b
        for e in snap.elements)}
    snap.body = [x for at, x in enumerate(snap.body) if at not in echo]


def _read_pixels(snap: Snapshot) -> None:
    import mss

    from . import ocr
    with mss.MSS() as m:
        v = m.monitors[0]
        l, t = max(snap.rect[0], v["left"]), max(snap.rect[1], v["top"])
        r, b = min(snap.rect[2], v["left"] + v["width"]), min(snap.rect[3], v["top"] + v["height"])
        if r - l < 40 or b - t < 40:
            return
        raw = m.grab({"left": l, "top": t, "width": r - l, "height": b - t})
    found = ocr.read(raw, l, t)
    snap.cut += max(0, len(found) - CONTROLS)
    for name, rect in found[:CONTROLS]:
        snap.ocr = True
        snap.body.append(len(snap.elements))
        snap.elements.append(Element("text", name[:200], rect))


def live_center(el: Element, snap: Snapshot) -> tuple[int, int]:
    """Where the item is now, in case the window moved since the snapshot."""
    if el.ref is None:      # read off the pixels: only the window itself can vouch for the position
        r = wintypes.RECT()
        win32.user32.GetWindowRect(wintypes.HWND(snap.hwnd), ctypes.byref(r))
        if win32.foreground() != snap.hwnd or (r.left, r.top, r.right, r.bottom) != snap.rect:
            raise RuntimeError("the window moved or is no longer in front")
        return (el.rect[0] + el.rect[2]) // 2, (el.rect[1] + el.rect[3]) // 2
    try:
        r = el.ref.CurrentBoundingRectangle
        if r.right > r.left and r.bottom > r.top:
            return (r.left + r.right) // 2, (r.top + r.bottom) // 2
    except (comtypes.COMError, AttributeError):
        pass
    raise RuntimeError(f'"{el.name}" is no longer on screen')


def activate(el: Element, double: bool = False, in_explorer: bool = False) -> bool:
    """Presses a control through Windows automation: no mouse, and the window need not be in front.
    False means the control offers no such way in, and nothing was done."""
    if el.ref is None:
        return False
    _uia()
    if not el.ref.CurrentIsEnabled:
        raise RuntimeError(f'"{el.name}" is disabled')
    if el.kind in ("edit", "document"):
        el.ref.SetFocus()
        return True

    def pattern(pid, iface):
        p = el.ref.GetCurrentPattern(pid)
        return p.QueryInterface(iface) if p else None
    invoke = lambda: (p := pattern(U.UIA_InvokePatternId, U.IUIAutomationInvokePattern)) and (p.Invoke, ())
    select = lambda: (p := pattern(U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern)) and (p.Select, ())
    toggle = lambda: (p := pattern(U.UIA_TogglePatternId, U.IUIAutomationTogglePattern)) and (p.Toggle, ())

    def expand():
        p = pattern(U.UIA_ExpandCollapsePatternId, U.IUIAutomationExpandCollapsePattern)
        return p and p.CurrentExpandCollapseState != 3 and (
            p.Collapse if p.CurrentExpandCollapseState == 1 else p.Expand, ())

    def default():
        p = pattern(U.UIA_LegacyIAccessiblePatternId, U.IUIAutomationLegacyIAccessiblePattern)
        return p and p.CurrentDefaultAction and (p.DoDefaultAction, ())
    if double:
        ways = (invoke,)
    elif el.kind in ("tab", "radio") or (in_explorer and el.kind in ("item", "row", "treeitem")):
        ways = (select, invoke, default)        # one click on a file selects it; it must not open it
    elif el.kind == "combobox":
        ways = (expand, invoke, default)
    else:
        ways = (invoke, toggle, select, expand, default)
    for way in ways:
        if found := way():
            try:
                found[0]()
            except comtypes.COMError as e:
                if e.hresult & 0xFFFFFFFF != 0x80131505:    # timed out: it went through and is showing a dialog
                    raise RuntimeError(f'"{el.name}" did not respond') from e
            return True
    return False


def name_at(x: int, y: int) -> str:
    try:
        return _uia().ElementFromPoint(U.tagPOINT(x, y)).CurrentName or ""
    except (comtypes.COMError, ValueError):
        return ""


@dataclass
class Shot:
    data_url: str
    left: int
    top: int
    scale: float


def _middle(hwnd: int) -> tuple[int, int]:
    r = wintypes.RECT()
    if not hwnd or win32.is_mine(hwnd) or win32.user32.IsIconic(hwnd) \
            or not win32.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
        return win32.cursor()
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2


def look() -> Shot:
    """A JPEG of the monitor showing the active window, for what words cannot describe."""
    import mss
    from PIL import Image
    x, y = _middle(win32.foreground())
    with mss.MSS() as m:
        mon = next((d for d in m.monitors[1:] if d["left"] <= x < d["left"] + d["width"]
                    and d["top"] <= y < d["top"] + d["height"]), m.monitors[1])
        raw = m.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    scale = max(1.0, img.width / 1280)
    img = img.resize((round(img.width / scale), round(img.height / scale)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=70)
    return Shot("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), mon["left"], mon["top"], scale)
