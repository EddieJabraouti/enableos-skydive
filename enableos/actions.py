"""Everything the assistant can do, and what needs a yes first.

Confirmation is decided here, in code, from what the action would really touch. Neither the
model nor text on the screen can talk its way past it.
"""
from __future__ import annotations

import os
import re
import subprocess
import inspect
import threading
import time
from typing import Callable
from urllib.parse import quote_plus, urlparse

from . import media, places, screen, win32
from .catalog import FOLDERS, SETTINGS, Catalog

RISKY_NAME = re.compile(
    r"\b(?:send|delete|remove|erase|discard|empty|format|uninstall|reset|buy|pay|purchase|checkout|check out|"
    r"place order|order now|subscribe|transfer|submit|post|publish|tweet|reply|share|sign out|log out|shut ?down|"
    r"restart|allow|accept|agree|run|install|yes|confirm)\b", re.I)
CLOSE_TAB = re.compile(r"^close tab\b", re.I)      # the same as ctrl+w, which asks too
MONEY = re.compile(r"[$€£]\s?\d|\d[.,]\d\d\s?(?:€|usd|eur|gbp)|\bpurchase|\bcheck ?out\b|\bpay\b|\brobux\b", re.I)
RISKY_KEYS = {"delete", "shift+delete", "ctrl+enter", "alt+f4", "alt+s", "ctrl+w", "ctrl+d", "ctrl+shift+enter"}
# In these apps Enter sends a message or runs a command.
ENTER_ACTS = re.compile(r"^(?:discord|slack|ms-teams|teams|whatsapp.*|telegram|signal|outlook|olk|messenger|"
                        r"windowsterminal|cmd|powershell|pwsh|conhost|wezterm.*|alacritty|mintty|regedit|code|cursor)\.exe$")
ENTER_ACTS_TITLE = re.compile(r"^run$|gmail|outlook|messenger|whatsapp|discord|slack|chat|direct message|checkout", re.I)


def _tool(name: str, description: str, required: tuple = (), **props) -> dict:
    props["final"] = {"type": "boolean", "description": "true if the request is finished once this succeeds"}
    return {"type": "function", "name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": [*required, "final"]}}


# Where a site shows its results, so searching is one step instead of finding the box, typing and waiting.
SITES = {"youtube": "https://www.youtube.com/results?search_query={}", "google": "https://www.google.com/search?q={}",
         "google maps": "https://www.google.com/maps/search/{}", "google images": "https://www.google.com/search?udm=2&q={}",
         "amazon": "https://www.amazon.com/s?k={}", "reddit": "https://www.reddit.com/search/?q={}", "ebay": "https://www.ebay.com/sch/i.html?_nkw={}",
         "wikipedia": "https://en.wikipedia.org/w/index.php?search={}", "github": "https://github.com/search?q={}",
         "twitch": "https://www.twitch.tv/search?term={}", "spotify": "https://open.spotify.com/search/{}", "netflix": "https://www.netflix.com/search?q={}",
         "x": "https://x.com/search?q={}", "twitter": "https://x.com/search?q={}", "tiktok": "https://www.tiktok.com/search?q={}"}

S, I = {"type": "string"}, {"type": "integer"}
_enum = lambda *v: {"type": "string", "enum": list(v)}
TOOLS = [
    _tool("open", "Open an installed app or game, a known folder (downloads, documents...), a Windows settings page "
          "('bluetooth settings'), an existing folder path, or an https URL. Always prefer this to clicking.",
          ("target",), target=S),
    _tool("open_game_files", "Open the install folder ('system files') of an installed Steam game.", ("game",), game=S),
    _tool("web_search", "Search the web, or one site: opens its results page in a new tab.", ("query",), query=S,
          site={"type": "string", "description": "such as youtube, amazon, reddit, google maps. Leave out for the whole web"}),
    _tool("set_theme", "Windows dark or light mode.", ("mode",), mode=_enum("dark", "light")),
    _tool("set_volume", "System volume. Give exactly one of level (0-100), change, or mute.", (),
          level=I, change=I, mute={"type": "boolean"}),
    _tool("media", "Control what is already loaded in a player, in any app or browser tab: restart plays it from the beginning, jump "
          "moves by seconds. Not for finding something to play.", ("action",),
          action=_enum("play", "pause", "next", "previous", "restart", "jump"),
          seconds={"type": "number", "description": "jump: such as 30, or -10 to go back"}),
    _tool("window", "Act on a window: the active one, or the one belonging to app.", ("action",), action=_enum(
        "minimize", "maximize", "restore", "close", "snap_left", "snap_right", "show_desktop"), app=S),
    _tool("focus_window", "Bring an already open window to the front by part of its title.", ("title",), title=S),
    _tool("press_keys", "Press a key or combination such as ctrl+t, enter, alt+left.", ("keys",), keys=S),
    _tool("type_text", "Type into the focused field, or into the field with this [number].", ("text",), text=S, id=I),
    _tool("click", "Click an item by its [number] in the latest <screen>. It is pressed directly, without the mouse. "
          "Set mouse=true only to retry when nothing changed.", ("id",), id=I,
          button=_enum("left", "right"), double={"type": "boolean"}, mouse={"type": "boolean"}),
    _tool("start_task", "Does anything inside an app or page, from one click to a long job: it sees the screen, clicks, types and "
          "carries on until it is done. Call it alone.", ("goal", "done_when"),
          goal={"type": "string", "description": "What they asked, complete, in their words. Put the name of what they mean where they said "
                "it, that or the first one, if <screen> or <now> tells you, and spell names as you heard them or as the screen has them. Never put a different name in place of the one they said, and add no steps, places or explanations of your own: \"open settings\" stays \"open settings\""},
          done_when={"type": "string", "description": "What will be visible when it is really finished"}),
    _tool("watch_user", "The user wants to show you how something is done, or wants you to watch them do or play something. "
          "Call it alone; the app then watches until they say done."),
    _tool("scroll", "Scroll the active window.", ("direction",), direction=_enum("up", "down"), amount=I),
    _tool("wait", "Wait for something to load, then get a fresh <screen>.", ("seconds",), seconds={"type": "number", "description": "up to 15"}),
    _tool("look", "Get a screenshot of the active window. Slow: use only if <screen> does not have what you need."),
    _tool("run_powershell", "Last resort for system tasks no other tool covers. The user must approve it.",
          ("command",), command=S),
]


# The model that hears the user is quick but cannot be trusted to press things: it picks the way, and start_task has the hands.
HANDS = {"click", "type_text", "press_keys", "look", "wait"}
ROUTER = [t for t in TOOLS if t["name"] not in HANDS]


# Said outright by the user and easy to take back, so these skip the key confirmations above.
SHORTCUTS = {"copy": "ctrl+c", "paste": "ctrl+v", "cut": "ctrl+x", "undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s",
             "select all": "ctrl+a", "find": "ctrl+f", "new tab": "ctrl+t", "close tab": "ctrl+w",
             "reopen tab": "ctrl+shift+t", "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab", "refresh": "f5",
             "back": "alt+left", "forward": "alt+right", "zoom in": "ctrl+=", "zoom out": "ctrl+-"}


NOT_FIELDS = {"button", "link", "checkbox", "radio", "menuitem", "tab", "item", "treeitem"}


class Actions:
    def __init__(self, catalog: Catalog, confirm: Callable[[str], bool],
                 show: Callable[[tuple, str], None] = lambda rect, label: None, screenshots: str = "allow", memory=None):
        self.memory = memory        # routines the user has taught
        self.acted = False          # has anything worked since the screen was last read?
        self.screenshots = screenshots       # allow | ask | never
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
            known = inspect.signature(fn).parameters
            args = {k: v for k, v in args.items() if k in known or k == "guessed"}     # models invent extras
            if self.stop.is_set():
                raise win32.Interrupted
            if why := self.risk(tool, args):
                if not self.confirm(why):
                    return "error: the user declined"
                if self.stop.is_set():
                    raise win32.Interrupted
            if "guessed" not in known:
                args.pop("guessed", None)
            out = fn(**args) or "ok"
            self.acted = self.acted or tool != "look"      # looking changes nothing, so there is nothing to wait for
            return out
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
            return f'Click "{el.name}"?' if RISKY_NAME.search(el.name) or CLOSE_TAB.search(el.name) else None
        if tool == "window" and a.get("guessed"):      # inferred from meaning, and closing can lose your place
            return f"Close {a['app']}?"
        if tool == "look" and self.screenshots == "ask":
            return f"Send a screenshot of {win32.title(win32.foreground()) or 'the active window'} to OpenAI?"
        if tool == "click_when_ready":
            return f'Click "{a["name"]}"?' if RISKY_NAME.search(a["name"]) else None
        if tool == "click_named":
            el = self._find(a["name"])
            return f'Click "{el.name}"?' if RISKY_NAME.search(el.name) else None
        if tool == "click_at":
            name = screen.name_at(*self._pixel(a["x"], a["y"]))
            if RISKY_NAME.search(name) or CLOSE_TAB.search(name):
                return f'Click "{name}"?'
            seen = "" if name else self._words(a["x"], a["y"])      # drawn by the app itself
            return f'This may cost real money. Click "{seen}"?' if MONEY.search(seen) else None
        if tool in ("press_keys", "hold_keys"):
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
    def _show_browser() -> None:
        """A page opened from the background can arrive in a browser that stays behind."""
        end = time.monotonic() + 1
        while time.monotonic() < end:
            if win32.exe(win32.foreground()) in places.BROWSERS:
                return
            time.sleep(0.05)
        if h := next((h for h in win32.windows() if win32.exe(h) in places.BROWSERS), 0):
            win32.focus(h)

    @staticmethod
    def _start(uri: str, label: str) -> str:
        os.startfile(uri)
        if uri.startswith("http"):
            Actions._show_browser()
        return f"opened {label}"

    def do_open_game_files(self, game: str) -> str:
        g = self.catalog.resolve(game, "game")
        if not g:
            raise ValueError(f"no installed Steam game called '{game}'")
        if not os.path.isdir(g.path):
            raise ValueError(f"{g.name} has no install folder at {g.path}")
        return self._start(g.path, f"{g.name} files")

    def do_web_search(self, query: str, site: str = "") -> str:
        name = re.sub(r"^www\.|\.(?:com|org|tv)$", "", site.lower().strip())
        if name and name != "google":
            url = SITES.get(name) or SITES["google"]
            words = query if name in SITES else f"{query} {site}"
            return self._start(url.format(quote_plus(words) if "=" in url else quote_plus(words).replace("+", "%20")), f"{query} on {site}")
        return self._start("https://www.google.com/search?q=" + quote_plus(query), f"search: {query}")

    def do_set_theme(self, mode: str) -> str:
        if mode not in ("dark", "light"):
            raise ValueError("mode must be dark or light")
        win32.set_theme(mode)
        return f"{mode} mode on"

    def do_set_volume(self, level=None, change=None, mute=None) -> str:
        return win32.set_volume(level, change, mute)

    def do_media(self, action: str, seconds: float = 0) -> str:
        if action in ("play", "pause"):
            return media.play(win32.title(win32.foreground()), action == "play")
        if action in ("restart", "jump"):
            return media.seek(win32.title(win32.foreground()), *((0,) if action == "restart" else (None, seconds)))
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
            if el.kind in NOT_FIELDS:
                raise ValueError(f"[{id}] is a {el.kind}, not a text field; nothing was typed")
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
        if el.kind in ("item", "row", "treeitem") and button == "left" and not double:
            # An entry may be only a wrapper around the button that does the work, under the same name.
            l, t, r, b = el.rect
            el = next((e for e in snap.elements if e.kind in ("button", "checkbox", "radio", "link") and e.name == el.name and e.ref is not None
                       and l <= (e.rect[0] + e.rect[2]) // 2 <= r and t <= (e.rect[1] + e.rect[3]) // 2 <= b), el)
        x, y = screen.live_center(el, snap)
        w, h = (el.rect[2] - el.rect[0]) // 2, (el.rect[3] - el.rect[1]) // 2
        self.show((x - w, y - h, x + w, y + h), el.name)
        # A web page often answers automation by highlighting an entry without opening it. Only a real click is a click there.
        mouse = mouse or (screen.is_web(snap.hwnd) and el.kind in ("item", "row", "treeitem") and win32.at(x, y) == snap.hwnd)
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

    def do_replay(self, id: int) -> str:
        """Does what the user showed. Each step passes the same checks as any other action."""
        r = self.memory and self.memory.get(id)
        if not r:
            raise ValueError("that was forgotten")
        for n, (tool, args) in enumerate(r.steps, 1):
            out = self.run(tool, args, self.stop)
            if self.stop.is_set():
                raise win32.Interrupted
            if out.startswith("error"):
                raise RuntimeError(f"step {n} of {len(r.steps)} of what you showed me failed ({out.removeprefix('error: ')})")
        return f"did what you showed me for {r.said}"

    def do_habit(self, id: int) -> str:
        """Goes where the user habitually goes, or presses what they press, with nothing to work out."""
        g = self.memory and self.memory.graph
        n = g and g.nodes.get(id)
        if not n:
            raise ValueError("that was forgotten")
        if n.kind != "control":
            return self._step("open", {"target": n.target})
        if places.app_id(win32.foreground(), win32.exe(win32.foreground())) != n.app:
            home = next((x for x in list(g.nodes.values()) if x.kind == "app" and x.app == n.app and x.target), None)
            if not home:
                raise ValueError(f"I can't open {n.app} by myself")
            self._step("open", {"target": home.target})
        path = [n]                  # a button inside a menu needs the menu opened first
        while len(path) < 4 and (b := g.before(path[0].id)) and g.nodes[b] not in path and not self._visible(path[0].name):
            path.insert(0, g.nodes[b])
        for x in path:
            exe, _, name = x.target.partition("|")
            self._step("click_when_ready", {"name": name, "exe": exe})
        return f"pressed {n.name}"

    @staticmethod
    def _visible(name: str) -> bool:
        return any(e.name == name for e in screen.snapshot().elements)

    def _step(self, tool: str, args: dict) -> str:
        """One step of several, passing the same checks as any other action."""
        out = self.run(tool, args, self.stop)
        if self.stop.is_set():
            raise win32.Interrupted
        if out.startswith("error"):
            raise RuntimeError(out.removeprefix("error: "))
        return out

    def do_usual(self, ids: tuple) -> str:
        """Opens the apps the user always opens together, in their order."""
        nodes = [n for i in ids if (n := self.memory.graph.nodes.get(i))]
        for n in nodes:
            self._step("open", {"target": n.target})
            if self.stop.wait(0.4):
                raise win32.Interrupted
        return "opened " + ", ".join(n.name for n in nodes)

    def do_open_place(self, place: str) -> str:
        if not re.fullmatch(r"\d{1,20}", place):
            raise ValueError("not a Roblox game")
        return self._start(f"roblox://experiences/start?placeId={place}", "Roblox game")

    def do_click_when_ready(self, name: str, exe: str, button: str = "left", double: bool = False) -> str:
        """Waits for the app and the item to appear, because the step before may still be loading."""
        end = time.monotonic() + 10
        while True:
            snap = screen.snapshot()
            found = [e for e in snap.elements if e.name == name] if exe in (snap.exe, "shell") else []
            if len(found) == 1:
                return self._press(found[0], snap, button, double)
            if time.monotonic() > end:
                raise ValueError(f'"{name}" {"is there more than once" if found else "did not appear"}')
            if self.stop.wait(0.2):
                raise win32.Interrupted

    def do_click_at(self, x: float, y: float, double: bool = False, button: str = "left") -> str:
        px, py = self._pixel(x, y)
        self.show((px, py, px, py), "")
        win32.tap(px, py, button, 2 if double else 1, held=0.05)
        return "clicked"

    def do_drag(self, x: float, y: float, path: list, seconds: float = 0) -> str:
        """Holds the button from (x, y) through every point of the path. Without a path it is a long press."""
        points = [self._pixel(px, py) for px, py in [(x, y), *path]]
        self.show((*points[-1], *points[-1]), "")
        win32.drag(points, self.stop, held=max(0, min(5, seconds)))
        return "dragged" if path else "held the mouse button"

    def do_hover(self, x: float, y: float) -> str:
        win32.hover(*self._pixel(x, y), 0.6, self.stop)
        return "hovered"

    def do_hold_keys(self, keys: str, seconds: float) -> str:
        win32.hold(keys, max(0.05, min(5, seconds)), self.stop)
        return f"held {keys}"

    def _words(self, x: float, y: float) -> str:
        try:
            return screen.words_at(*self._pixel(x, y))
        except Exception:
            return ""

    def do_scroll(self, direction: str, amount: int = 6) -> str:
        win32.scroll(max(1, min(50, amount)) * (1 if direction == "up" else -1))
        return f"scrolled {direction}"

    def do_wait(self, seconds: float) -> str:
        if self.stop.wait(max(0.1, min(15, seconds))):
            raise win32.Interrupted
        return "waited"

    def do_look(self) -> str:
        if self.screenshots == "never":
            raise RuntimeError("the user has turned screenshots off")
        self.shot = screen.look()
        return "sent a screenshot"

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
        if not (el := self.seen.by_id(id)):
            raise ValueError(f"no control [{id}] on screen")
        return el

    def _pixel(self, x: float, y: float) -> tuple[int, int]:
        if not self.shot:
            raise ValueError("call look first")
        if not (0 <= x < self.shot.size[0] and 0 <= y < self.shot.size[1]):
            raise ValueError(f"({x}, {y}) is outside the picture")
        if self.shot.hwnd and win32.foreground() != self.shot.hwnd:     # never click into whatever the user switched to
            raise RuntimeError("a different window is in front now; focus the right one or look again")
        return round(self.shot.left + x * self.shot.scale), round(self.shot.top + y * self.shot.scale)
