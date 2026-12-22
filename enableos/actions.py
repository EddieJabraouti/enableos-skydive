"""Everything the assistant can do, and what needs a yes first.

Confirmation is decided here, in code, from what the action would really touch. Neither the
model nor text on the screen can talk its way past it.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from typing import Callable
from urllib.parse import quote_plus, urlparse

from . import screen, win32
from .catalog import FOLDERS, SETTINGS, Catalog

RISKY_NAME = re.compile(
    r"\b(?:send|delete|remove|erase|discard|empty|format|uninstall|reset|buy|pay|purchase|checkout|check out|"
    r"place order|order now|subscribe|transfer|submit|post|publish|tweet|reply|share|sign out|log out|shut ?down|"
    r"restart|allow|accept|agree|run|install|yes|confirm)\b", re.I)
RISKY_KEYS = {"delete", "shift+delete", "ctrl+enter", "alt+f4", "alt+s", "ctrl+w", "ctrl+d", "ctrl+shift+enter"}
# In these apps Enter sends a message or runs a command.
ENTER_ACTS = re.compile(r"^(?:discord|slack|ms-teams|teams|whatsapp.*|telegram|signal|outlook|olk|messenger|"
                        r"windowsterminal|cmd|powershell|pwsh|conhost|wezterm.*|alacritty|mintty|regedit|code|cursor)\.exe$")
ENTER_ACTS_TITLE = re.compile(r"^run$|gmail|outlook|messenger|whatsapp|discord|slack|chat|direct message|checkout", re.I)


def _tool(name: str, description: str, required: tuple = (), **props) -> dict:
    props["final"] = {"type": "boolean", "description": "true if the request is finished once this succeeds"}
    return {"type": "function", "name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": [*required, "final"]}}


S, I = {"type": "string"}, {"type": "integer"}
_enum = lambda *v: {"type": "string", "enum": list(v)}
TOOLS = [
    _tool("open", "Open an installed app or game, a known folder (downloads, documents...), a Windows settings page "
          "('bluetooth settings'), an existing folder path, or an https URL. Always prefer this to clicking.",
          ("target",), target=S),
    _tool("open_game_files", "Open the install folder ('system files') of an installed Steam game.", ("game",), game=S),
    _tool("web_search", "Search the web in the default browser.", ("query",), query=S),
    _tool("set_theme", "Windows dark or light mode.", ("mode",), mode=_enum("dark", "light")),
    _tool("set_volume", "System volume. Give exactly one of level (0-100), change, or mute.", (),
          level=I, change=I, mute={"type": "boolean"}),
    _tool("media", "Media playback.", ("action",), action=_enum("play_pause", "next", "previous")),
    _tool("window", "Act on a window: the active one, or the one belonging to app.", ("action",), action=_enum(
        "minimize", "maximize", "restore", "close", "snap_left", "snap_right", "show_desktop"), app=S),
    _tool("focus_window", "Bring an already open window to the front by part of its title.", ("title",), title=S),
    _tool("press_keys", "Press a key or combination such as ctrl+t, enter, alt+left.", ("keys",), keys=S),
    _tool("type_text", "Type into the focused field, or into the field with this [number].", ("text",), text=S, id=I),
    _tool("click", "Click an item by its [number] in the latest <screen>. It is pressed directly, without the mouse. "
          "Set mouse=true only to retry when nothing changed.", ("id",), id=I,
          button=_enum("left", "right"), double={"type": "boolean"}, mouse={"type": "boolean"}),
    _tool("click_at", "Click a pixel in the latest look image. Only when the control is not in <screen>.",
          ("x", "y"), x=I, y=I, double={"type": "boolean"}),
    _tool("scroll", "Scroll the active window.", ("direction",), direction=_enum("up", "down"), amount=I),
    _tool("wait", "Wait for something to load, then get a fresh <screen>.", ("seconds",), seconds={"type": "number"}),
    _tool("look", "Get a screenshot. Slow: use only if <screen> does not have what you need."),
    _tool("run_powershell", "Last resort for system tasks no other tool covers. The user must approve it.",
          ("command",), command=S),
]


# Said outright by the user and easy to take back, so these skip the key confirmations above.
SHORTCUTS = {"copy": "ctrl+c", "paste": "ctrl+v", "cut": "ctrl+x", "undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s",
             "select all": "ctrl+a", "find": "ctrl+f", "new tab": "ctrl+t", "close tab": "ctrl+w",
             "reopen tab": "ctrl+shift+t", "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab", "refresh": "f5",
             "back": "alt+left", "forward": "alt+right", "zoom in": "ctrl+=", "zoom out": "ctrl+-"}


class Actions:
    def __init__(self, catalog: Catalog, confirm: Callable[[str], bool],
                 show: Callable[[tuple, str], None] = lambda rect, label: None):
        self.show = show                     # draws the agent's cursor; never waited for
        self.named: tuple[screen.Snapshot, screen.Element] | None = None
        self.catalog = catalog
        self.confirm = confirm
        self.stop = threading.Event()
        self.seen = screen.Snapshot()        # exactly what the model was last shown; ids refer to this
        self.shot: screen.Shot | None = None

    def run(self, tool: str, args: dict, stop: threading.Event | None = None) -> str:
        """Runs one action and always returns a line of text; failures start with 'error'.
        `stop` belongs to the request that asked, so old queued work dies with its request."""
        self.stop = stop or self.stop
        self.named = None
        args = {k: v for k, v in args.items() if k != "final" and v is not None}
        fn = getattr(self, "do_" + tool, None)
        try:
            if fn is None:
                return f"error: unknown tool {tool}"
            if self.stop.is_set():
                raise win32.Interrupted
            if why := self.risk(tool, args):
                if not self.confirm(why):
                    return "error: the user declined"
                if self.stop.is_set():
                    raise win32.Interrupted
            return fn(**args) or "ok"
        except win32.Interrupted:
            self.stop.set()
            return "error: the user interrupted; stop and wait for them"
        except Exception as e:
            return f"error: {e or type(e).__name__}"

    def risk(self, tool: str, a: dict) -> str | None:
        if tool == "run_powershell":
            return f"Run this command?\n{a.get('command', '')}"
        if tool == "click":
            el = self._element(a["id"])
            return f'Click "{el.name}"?' if RISKY_NAME.search(el.name) else None
        if tool == "window" and a.get("guessed"):      # inferred from meaning, and closing can lose your place
            return f"Close {a['app']}?"
        if tool == "click_named":
            el = self._find(a["name"])
            return f'Click "{el.name}"?' if RISKY_NAME.search(el.name) else None
        if tool == "click_at":
            name = screen.name_at(*self._pixel(a["x"], a["y"]))
            return f'Click "{name}"?' if RISKY_NAME.search(name) else None
        if tool == "press_keys":
            keys = a["keys"].lower().replace(" ", "")
            h = win32.foreground()
            parts = set(keys.split("+"))
            if keys in RISKY_KEYS or "delete" in parts or "del" in parts:
                return f"Press {keys} in {win32.title(h) or 'this window'}?"
            if parts & {"enter", "return"} and (ENTER_ACTS.match(win32.exe(h)) or ENTER_ACTS_TITLE.search(win32.title(h))):
                return f"Press Enter in {win32.title(h)}? It may send or run what is typed."
        return None

    # ---- tools ----
    def do_open(self, target: str) -> str:
        t = target.strip()
        low = t.lower()
        if low == "settings":
            return self._start("ms-settings:", "settings")
        if low.endswith(" settings") and low[:-9] in SETTINGS:
            return self._start("ms-settings:" + SETTINGS[low[:-9]], low)
        if low in FOLDERS:
            return self._start(FOLDERS[low], low)
        if urlparse(low).scheme in ("http", "https"):
            return self._start(t, t)
        # Local folders only. A file could be a program, and a network path could leak credentials.
        if re.match(r"^[a-zA-Z]:[\\/]", t):
            if os.path.isdir(t):
                return self._start(t, t)
            raise ValueError("not an existing folder")
        e = self.catalog.resolve(t)
        if not e:
            near = [x.name for _, x in self.catalog.rank(t)[:5]]
            raise ValueError(f"no app called '{t}'" + (f"; closest: {', '.join(near)}" if near else ""))
        if e.kind == "app" and (h := win32.find_window(e.name)):
            win32.focus(h)
            return f"switched to {e.name}"
        uri = e.launch if re.match(r"^[a-z]+://", e.launch) else "shell:AppsFolder\\" + e.launch
        return self._start(uri, e.name)

    @staticmethod
    def _start(uri: str, label: str) -> str:
        os.startfile(uri)
        return f"opened {label}"

    def do_open_game_files(self, game: str) -> str:
        g = self.catalog.resolve(game, "game")
        if not g:
            raise ValueError(f"no installed Steam game called '{game}'")
        if not os.path.isdir(g.path):
            raise ValueError(f"{g.name} has no install folder at {g.path}")
        return self._start(g.path, f"{g.name} files")

    def do_web_search(self, query: str) -> str:
        return self._start("https://www.google.com/search?q=" + quote_plus(query), f"search: {query}")

    def do_set_theme(self, mode: str) -> str:
        if mode not in ("dark", "light"):
            raise ValueError("mode must be dark or light")
        win32.set_theme(mode)
        return f"{mode} mode on"

    def do_set_volume(self, level=None, change=None, mute=None) -> str:
        return win32.set_volume(level, change, mute)

    def do_media(self, action: str) -> str:
        win32.press(action)
        return action.replace("_", "/")

    def do_window(self, action: str, app: str = "", guessed: bool = False) -> str:
        h = win32.find_window(app) if app else 0
        if app and not h:
            raise ValueError(f"{app} has no open window")
        win32.window_action(action, h)
        return f"{action.replace('_', ' ')} {app}".strip()

    def do_shortcut(self, name: str) -> str:
        win32.press(SHORTCUTS[name])
        return name

    def do_screenshot(self) -> str:
        win32.press("win+printscreen")
        return "screenshot saved to Pictures"

    def do_lock(self) -> str:
        win32.user32.LockWorkStation()
        return "locked"

    def do_focus_window(self, title: str) -> str:
        for h in win32.windows():
            if title.lower() in win32.title(h).lower():
                win32.focus(h)
                return f"switched to {win32.title(h)}"
        raise ValueError(f"no open window matches '{title}'")

    def do_press_keys(self, keys: str) -> str:
        win32.press(keys)
        return f"pressed {keys}"

    def do_type_text(self, text: str, id: int | None = None) -> str:
        if id is not None:
            el = self._element(id)
            self.show(el.rect, "typing")
            if not screen.activate(el):
                win32.tap(*screen.live_center(el, self.seen))
        win32.type_text(text, self.stop)
        return "typed"

    def do_click(self, id: int, button: str = "left", double: bool = False, mouse: bool = False) -> str:
        return self._press(self._element(id), self.seen, button, double, mouse)

    def do_click_named(self, name: str) -> str:
        """Used by the local lane, which names what it saw instead of numbering it."""
        el = self._find(name)
        snap = self.named[0]
        self.named = None
        return self._press(el, snap)

    def _press(self, el, snap, button="left", double=False, mouse=False) -> str:
        if snap.locked:
            raise RuntimeError("that app runs as administrator, so Windows will not let me control it")
        x, y = screen.live_center(el, snap)
        w, h = (el.rect[2] - el.rect[0]) // 2, (el.rect[3] - el.rect[1]) // 2
        self.show((x - w, y - h, x + w, y + h), el.name)
        if mouse or button != "left" or not screen.activate(el, double, snap.exe == "explorer.exe"):
            win32.tap(x, y, button, 2 if double else 1)
        return f"clicked {el.name}"

    def _find(self, name: str) -> screen.Element:
        """Looks again right before acting, and settles on one item for both the check and the click."""
        if self.named and self.named[1].name == name:
            return self.named[1]
        snap = screen.snapshot()
        found = [e for e in snap.elements if e.name == name]
        if len(found) != 1:
            raise ValueError(f'"{name}" is {"no longer" if not found else "more than once"} on screen')
        self.named = snap, found[0]
        return found[0]

    def do_click_at(self, x: int, y: int, double: bool = False) -> str:
        px, py = self._pixel(x, y)
        self.show((px, py, px, py), "")
        win32.tap(px, py, "left", 2 if double else 1)
        return "clicked"

    def do_scroll(self, direction: str, amount: int = 6) -> str:
        win32.scroll(max(1, min(50, amount)) * (1 if direction == "up" else -1))
        return f"scrolled {direction}"

    def do_wait(self, seconds: float) -> str:
        if self.stop.wait(max(0.1, min(5, seconds))):
            raise win32.Interrupted
        return "waited"

    def do_look(self) -> str:
        self.shot = screen.look()
        return "image attached"

    def do_run_powershell(self, command: str) -> str:
        p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + 30
        while True:
            try:
                out, _ = p.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if self.stop.is_set() or time.monotonic() > deadline:
                    p.kill()
                    if self.stop.is_set():
                        raise win32.Interrupted
                    raise RuntimeError("command took longer than 30 s and was stopped")
        out = out.strip()[-1500:]
        return out or "ok" if p.returncode == 0 else f"error: exit {p.returncode}: {out}"

    def _element(self, id: int) -> screen.Element:
        if not 0 <= id < len(self.seen.elements):
            raise ValueError(f"no control [{id}] on screen")
        return self.seen.elements[id]

    def _pixel(self, x: int, y: int) -> tuple[int, int]:
        if not self.shot:
            raise ValueError("call look first")
        return round(self.shot.left + x * self.shot.scale), round(self.shot.top + y * self.shot.scale)
