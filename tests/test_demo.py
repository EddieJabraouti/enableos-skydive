import json
import time

import pytest
from PIL import Image

from enableos import demo as mod, places, screen, win32
from enableos.catalog import Catalog
from enableos.demo import DONE, TRY, WATCH, Demo, thin
from enableos.memory import Memory
from enableos.session import Session
from test_brain import SCR, rig, wait  # noqa: F401


@pytest.mark.parametrize("t", ["watch me", "watch me play this", "watch how i do it", "let me show you how to play", "watch this",
                               "learn from me", "i'll show you", "see how i do it"])
def test_ways_to_ask(t):
    assert WATCH.fullmatch(t) and not DONE.fullmatch(t) and not TRY.fullmatch(t)


def test_other_wording_is_left_alone():
    assert not any(WATCH.fullmatch(t) for t in ("watch this video", "open youtube", "watch a movie", "show me the desktop"))
    assert DONE.fullmatch("ok i'm done") and DONE.fullmatch("that's how you do it") and TRY.fullmatch("now you try") and TRY.fullmatch("your turn")
    assert not DONE.fullmatch("the done column")
    assert thin(list(range(100)), 5) == [0, 25, 50, 74, 99]


@pytest.fixture
def world(monkeypatch):
    t0 = time.monotonic()
    w = type("W", (), {"title": "Board 3", "n": 0})()

    class U:
        def GetSystemMetrics(self, n): return 0
        def GetAsyncKeyState(self, k): return 0x8000 if k == 1 and 0.3 < time.monotonic() - t0 < 0.45 else 0
        def WindowFromPoint(self, p): return 7
    monkeypatch.setattr(win32, "user32", U())
    monkeypatch.setattr(win32, "foreground", lambda: 7)
    monkeypatch.setattr(win32, "is_mine", lambda h: False)
    monkeypatch.setattr(win32, "exe", lambda h: "b.exe")
    monkeypatch.setattr(win32, "title", lambda h: w.title)
    monkeypatch.setattr(places, "_full_name", lambda h: "")
    monkeypatch.setattr(win32, "cursor", lambda: (110, 70) if time.monotonic() - t0 < 0.4 else (310, 70))
    monkeypatch.setattr(mod, "point", lambda x, y: ("Card", "b.exe"))

    def look():
        w.n += 1
        return screen.Shot("data:x", 10, 20, 2.0, (640, 360), 7, Image.new("L", (32, 18), w.n * 40 % 256))
    monkeypatch.setattr(screen, "look", look)
    return w


class Api:
    model = "gpt-6-luna"
    def __init__(self): self.sent = []
    def ask(self, content, stop, instructions, tool):
        self.sent.append(content)
        return {"output": [{"type": "function_call", "arguments": json.dumps({"title": "Sort cards", "summary": "Yellow goes left.", "lesson": "Yellow left"})}]}


def test_a_demonstration_becomes_a_lesson(world):
    api, m, ends = Api(), Memory(":memory:"), []
    d = Demo(api, m, lambda s: None, lambda t, s: ends.append((t, s)))
    d.start()
    time.sleep(0.7)
    d.narrate("the yellow ones go left")
    assert not api.sent                 # nothing leaves before "done"
    d.done()
    wait(lambda: ends)
    text = " ".join(c.get("text", "") for c in api.sent[0])
    assert "dragged 'Card' at (50, 25) to (150, 25)" in text and "yellow ones go left" in text
    assert m.notes("taught:b.exe|board") == "Sort cards\nYellow left" and ends[0][0] == "Sort cards" and not d.active and not d.shots


def test_stop_sends_nothing_and_private_windows_are_skipped(world):
    api, ends = Api(), []
    d = Demo(api, Memory(":memory:"), lambda s: None, lambda t, s: ends.append((t, s)))
    d.start()
    time.sleep(0.5)
    d.cancel()
    time.sleep(0.2)
    assert not api.sent and not ends and not d.active
    world.title = "Bank - InPrivate"
    d.start()
    time.sleep(0.2)
    d.done()
    wait(lambda: ends)
    assert not api.sent and ends[0][0] == ""


def test_speech_while_watching_is_narration_not_commands(monkeypatch):
    monkeypatch.setattr(screen, "snapshot", lambda read=True: screen.Snapshot())
    calls = []

    class View:
        def __getattr__(self, n): return lambda *a: None

    class Acts:
        def run(self, *a): calls.append(a); return "ok"
    s = Session(Catalog([]), View(), "k", "m", Acts(), memory=Memory(":memory:"))

    class FakeDemo:
        active, title = False, "Sort cards"
        def start(self): self.active = True; calls.append("start")
        def narrate(self, t): calls.append(t)
        def done(self): self.active = False; calls.append("done")
        def cancel(self): self.active = False
    s.demo = FakeDemo()
    s.player.start = lambda goal, w="": calls.append(goal)
    s.on_start(), s.on_final("Can you watch me play this?")
    wait(lambda: "start" in calls)
    for said in ("close the window", "I'm done.", "Your turn."):
        s.on_start(), s.on_final(said)
    assert calls == ["start", "close the window", "done", "Do what the user showed you: Sort cards"]


def test_the_quick_model_can_start_watching(rig):  # noqa: F811
    b, s = rig
    got = []
    b.on_watch = lambda: got.append(1)
    s.script = [[("watch_user", {})]]
    b.ask([], SCR)
    wait(lambda: got)
    time.sleep(0.2)
    assert s.n == 1 and s.calls == []
