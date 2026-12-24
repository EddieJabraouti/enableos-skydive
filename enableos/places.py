"""Where the user is right now, as something that can be opened again: a game, a page, a folder, an app.

Remembering the destination beats replaying the clicks that led there: it is faster, and it still works
after the app moves its buttons.
"""
from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from . import screen, win32

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "zen.exe", "arc.exe"}
SHELL = {"startmenuexperiencehost.exe", "searchhost.exe", "shellexperiencehost.exe", "searchapp.exe"}
DESKTOP = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "XamlExplorerHostIslandWindow",
           "TaskListThumbnailWnd"}
PRIVATE = re.compile(r"\bincognito\b|\binprivate\b|private browsing|\(private\)", re.I)
ADDRESS = re.compile(r"address|search with|search or enter|enter url", re.I)
SECRET = re.compile(r"(?:^|&)[^=&]*(?:token|session|auth|key|code|secret|password|sig|ticket)[^=&]*=", re.I)
JOINED = re.compile(r"^(\S+?Z),.*?(?:Joining game .*? place |game_join_loadtime:.*?\bplaceid:)(\d+)", re.I)
ROBLOX = "robloxplayerbeta.exe"
_local = threading.local()


@dataclass(frozen=True)
class Place:
    kind: str           # app | url | folder | roblox | shell | private
    target: str = ""
    about: str = field(default="", compare=False)      # words for comparing with what was said; titles can animate
    exe: str = ""


def current(catalog, since: float) -> Place | None:
    h = win32.foreground()
    if not h or win32.is_mine(h):
        return None
    exe, title = win32.exe(h), win32.title(h)
    if exe in SHELL or (exe == "explorer.exe" and win32.class_name(h) in DESKTOP):
        return Place("shell", exe="shell")
    if exe == ROBLOX:
        place = roblox_place(since)
        return Place("roblox", place, title, exe) if place else Place("app", "Roblox Player", title, exe)
    if exe in BROWSERS:
        if PRIVATE.search(title) or PRIVATE.search(_full_name(h)):
            return Place("private")
        url = tidy(_address(h))
        return Place("url", url, f"{title} {unquote(urlsplit(url).path)}", exe) if url else None
    if exe == "explorer.exe":
        path = _folder(h)
        return Place("folder", path, os.path.basename(path), exe) if path else None
    for name in (title.rsplit(" - ", 1)[-1], title, exe.removesuffix(".exe")):
        if name and (e := catalog.resolve(name, threshold=95)):
            return Place("app", e.name, f"{e.name} {title}", exe)
    return Place("app", "", title, exe)


def app_id(h: int, exe: str) -> str:
    """What knowledge is filed under: the program, or the website whichever browser shows it. "" when private."""
    if exe not in BROWSERS:
        return exe
    if PRIVATE.search(win32.title(h)) or PRIVATE.search(_full_name(h)):
        return ""
    return (urlsplit(tidy(_address(h))).hostname or "").removeprefix("www.") or exe


def tidy(url: str) -> str:
    """A page address without sign-in details; "" when it is not a web page."""
    url = url.strip()
    if url and "://" not in url and re.match(r"^(?:localhost|[\w-]+(?:\.[\w-]+)+)(?:[:/?#]|$)", url):
        url = "https://" + url
    try:
        u = urlsplit(url)
    except ValueError:
        return ""
    if u.scheme not in ("http", "https") or not u.hostname or " " in url:
        return ""
    query = "" if SECRET.search(u.query) else u.query
    return urlunsplit((u.scheme, u.netloc.rpartition("@")[2], u.path, query, ""))


def _full_name(h: int) -> str:
    try:
        return screen._uia().ElementFromHandle(h).CurrentName or ""
    except Exception:
        return ""


def _address(h: int) -> str:
    """What the address bar says, unless the user is still typing in it."""
    try:
        bar = getattr(_local, "bar", None)
        if not bar or bar[0] != h:
            uia, U = screen._uia(), screen.U
            edit = uia.CreateOrCondition(uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, 50004),
                                         uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, 50003))
            el = uia.ElementFromHandle(h).FindFirst(U.TreeScope_Descendants, edit)
            if not el or not ADDRESS.search(el.CurrentName or ""):
                return ""
            bar = _local.bar = (h, el)
        if bar[1].CurrentHasKeyboardFocus:
            return ""
        return bar[1].GetCurrentPropertyValue(screen.U.UIA_ValueValuePropertyId) or ""
    except Exception:
        _local.bar = None
        return ""


def _folder(h: int) -> str:
    try:
        from comtypes.client import CreateObject
        screen._uia()       # sets this thread up for COM
        shown = win32.title(h)
        for w in CreateObject("Shell.Application", dynamic=True).Windows():
            if w.HWND == h and shown.startswith(w.LocationName):
                path = w.Document.Folder.Self.Path
                return path if os.path.isdir(path) and not path.startswith("\\\\") else ""
    except Exception:
        pass
    return ""


def roblox_place(since: float, logs: Path | None = None) -> str:
    """The first game joined after `since`, from Roblox's own log. Later ones are the game moving you around."""
    logs = logs or Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox" / "logs"
    found = []
    try:
        for f in logs.glob("*.log"):
            if f.stat().st_mtime < since - 2:       # file times run a little behind the clock
                continue
            with open(f, encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    if m := JOINED.match(line):
                        t = datetime.strptime(m[1][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                        if t >= since - 1:
                            found.append((t, m[2]))
                            break
    except OSError:
        pass
    return min(found)[1] if found else ""
