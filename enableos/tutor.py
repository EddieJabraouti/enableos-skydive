"""Learns from what the user does by hand right after a request.

It looks only during a lesson: from a spoken request until the user has been idle for a few seconds. Nothing is
hooked, so games and the mouse are not slowed down. It notices that keys were typed, never which ones: the text is
read from the field afterwards, and never from a password field.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from . import places, screen, win32
from .memory import VAGUE, Memory, sound, split, vague
from .places import BROWSERS, Place
from .reflex import clean

log = logging.getLogger(__name__)
FIRST, IDLE, LOADING, LONGEST, MOST = 20.0, 12.0, 60.0, 240.0, 12   # seconds to begin, between actions, while a game loads, total; steps
QUESTION = re.compile(r"^(?:how|what|what's|why|who|when|which|where|did|does|do|is|are|was|tell me|explain)\b")
TEXT_KEYS = [*range(0x30, 0x3A), *range(0x41, 0x5B), 0x20, 0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF, 0xDB, 0xDE]


@dataclass(frozen=True)
class Did:
    what: str           # go | click | type | keys | gap
    exe: str = ""
    name: str = ""
    place: Place | None = None
    button: str = "left"
    double: bool = False


def simplify(items: list[Did]) -> list[Did]:
    """Drops every step that a later destination makes unnecessary."""
    out: list[Did] = []
    for it in items:
        if it.what == "go":
            kind = it.place.kind
            if kind == "roblox":
                out = []
            elif kind in ("url", "folder"):
                out = [x for x in out if x.exe not in (it.exe, "shell")]
            else:
                while out and out[-1].exe == "shell":
                    out.pop()
        out.append(it)
    return out


def to_steps(items: list[Did]) -> list:
    steps = []
    for it in items:
        if it.what == "go" and it.place.kind == "roblox":
            steps.append(["open_place", {"place": it.place.target}])
        elif it.what == "go":
            steps.append(["open", {"target": it.place.target}])
        elif it.what == "click":
            extra = {k: v for k, v in (("button", it.button), ("double", it.double)) if v not in ("left", False)}
            steps.append(["click_when_ready", {"name": it.name, "exe": it.exe, **extra}])
        elif it.what == "type":
            steps.append(["type_text", {"text": it.name}])
        else:
            steps.append(["press_keys", {"keys": it.name}])
    return steps


def describe(items: list[Did]) -> str:
    def one(it):
        if it.what == "go":
            p = it.place
            return "join that Roblox game" if p.kind == "roblox" else f"open {p.target[:60]}"
        return {"click": f'click "{it.name[:40]}"', "type": f'type "{it.name[:30]}"'}.get(it.what, f"press {it.name}")
    return ", then ".join(map(one, items))


def related(said: str, *texts: str) -> bool:
    """Does what the user did have anything to do with what they said? Compared by sound."""
    verb, x = split(said)
    wanted = [sound(x)] if verb else [sound(w) for w in clean(x).split() if w not in screen.STOPWORDS and w not in VAGUE]
    for t in texts:
        s = sound(t)
        if any(len(w) >= 4 and len(s) >= 0.7 * len(w) and fuzz.partial_ratio(w, s) >= 82 for w in wanted):
            return True
    return False


@dataclass
class Lesson:
    said: str
    began: float = field(default_factory=time.time)
    items: list[Did] = field(default_factory=list)
    agent: float = field(default_factory=time.monotonic)        # when the agent last did or said something
    human: float = 0.0
    failed: bool = False
    told: bool = False          # the user was told it failed, so asking about it makes sense
    done: list = field(default_factory=list)
    replayed: int | None = None
    over: threading.Event = field(default_factory=threading.Event)
    replaced: bool = False      # a newer request ended this one
    private: bool = False
    screen_text: str = ""


def words_of(it: Did) -> str:
    return it.place.about if it.what == "go" else it.name


def until_moved_on(said: str, items: list[Did]) -> list[Did]:
    """Cuts what came after the user got what they asked for and turned to another app."""
    if any(i.what == "go" and i.place.kind == "roblox" for i in items):
        return items
    hits = [n for n, i in enumerate(items) if related(said, words_of(i))]
    if not hits:
        return items
    end = hits[-1] + 1
    while end < len(items) and items[end].exe in (items[hits[-1]].exe, ""):
        end += 1
    return items[:end]


def verdict(l: Lesson) -> tuple[str, list[Did]]:
    """learn | ask | lost | nothing, and the steps it is about."""
    if l.private or not l.items:
        return "nothing", []
    items = simplify(until_moved_on(l.said, l.items))
    cut = False
    while items and items[-1].what == "gap":
        items.pop()
        cut = True
    if not items or len(items) > MOST:
        return "nothing", []
    if any(i.what == "gap" or (i.what == "go" and not i.place.target) for i in items):
        return ("lost" if l.told else "nothing"), []
    if to_steps(items) == l.done:
        return "nothing", []
    texts = [words_of(i) for i in items]
    verb, x = split(l.said)
    joined = items[-1].what == "go" and items[-1].place.kind == "roblox"
    if joined:              # its window only ever says "Roblox", so the name has to come from the screen
        if not verb or fuzz.ratio(sound(x), sound("roblox")) >= 80:
            return "nothing", []        # "open Roblox", and then they picked a game
        if l.replaced:
            return "nothing", []
        return "learn" if related(l.said, l.screen_text) else "ask", items
    if not l.failed:        # it seemed to work, so ordinary use of the PC must not look like a correction
        opened = [str(a.get("target", "")) for tool, a in l.done if tool == "open"]
        if related(l.said, *opened):
            return "nothing", []        # "open YouTube", and then they picked a video
        return ("learn", items) if items[-1].what == "go" and related(l.said, texts[-1]) else ("nothing", [])
    if related(l.said, *texts, l.screen_text) and not (cut and not related(l.said, texts[-1])):
        return "learn", items
    return ("ask", items) if l.told and not l.replaced else ("nothing", [])


class Tutor:
    def __init__(self, memory: Memory, catalog, view, confirm):
        self.memory, self.catalog, self.view, self.confirm = memory, catalog, view, confirm
        self.lesson: Lesson | None = None
        self.said = ""
        self.last: int | None = None        # what "forget that" refers to

    # ---- told by the session ----
    def begin(self, said: str) -> None:
        self.end(replaced=True)
        self.said = ""
        if QUESTION.match(clean(said)) or vague(said) or self.memory.graph.paused:
            return
        self._open(Lesson(said))

    def _open(self, l: Lesson) -> None:
        self.lesson, self.said = l, l.said
        threading.Thread(target=self._watch, args=(self.lesson,), daemon=True, name="tutor").start()

    def end(self, replaced: bool = False) -> None:
        if l := self.lesson:
            l.replaced = replaced
            l.over.set()
            self.lesson = None

    def acted(self, tool: str, args: dict, ok: bool) -> None:
        if l := self.lesson:
            l.agent = time.monotonic()
            l.failed = not ok
            if tool == "replay":
                l.replayed = self.last = args["id"]
                if r := self.memory.get(args["id"]):
                    l.done = r.steps
            elif ok:
                l.done = [*l.done, [tool, {k: v for k, v in args.items() if k != "final"}]]

    def gave_up(self) -> None:
        """The agent told the user it could not do it. From here on it is watching to be shown."""
        if not self.lesson and self.said:       # a long job outlived its lesson
            self._open(Lesson(self.said))
        if l := self.lesson:
            l.agent, l.failed, l.told = time.monotonic(), True, True
            self.view.watching(True)

    def forget_last(self) -> bool:
        if self.last is None or not self.memory.get(self.last):
            return False
        self.end(replaced=True)
        self.memory.forget(self.last)
        self.last = None
        return True

    # ---- watching ----
    def _watch(self, l: Lesson) -> None:
        try:
            try:
                self._follow(l)
            finally:
                if l.told and self.lesson in (l, None):
                    self.view.watching(False)
            if self.lesson is l:
                self.lesson = None
            self._conclude(l)
        except Exception:
            log.exception("lesson dropped")

    def _follow(self, l: Lesson) -> None:
        u = win32.user32
        left, right = (2, 1) if u.GetSystemMetrics(23) else (1, 2)      # swapped mouse buttons
        watched = [left, right, 0x0D, *TEXT_KEYS]
        was = {k: True for k in watched}        # held keys count only once released and pressed again
        here, typed, value, last_look, last_click = places.current(self.catalog, l.began), False, None, 0.0, (0.0, "")
        start = time.monotonic()

        def flush():
            nonlocal typed, value
            if typed and value != "address":
                l.items.append(Did("type", win32.exe(win32.foreground()), value) if value else Did("gap", win32.exe(win32.foreground())))
            typed, value = False, None

        while not l.over.wait(0.015):
            now = time.monotonic()
            loading = here and here.exe == places.ROBLOX
            patience = FIRST if l.human <= l.agent else LOADING if loading else IDLE
            if now - max(start, l.agent) > LONGEST or now - max(l.agent, l.human) > patience:
                break
            pressed = []
            for k in watched:
                s = u.GetAsyncKeyState(k)
                if s & 0x8000 and not was[k]:
                    pressed.append(k)
                was[k] = bool(s & 0x8000)
            if pressed and now - win32.last_injected > 0.2 and not win32.is_mine(win32.foreground()):
                l.human = now
                for k in pressed:
                    if k in (left, right):
                        x, y = win32.cursor()
                        if win32.is_mine(u.WindowFromPoint(win32.w.POINT(x, y)) or 0):
                            continue
                        name, exe = point(x, y)
                        flush()
                        if name and now - last_click[0] < 0.5 and name == last_click[1] and l.items:
                            l.items[-1] = Did("click", exe, name, double=True)
                        else:
                            l.items.append(Did("click", exe, name, button="left" if k == left else "right")
                                           if name else Did("gap", exe))
                        last_click = (now, name)
                    elif k == 0x0D:
                        value = focused_text() or value
                        at_address = value == "address"
                        exe = win32.exe(win32.foreground())
                        flush()
                        if not at_address:
                            l.items.append(Did("keys", exe, "enter"))
                    else:
                        typed = True
            if now - last_look < 0.25:
                continue
            last_look = now
            if typed:
                value = focused_text() or value
            there = places.current(self.catalog, l.began)
            if not there or there == here:
                continue
            here = there
            if there.kind == "private":
                l.private = True
                return
            if there.kind == "shell" or l.human <= l.agent:
                continue            # the agent moved it, not the user
            l.human = now           # an app that took a while to open is still the user at work
            flush()
            l.items.append(Did("go", there.exe, place=there))
            if there.kind == "roblox" or (split(l.said)[0] and there.target and related(l.said, there.about)):
                break               # they arrived; what follows is using it, not getting there
            if there.exe != places.ROBLOX and len(until_moved_on(l.said, l.items)) < len(l.items):
                break               # they got it a moment ago and have turned to something else
        flush()

    def _conclude(self, l: Lesson) -> None:
        if l.items and not l.replaced and l.items[-1].what == "go":
            time.sleep(1.5)         # let it draw its name
            snap = screen.snapshot()
            l.screen_text = " ".join([snap.title, *snap.lines()])[:4000]
        what, items = verdict(l)
        log.info("lesson: %s (%d steps)", what, len(items))
        if what == "lost":
            self.view.did("I couldn't follow all of that, so I didn't save it", None)
        if what == "ask" and not self.confirm(f"When you say “{l.said}”, should I {describe(items)}?"):
            return
        if what in ("learn", "ask"):
            self.last = self.memory.learn(l.said, to_steps(items), describe(items))
            self.view.did(f"learned: {describe(items)}", None)
        elif l.replayed:
            self.memory.judge(l.replayed, not l.failed)


def point(x: int, y: int) -> tuple[str, str]:
    """The name of what is under the mouse, and its app. "" when nothing there has one."""
    h = win32.user32.GetAncestor(win32.user32.WindowFromPoint(win32.w.POINT(x, y)), 2) or 0
    exe = win32.exe(h)
    if exe in places.SHELL or (exe == "explorer.exe" and win32.class_name(h) in places.DESKTOP):
        exe = "shell"
    try:
        uia = screen._uia()
        el, walker = uia.ElementFromPoint(win32.w.POINT(x, y)), uia.ControlViewWalker
        for _ in range(4):
            if not el or el.CurrentIsPassword:
                break
            name = " ".join((el.CurrentName or "").split())
            if name and len(name) <= 100 and el.CurrentControlType in screen.TYPES and el.CurrentControlType != 50030:
                return name, exe
            el = walker.GetParentElement(el)
    except Exception:
        pass
    try:
        return screen.words_at(x, y), exe
    except Exception:
        return "", exe


def focused_text() -> str | None:
    """The text of the field being typed in; "address" for a browser's address bar; None if unreadable."""
    try:
        el, U = screen._uia().GetFocusedElement(), screen.U
        if el.CurrentIsPassword or el.CurrentControlType not in (50004, 50003):
            return None
        if win32.exe(win32.foreground()) in BROWSERS and places.ADDRESS.search(el.CurrentName or ""):
            return "address"
        value = el.GetCurrentPropertyValue(U.UIA_ValueValuePropertyId) or ""
        return value if 0 < len(value) <= 200 and "\n" not in value else None
    except Exception:
        return None
