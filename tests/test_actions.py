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


def test_a_guessed_close_asks_and_a_plain_one_does_not(rig, monkeypatch):
    monkeypatch.setattr(win32, "find_window", lambda n: 7)
    monkeypatch.setattr(win32, "window_action", lambda a, h=0: rig.started.append((a, h)))
    assert "declined" in rig.run("window", {"action": "close", "app": "Discord", "guessed": True}) and rig.asked
    assert rig.run("window", {"action": "close", "app": "Discord"}) == "close Discord" and rig.started == [("close", 7)]


def test_press_uses_automation_and_leaves_the_mouse(rig, monkeypatch):
    el = screen.Element("button", "Library", (0, 0, 40, 20))
    rig.seen, shown = screen.Snapshot(elements=[el]), []
    rig.show = lambda rect, label: shown.append((rect, label))
    monkeypatch.setattr(screen, "live_center", lambda e, s: (20, 10))
    monkeypatch.setattr(win32, "tap", lambda *a: rig.started.append("mouse"))
    monkeypatch.setattr(screen, "activate", lambda *a: True)
    assert rig.run("click", {"id": 0}) == "clicked Library" and rig.started == [] and shown == [((0, 0, 40, 20), "Library")]
    monkeypatch.setattr(screen, "activate", lambda *a: False)       # offers no way in: borrow the mouse
    rig.run("click", {"id": 0})
    assert rig.started == ["mouse"]


@pytest.mark.parametrize("mode,asks,sent", [("allow", False, True), ("ask", True, False), ("never", False, False)])
def test_screenshot_setting(rig, monkeypatch, mode, asks, sent):
    monkeypatch.setattr(screen, "look", lambda: "shot")
    rig.screenshots, rig.acted = mode, False
    out = rig.run("look", {})
    assert bool(rig.asked) == asks and (rig.shot == "shot") == sent and out.startswith("error") != sent
    assert not rig.acted


def test_typing_into_a_button_is_refused_and_invented_arguments_are_ignored(rig, monkeypatch):
    typed = []
    monkeypatch.setattr(win32, "type_text", lambda text, stop: typed.append(text))
    rig.seen = screen.Snapshot("App", "a.exe", [screen.Element("button", "Rename", (0, 0, 9, 9))], body=[0])
    rig.acted = False
    assert rig.run("type_text", {"text": "Money", "id": 0}).startswith("error") and not typed and not rig.acted
    assert rig.run("type_text", {"text": "Money", "action": "left"}) == "typed" and typed == ["Money"] and rig.acted
