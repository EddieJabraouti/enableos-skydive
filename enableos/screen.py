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

from . import watch, win32
from .catalog import squash, words

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

TYPES = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50007: "item",
         50011: "menuitem", 50013: "radio", 50019: "tab", 50024: "treeitem", 50031: "button", 50030: "document",
         50029: "row", 50015: "slider"}
TEXT = 50020
# What holds other things: menu, list, tab strip, toolbar, tree, custom, group, window, pane.
HOLDERS = (50009, 50008, 50018, 50021, 50023, 50025, 50026, 50032, 50033)
POPUPS = {"dialog", "alertdialog", "listbox", "menu"}
AREAS = {"main": "main content", "navigation": "navigation", "complementary": "side panel", "search": "search", "banner": "header"}
CONTROLS, TEXT_CHARS = 200, 6000        # budget per screen; anything cut is counted, never silent
HEAD = "## "                            # starts the line that names a part of the app
SPARSE = 8                              # fewer items than this and the app is not really telling us anything
CHROME = {"system", "minimize", "minimise", "maximize", "maximise", "restore", "close"}
STOPWORDS = set("the a an my this that it to in on of for and then with please click press select open choose go tap "
                "hit button link tab icon menu item".split())
_local = threading.local()
_awake: set[int] = set()
own_bars: set[int] = set()       # blanked out of our captures
own_ghosts: set[int] = set()     # they sit on the very thing we want to read, so lift them out instead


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
    area: str = ""          # the part of the app it is in
    key: tuple = ()         # the identity Windows gives a control
    id: int = -1            # keeps its number for as long as the window stays in front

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
    epoch: int = 0          # numbers from different epochs do not match
    mark: int = 0           # watch.count when this was read

    def __post_init__(self):
        for i, e in enumerate(self.elements):
            if e.id < 0:
                e.id = i

    def under(self, x: int, y: int, label: str = "") -> Element | None:
        """What is at a point: the thing called `label` if it is there, else the smallest one whose name is its own."""
        at = [e for e in self.elements if e.name and e.kind != "document" and e.rect[0] <= x <= e.rect[2] and e.rect[1] <= y <= e.rect[3]]
        at.sort(key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]))
        said = squash(label)
        elsewhere = {e.name for e in self.elements if e not in at}      # a button and its wrapper share a name, and are one thing
        return next((e for e in at if said and squash(e.name) == said), None) or next((e for e in at if e.name not in elsewhere), None)

    def by_id(self, id: int) -> Element | None:
        return next((e for e in self.elements if e.id == id), None)

    def _shown(self, x: int | str) -> str:
        return f"[{self.elements[x].id}] {self.elements[x].line()}" if isinstance(x, int) else f"  {x}"

    def update(self, before: "Snapshot", said: str = "") -> str | None:
        """Only what differs from `before`, which the model still has. None when a full screen is better."""
        if before.epoch != self.epoch or before.hwnd != self.hwnd or self.locked != before.locked:
            return None
        old, new = {before._shown(x) for x in before.body}, {self._shown(x) for x in self.body}
        old_ids, new_ids = {e.id for e in before.elements}, {e.id for e in self.elements}
        lines, where, last = [], "at the top", None
        for x in self.body:
            row = self._shown(x)
            if row not in old:
                if isinstance(x, int) and self.elements[x].id in old_ids:
                    lines.append(f"now {row}")
                    last = None
                else:
                    if last is None:
                        lines.append(f"new, {where}:")
                    lines.append(row)
                    last = row
            else:
                last = None
            if isinstance(x, int):
                where = f"after [{self.elements[x].id}]"
        if gone := [f"[{i}]" for i in sorted(old_ids - new_ids)]:
            lines.append("gone: " + " ".join(gone))
        for x in before.body:
            if isinstance(x, str) and before._shown(x) not in new:
                lines.append(f"gone text: {x[:60]}")
        if self.title != before.title:
            lines.append(f"title: {self.title}")
        if self.others != before.others:
            lines.append("Other windows: " + "; ".join(self.others))
        if not lines:
            lines.append("nothing visible changed")
        if likely := self.likely(said):
            lines.append("Named by the user, probably: " + ", ".join(f"[{self.elements[i].id}]" for i in likely))
        text = "\n".join(lines)
        return text if len(text) < 0.4 * len(self.text()) else None

    def text(self, said: str = "", before: "Snapshot | None" = None) -> str:
        lines = [f"Active window: {self.title or 'desktop'}" + (f" ({self.exe})" if self.exe else "")]
        if before is not None:
            lines.append("Since your last step: " + self.changes(before))
        if likely := self.likely(said):
            lines.append("Named by the user, probably: " + ", ".join(f"[{self.elements[i].id}]" for i in likely))
        if self.ocr:
            lines.append("(this app hides its controls; these are words read off the screen, clickable by number)")
        body = self.body or range(len(self.elements))
        lines += [self._shown(x) for x in body]
        if self.locked:
            lines.append("(this app runs as administrator, so it cannot be controlled; tell the user)")
        elif not self.elements and self.exe:
            lines.append("(nothing readable here; use look if you have it, then click_at)")
        if self.cut:
            lines.append(f"({self.cut} more items not listed; scroll or look if you need them)")
        if self.others:
            lines.append("Other windows: " + "; ".join(self.others))
        return "\n".join(lines)

    def map(self, shot, room: int = 9000) -> str:
        """The same, with where each thing is in a picture of the window, for a model that looks at both."""
        out = []
        for x in self.body:
            if isinstance(x, str):
                out.append(x if x.startswith(HEAD) else f"  {x[:160]}")
                continue
            e = self.elements[x]
            l, t, r, b = e.rect
            out.append(f"[{e.id}] {e.line()} @{round(((l + r) / 2 - shot.left) / shot.scale)},{round(((t + b) / 2 - shot.top) / shot.scale)}")
        while out and sum(map(len, out)) + len(out) > room:       # long pages lose their plain text first, from the end
            at = next((i for i in range(len(out) - 1, -1, -1) if out[i].startswith("  ")), len(out) - 1)
            del out[at]
        return "\n".join(out)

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


def snapshot(read: bool = True) -> Snapshot:
    """`read` allows reading words off the screen when the app reports nothing."""
    mark = watch.count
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
        if read and sum(not x.startswith(HEAD) if isinstance(x, str) else snap.elements[x].name.lower() not in CHROME for x in snap.body) < SPARSE:
            _read_pixels(snap)
    _number(snap)
    snap.mark = mark
    return snap


_numbers: dict = {}
_epoch = [0, 0]         # current epoch, and the window it belongs to
_numbering = threading.Lock()


def _number(snap: Snapshot) -> None:
    """Gives each control the number it had last time, so an update can refer to what the model already has."""
    with _numbering:
        if _epoch[1] != snap.hwnd or len(_numbers) > 3000:
            _numbers.clear()
            _epoch[:] = _epoch[0] + 1, snap.hwnd
        used = set()
        for e in snap.elements:
            key = e.key or (e.name, e.rect)
            while key in used:
                key = (key, "again")
            used.add(key)
            e.id = _numbers.setdefault(key, len(_numbers))
        snap.epoch = _epoch[0]


def _unfocused(snap: Snapshot) -> list[str]:
    return [x.replace(" (focused)", "").replace("(focused, ", "(") for x in snap.lines()]


def settled(before: Snapshot, stop: threading.Event, patience: float = 0.7) -> Snapshot:
    """The screen once the last action shows up on it, so the model never has to guess a wait."""
    end = time.monotonic() + patience
    stop.wait(0.03)
    while True:
        watch.wait_quiet()
        snap = snapshot()
        # Focus moves the instant something is pressed; what the press does comes after.
        if stop.is_set() or time.monotonic() >= end or snap.hwnd != before.hwnd or snap.title != before.title \
                or _unfocused(snap) != _unfocused(before):
            return snap
        watch.wait_change(snap.mark, 0.12)      # apps that signal are caught at once, others by looking again


def _request(uia):
    if not hasattr(_local, "query"):
        req = uia.CreateCacheRequest()
        for p in (U.UIA_NamePropertyId, U.UIA_ControlTypePropertyId, U.UIA_BoundingRectanglePropertyId,
                  U.UIA_AriaRolePropertyId, U.UIA_RuntimeIdPropertyId, U.UIA_IsEnabledPropertyId, U.UIA_HasKeyboardFocusPropertyId, U.UIA_IsPasswordPropertyId,
                  U.UIA_ValueValuePropertyId, U.UIA_ToggleToggleStatePropertyId,
                  U.UIA_SelectionItemIsSelectedPropertyId, U.UIA_ExpandCollapseExpandCollapseStatePropertyId):
            req.AddProperty(p)
        kinds = uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, TEXT)
        for t in (*TYPES, *HOLDERS):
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


def _area(el, name: str) -> str:
    """What a person would call this part of the app, or "" when it is only there for layout."""
    role = (el.GetCachedPropertyValue(U.UIA_AriaRolePropertyId) or "").lower()
    if role in POPUPS or el.CachedControlType == 50009:
        return f"popup: {name}" if name else "popup"
    if role in ("article", "listitem", "row", "generic", "text", "img"):       # one message or card, not a part of the app
        return ""
    return name[:60] or AREAS.get(role, "")


def _read_controls(snap: Snapshot) -> None:
    uia = _uia()
    req, cond = _request(uia)
    # One cross-process call returns everything, properties included.
    found = uia.ElementFromHandle(snap.hwnd).FindAllBuildCache(U.TreeScope_Descendants, cond, req)
    seen, chars, texts = set(), 0, []
    inside, told = [], ""       # the parts of the app we are in, outermost first; things arrive in tree order
    for i in range(min(found.Length, 2500)):
        el = found.GetElement(i)
        r, kind = el.CachedBoundingRectangle, TYPES.get(el.CachedControlType, "text")
        name = " ".join((el.CachedName or "").split())
        rect = (r.left, r.top, r.right, r.bottom)
        middle = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        while inside and not (inside[-1][1][0] <= middle[0] <= inside[-1][1][2] and inside[-1][1][1] <= middle[1] <= inside[-1][1][3]):
            inside.pop()
        if el.CachedControlType in HOLDERS:
            if r.right > r.left and r.bottom > r.top and (area := _area(el, name)):
                inside.append((area, rect))
            continue
        if r.right - r.left < 3 or r.bottom - r.top < 3 or (name, rect, kind == "text") in seen:
            continue
        if not name and kind not in ("edit", "document"):
            continue
        seen.add((name, rect, kind == "text"))        # a heading and the link inside it look alike: keep the link
        area = " > ".join(dict.fromkeys(a for a, _ in inside[-2:]))
        if area != told and (kind == "text" or len(snap.elements) < CONTROLS):
            told = area
            snap.body.append(f"{HEAD}{area or 'rest of the window'}")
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
            snap.elements.append(Element(kind, name[:100], rect, el, _state(el, kind, name),
                                         area, tuple(el.GetCachedPropertyValue(U.UIA_RuntimeIdPropertyId) or ())))
    snap.cut += max(0, found.Length - 2500)
    # A button's own label arrives again as text inside it: drop the echo.
    echo = {at for at, name, (l, t, r, b) in texts if any(
        name in e.name and e.rect[0] <= l and e.rect[1] <= t and e.rect[2] >= r and e.rect[3] >= b
        for e in snap.elements)}
    body = [x for at, x in enumerate(snap.body) if at not in echo]
    head = lambda x: isinstance(x, str) and x.startswith(HEAD)
    snap.body = [x for at, x in enumerate(body) if not head(x) or (at + 1 < len(body) and not head(body[at + 1]))]


def grab(m, area: dict) -> tuple[tuple[int, int], bytes]:
    """The pixels of `area` as BGRA, without EnableOS itself in them."""
    u = win32.user32
    ghosts = [wintypes.HWND(h) for h in own_ghosts if u.IsWindowVisible(h)]
    for h in ghosts:
        u.SetWindowDisplayAffinity(h, 0x11)
    if ghosts:
        time.sleep(0.035)       # the desktop needs a frame or two to redraw without them
    try:
        raw = m.grab(area)
    finally:
        for h in ghosts:
            u.SetWindowDisplayAffinity(h, 0)
    width, height = raw.size
    pixels = bytearray(raw.bgra)
    for h in own_bars:
        r = wintypes.RECT()
        if not u.IsWindowVisible(h) or not u.GetWindowRect(wintypes.HWND(h), ctypes.byref(r)):
            continue
        l, right = max(0, r.left - area["left"]), min(width, r.right - area["left"])
        if right > l:
            for y in range(max(0, r.top - area["top"]), min(height, r.bottom - area["top"])):
                pixels[(y * width + l) * 4:(y * width + right) * 4] = bytes((right - l) * 4)
    return (width, height), bytes(pixels)


def _read_pixels(snap: Snapshot) -> None:
    import mss

    from . import ocr
    with mss.MSS() as m:
        v = m.monitors[0]
        l, t = max(snap.rect[0], v["left"]), max(snap.rect[1], v["top"])
        r, b = min(snap.rect[2], v["left"] + v["width"]), min(snap.rect[3], v["top"] + v["height"])
        if r - l < 40 or b - t < 40:
            return
        size, pixels = grab(m, {"left": l, "top": t, "width": r - l, "height": b - t})
    found = ocr.read(pixels, *size, l, t)
    snap.cut += max(0, len(found) - CONTROLS)
    for name, rect in found[:CONTROLS]:
        snap.ocr = True
        snap.body.append(len(snap.elements))
        snap.elements.append(Element("text", name[:200], rect))


def words_at(x: int, y: int) -> str:
    """The line of text under a point, for apps that draw their own controls."""
    import mss

    from . import ocr
    l, t, w, h = x - 220, y - 40, 440, 80
    with mss.MSS() as m:
        size, pixels = grab(m, {"left": l, "top": t, "width": w, "height": h})
    for name, (a, b, c, d) in ocr.read(pixels, *size, l, t):
        if a - 14 <= x <= c + 14 and b - 10 <= y <= d + 10:
            return name[:100]
    return ""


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
    if el.kind in ("item", "row", "treeitem") and not double:
        if el.ref.CurrentFrameworkId == "Qt":
            return False        # Qt highlights the entry but keeps acting on the old one; only a real click moves both
        # A click on a list entry selects it. Some apps accept "invoke" here and then do nothing at all.
        p = pattern(U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern)
        if p:
            try:
                p.Select()
                if in_explorer or p.CurrentIsSelected:
                    return True
            except comtypes.COMError:
                pass        # not selectable after all; press it instead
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


def is_web(h: int) -> bool:
    """A browser, or an app built like one, such as Discord."""
    return win32.class_name(h).startswith(("Chrome_WidgetWin", "Mozilla"))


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
    size: tuple = ()
    hwnd: int = 0
    tiny: object = None     # a small copy, to tell whether anything changed
    image: object = None    # the picture itself, for reading text on this PC


def _share(a, b) -> float:
    """How much of two small pictures differs in any colour: equally bright yellow and green are not the same."""
    from PIL import ImageChops
    d = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).split()
    counts = ImageChops.lighter(ImageChops.lighter(d[0], d[1]), d[2]).histogram()
    return sum(counts[13:]) / sum(counts)


def difference(a: Shot, b: Shot) -> float:
    """The share of the picture that changed, from 0 to 1."""
    if a.tiny is None or b.tiny is None or a.tiny.size != b.tiny.size:
        return 1.0
    return _share(a.tiny, b.tiny)


def marked(a: Shot, b: Shot, points: list, least: int = 20) -> bool:
    """Did a stroke leave anything? A thin line is lost in the small copies, so this looks at the picture itself, around the stroke."""
    if a.image is None or b.image is None or a.image.size != b.image.size or not a.size:
        return False
    from PIL import ImageChops
    k = a.image.width / a.size[0]
    xs, ys = [p[0] * k for p in points], [p[1] * k for p in points]
    box = max(0, int(min(xs)) - 6), max(0, int(min(ys)) - 6), min(a.image.width, int(max(xs)) + 7), min(a.image.height, int(max(ys)) + 7)
    if box[0] >= box[2] or box[1] >= box[3]:
        return False
    d = ImageChops.difference(a.image.convert("RGB").crop(box), b.image.convert("RGB").crop(box)).convert("L").point(lambda v: 255 * (v > 30))
    return d.histogram()[255] > least


def moved(a: Shot, b: Shot, x: float, y: float) -> bool:
    """Whether the thing at (x, y) in picture `a` is no longer there in `b`."""
    if a.tiny is None or b.tiny is None or a.tiny.size != b.tiny.size or not a.size:
        return False
    k = a.tiny.width / a.size[0]
    box = (max(0, round((x - 60) * k)), max(0, round((y - 24) * k)), min(a.tiny.width, round((x + 60) * k) + 1),
           min(a.tiny.height, round((y + 24) * k) + 1))
    if box[0] >= box[2] or box[1] >= box[3]:
        return False
    return _share(a.tiny.crop(box), b.tiny.crop(box)) > 0.06


def find_text(shot: Shot, text: str) -> list[tuple[int, int, int, int]]:
    """Where `text` is printed in the picture, read on this PC. Empty when it cannot be read."""
    from . import ocr

    def plain(s: str) -> str:
        return "".join(c for c in s.lower() if c.isalnum())
    want = plain(text)
    if len(want) < 3 or shot.image is None:
        return []
    lines = [(plain(n), box) for n, box in ocr.read(shot.image.convert("RGB").tobytes("raw", "BGRX"), *shot.image.size, 0, 0)]
    exact = [box for n, box in lines if n == want]
    return exact or [(round(a + (c - a) * n.index(want) / len(n)), b, round(a + (c - a) * (n.index(want) + len(want)) / len(n)), d)
                     for n, (a, b, c, d) in lines if want in n]


def look() -> Shot:
    """A JPEG of the active window only, for what words cannot describe."""
    import mss
    from PIL import Image
    h, r = win32.foreground(), wintypes.RECT()
    if not h or win32.is_mine(h) or not win32.user32.GetWindowRect(wintypes.HWND(h), ctypes.byref(r)):
        raise RuntimeError("no window is active")
    with mss.MSS() as m:
        v = m.monitors[0]
        l, t = max(r.left, v["left"]), max(r.top, v["top"])
        right, bottom = min(r.right, v["left"] + v["width"]), min(r.bottom, v["top"] + v["height"])
        if right - l < 10 or bottom - t < 10:
            raise RuntimeError("the active window is not visible")
        size, pixels = grab(m, {"left": l, "top": t, "width": right - l, "height": bottom - t})
    img = Image.frombytes("RGB", size, pixels, "raw", "BGRX")
    scale = max(1.0, max(img.size) / 1280)
    img = img.resize((round(img.width / scale), round(img.height / scale)))
    tiny = img.resize((320, max(1, round(320 * img.height / img.width))))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return Shot("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), l, t, scale, img.size, h, tiny, img)
