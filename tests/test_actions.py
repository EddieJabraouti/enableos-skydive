import threading

import pytest

from enableos import actions, screen, win32
from enableos.catalog import Catalog, Entry


@pytest.fixture
def rig(monkeypatch):
    """Nothing here can touch the real desktop: every effect lands in `started`."""
    asked, started = [], []
    a = actions.Actions(Catalog([Entry("Brave", "Brave")]), lambda q: asked.append(q) or False)
    a.asked, a.started = asked, started
    monkeypatch.setattr(actions.os, "startfile", started.append)
    monkeypatch.setattr(win32, "windows", lambda: [])
    monkeypatch.setattr(win32, "foreground", lambda: 1)
    monkeypatch.setattr(win32, "press", started.append)
    monkeypatch.setattr(actions.subprocess, "Popen", lambda *a, **k: started.append("ps"))

    def at(exe, title):
        monkeypatch.setattr(win32, "exe", lambda h: exe)
        monkeypatch.setattr(win32, "title", lambda h: title)
    a.at = at
    at("notepad.exe", "Untitled")
    return a


@pytest.mark.parametrize("name", ["Send", "Delete message", "Buy now", "Place order", "Uninstall", "Submit"])
def test_risky_buttons_ask(rig, name):
    rig.seen = screen.Snapshot(elements=[screen.Element("button", name, (0, 0, 9, 9))])
    assert "declined" in rig.run("click", {"id": 0, "final": True}) and rig.asked


@pytest.mark.parametrize("exe,title,keys,asks", [
    ("notepad.exe", "Untitled", "enter", False), ("discord.exe", "#general", "enter", True),
    ("chrome.exe", "Inbox - Gmail", "enter", True), ("windowsterminal.exe", "PowerShell", "enter", True),
    ("explorer.exe", "Run", "enter", True), ("explorer.exe", "Docs", "shift+delete", True),
    ("chrome.exe", "News", "ctrl+t", False),
])
def test_keys(rig, exe, title, keys, asks):
    rig.at(exe, title)
    rig.run("press_keys", {"keys": keys})
    assert bool(rig.asked) == asks and (rig.started == []) == asks


def test_powershell_always_asks(rig):
    assert "declined" in rig.run("run_powershell", {"command": "ls"})
    assert "ls" in rig.asked[0] and not rig.started


@pytest.mark.parametrize("target", [r"C:\Windows\System32\cmd.exe", r"\\evil\share", "file:///C:/x.exe",
                                    "ms-msdt:/id", "javascript:alert(1)", "nonsense app"])
def test_open_refuses(rig, target):
    assert rig.run("open", {"target": target}).startswith("error") and rig.started == []


def test_open_app(rig):
    assert rig.run("open", {"target": "brave"}) == "opened Brave"
    assert rig.started == ["shell:AppsFolder\\Brave"]


def test_stopped_request_does_nothing(rig):
    stop = threading.Event()
    stop.set()
    assert "interrupted" in rig.run("open", {"target": "brave"}, stop) and rig.started == []
