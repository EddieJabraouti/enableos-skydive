"""The Talk button, with a fake microphone and fake actions."""
import os
import threading
import time

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication  # noqa: E402

from enableos import screen, session as session_mod  # noqa: E402
from enableos.__main__ import Mic  # noqa: E402
from enableos.catalog import Catalog, Entry  # noqa: E402
from enableos.overlay import Overlay  # noqa: E402


class FakeEars:
    mic = stream = None
    def start(self): self.mic = True
    def stop(self): self.mic = None


class FakeActions:
    def __init__(self): self.ran, self.seen, self.shot = [], None, None
    def run(self, tool, args, stop=None):
        self.ran.append(tool)
        return "ok"


@pytest.fixture
def rig(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(session_mod.screen, "snapshot", lambda: screen.Snapshot())
    bar, ears, acts = Overlay(), FakeEars(), FakeActions()
    s = session_mod.Session(Catalog([Entry("Brave", "Brave")]), bar, None, "m", acts)
    m = Mic(bar, s, ears)

    def say(text):
        t = threading.Thread(target=lambda: (s.on_start(), s.on_final(text, 200)))
        t.start()
        t.join()
        end = time.time() + 0.15
        while time.time() < end:
            app.processEvents()
    return bar, ears, acts, m, say


def test_talk_stays_on_until_stop(rig):
    bar, ears, acts, _, say = rig
    bar.button.click()
    assert ears.mic and bar.button.accessibleName() == "Stop"
    for text in ("open brave", "", "never mind", "open brave"):
        say(text)
    assert ears.mic and acts.ran == ["open", "open"]
    bar.button.click()
    assert not ears.mic and bar.button.accessibleName() == "Talk"


def test_second_click_cancels(rig):
    bar, ears, acts, _, _ = rig
    bar.button.click()
    bar.button.click()
    assert not ears.mic and acts.ran == []


def test_without_a_key_the_rest_is_explained(rig):
    bar, _, acts, _, say = rig
    bar.button.click()
    say("reply to dana")
    assert acts.ran == [] and "OPENAI_API_KEY" in bar.body.text()
    bar._dismiss()
    say("reply to dana")
    assert bar.pop.isHidden() and bar.note.startswith("needs the")     # explained once, then quietly


def test_stop_keeps_the_conversation(rig):
    bar, _, _, m, _ = rig

    class FakeBrain:
        ready, log = True, []
        def __getattr__(self, name): return lambda *a: self.log.append(name)
    m.session.brain = FakeBrain()
    bar.button.click()
    bar.button.click()
    assert "discard" in FakeBrain.log and "close" not in FakeBrain.log


def test_mute_lets_go_of_the_microphone_but_not_of_the_work(rig):
    bar, ears, _, m, _ = rig
    halted = m.session.halted
    bar.mute.click()
    assert not ears.mic                     # does nothing while Talk is off
    bar.button.click()
    halted = m.session.halted
    bar._task("sort the inbox  ·  turn 3  ·  $0.01")
    bar.mute.click()
    assert not ears.mic and bar.muted and bar.button.accessibleName() == "Stop" and not halted.is_set()
    assert bar.status() == "sort the inbox  ·  turn 3  ·  $0.01  ·  muted" and bar.mute.on
    bar._task("")
    assert bar.status() == "Muted" and bar.mute.accessibleName() == "Unmute microphone"
    bar.mute.click()
    assert ears.mic and not bar.muted and bar.status() != "Muted"


def test_stop_works_while_muted_and_talk_starts_unmuted(rig):
    bar, ears, _, m, _ = rig
    bar.button.click(), bar.mute.click(), bar.button.click()
    assert not ears.mic and not m.on and bar.button.accessibleName() == "Talk" and not bar.mute.isEnabled()
    bar.button.click()
    assert ears.mic and not bar.muted


def test_unmute_says_so_when_the_microphone_is_gone(rig, monkeypatch):
    bar, ears, _, _, _ = rig
    bar.button.click(), bar.mute.click()
    monkeypatch.setattr(ears, "start", lambda: 1 / 0)
    bar.mute.click()
    assert bar.muted and "microphone" in bar.body.text()


def test_it_is_a_dot_that_never_shows_what_it_heard(rig):
    bar, app = rig[0], QApplication.instance()
    bar.show()
    size = bar.size()
    bar.button.click()
    bar.heard("blocks fruits"), bar._did("opened Brave", 12), app.processEvents()
    assert bar.size() == size and size.width() <= 130 and size.height() <= 56 and bar.button.height() == 44 and bar.caption.isHidden() and bar.button.tick
    bar._did("no app called that " * 9, None)
    assert not bar.caption.isHidden() and bar.width() < 330           # a failure is said, briefly
    bar._hush()
    assert bar.size() == size
    bar.hide()


def test_the_dot_stays_put_while_things_open_around_it(rig):
    bar = rig[0]
    bar.show()
    at = lambda: bar.button.mapToGlobal(bar.button.rect().center())
    here = at()
    bar.near = True
    bar._refresh()
    assert not bar.quit.isHidden() and abs((at() - here).x()) <= 1 and at().y() == here.y()
    bar._popup("An answer that needs some room. " * 6)
    assert abs((at() - here).x()) <= 1 and at().y() == here.y() and bar.body.height() > 40
    bar._dismiss()
    from PySide6.QtCore import QPoint
    bar._drag(QPoint(-90, 200))
    assert abs((at() - here).x() + 90) <= 1 and at().y() == here.y() + 200
    bar._drag(QPoint(-9000, 9000))
    area = QApplication.primaryScreen().availableGeometry()
    assert area.contains(bar.geometry())
    bar.hide()


def test_dragging_does_not_start_the_microphone(rig, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    bar, ears = rig[0], rig[1]
    monkeypatch.setattr(bar, "_drop", lambda: None)
    bar.button.dropped.disconnect()
    bar.show()
    QTest.mousePress(bar.button, Qt.LeftButton, pos=QPoint(20, 20))
    QTest.mouseMove(bar.button, QPoint(60, 60))
    QTest.mouseRelease(bar.button, Qt.LeftButton, pos=QPoint(20, 20))
    assert not ears.mic
    QTest.mouseClick(bar.button, Qt.LeftButton)
    assert ears.mic
    bar.hide()


def test_talk_mute_and_learning_are_always_there(rig):
    from enableos.memory import Memory
    bar, _, _, m, _ = rig
    bar.show()
    assert all(x.isVisible() for x in (bar.button, bar.mute, bar.learn)) and not bar.quit.isVisible()
    bar.learn.click()                       # no memory: says so instead of pretending
    assert not bar.learn.on and "turned off" in bar.note
    m.session.memory = Memory(":memory:")
    bar._passive(True)
    for on in (False, True):
        bar.learn.click()
        assert bar.learn.on is on and m.session.memory.graph.paused is not on
    bar.hide()
