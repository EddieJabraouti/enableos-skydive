"""What exists on this PC, indexed at startup so a spoken name resolves in microseconds."""
from __future__ import annotations

import json
import os
import re
import subprocess
import winreg
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

FOLDERS = {
    "downloads": "shell:Downloads", "documents": "shell:Personal", "desktop": "shell:Desktop",
    "pictures": "shell:My Pictures", "videos": "shell:My Video", "music": "shell:My Music",
    "recycle bin": "shell:RecycleBinFolder", "home": "shell:UsersFilesFolder",
}
SETTINGS = {
    "bluetooth": "bluetooth", "display": "display", "sound": "sound", "audio": "sound",
    "wifi": "network-wifi", "wi fi": "network-wifi", "network": "network", "vpn": "network-vpn",
    "notification": "notifications", "notifications": "notifications", "power": "powersleep",
    "battery": "batterysaver", "storage": "storagesense", "apps": "appsfeatures",
    "default apps": "defaultapps", "startup": "startupapps", "mouse": "mousetouchpad",
    "keyboard": "easeofaccess-keyboard", "privacy": "privacy", "microphone": "privacy-microphone",
    "camera": "privacy-webcam", "update": "windowsupdate", "windows update": "windowsupdate",
    "personalization": "personalization", "background": "personalization-background",
    "wallpaper": "personalization-background", "color": "colors", "colors": "colors",
    "taskbar": "taskbar", "accessibility": "easeofaccess", "date and time": "dateandtime",
    "language": "regionlanguage", "account": "yourinfo", "printer": "printers", "printers": "printers",
}
ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code", "explorer": "file explorer",
           "files": "file explorer", "task man": "task manager", "calc": "calculator"}


@dataclass(frozen=True)
class Entry:
    name: str
    launch: str            # AppUserModelID or URI
    kind: str = "app"      # app | game
    path: str = ""         # install folder, for games


def words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower().replace("&", " and ").replace("'", "").replace("’", ""))


def squash(s: str) -> str:
    return "".join(words(s))


def score(query: str, name: str) -> float:
    q, n = squash(query), squash(name)
    if not q or not n:
        return 0
    if q == n:
        return 100
    qw, nw = words(query), words(name)
    if len(q) >= 3 and all(w in nw for w in qw):
        return 96 - min(6, len(nw) - len(qw))    # "chrome" -> "Google Chrome"
    if len(q) < 5:
        return 0
    whole = fuzz.ratio(q, n)
    # Speech splits and respells names ("bios hawk"), so also compare the same-length prefix.
    prefix = fuzz.ratio(q, n[:len(q)]) - 1 if len(q) >= 6 else 0
    return min(90, max(whole, prefix))


class Catalog:
    def __init__(self, entries: list[Entry]):
        self.entries = entries

    @classmethod
    def load(cls) -> "Catalog":
        games = steam_games()
        launchers = {g.launch for g in games}
        apps = [a for a in start_apps() if a.launch not in launchers]
        return cls(apps + games)

    def resolve(self, query: str, kind: str | None = None, threshold: float = 85) -> Entry | None:
        """The one clear match, or None when nothing fits or two different names tie."""
        query = ALIASES.get(" ".join(words(query)), query)
        ranked = self.rank(query, kind)
        if not ranked or ranked[0][0] < threshold:
            return None
        top, best = ranked[0]
        for other, e in ranked[1:]:
            if top - other >= 2:
                break
            if squash(e.name) != squash(best.name):
                return None
        return best

    def rank(self, query: str, kind: str | None = None) -> list[tuple[float, Entry]]:
        found = [(score(query, e.name), e) for e in self.entries if kind in (None, e.kind)]
        return sorted((x for x in found if x[0] > 0), key=lambda x: -x[0])


def start_apps() -> list[Entry]:
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    rows = json.loads(out.stdout.decode("utf-8-sig") or "[]")
    rows = rows if isinstance(rows, list) else [rows]
    return [Entry(r["Name"], r["AppID"]) for r in rows if not re.search(r"\buninstall", r["Name"], re.I)]


def steam_games(root: Path | None = None) -> list[Entry]:
    if root is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                root = Path(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            return []
    try:
        vdf = (root / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace")
    except OSError:
        return []
    games: dict[str, Entry] = {}
    for lib in re.findall(r'"path"\s+"([^"]+)"', vdf):
        apps = Path(lib.replace("\\\\", "\\")) / "steamapps"
        for acf in apps.glob("appmanifest_*.acf"):
            text = acf.read_text("utf-8", "replace")
            f = dict(re.findall(r'"(appid|name|installdir)"\s+"([^"]*)"', text))
            if len(f) == 3 and f["appid"] != "228980":    # shared redistributables, not a game
                games[f["appid"]] = Entry(f["name"], f"steam://rungameid/{f['appid']}", "game",
                                          os.path.join(apps, "common", f["installdir"]))
    return list(games.values())
