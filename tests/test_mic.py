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


def test_talk_takes_one_request_then_closes(rig):
    bar, ears, acts, _, say = rig
    bar.button.click()
    assert ears.mic and bar.button.text() == "Stop"
    say("")                     # a cough does not use up the turn
    assert ears.mic
    say("open brave")
    assert acts.ran == ["open"] and not ears.mic and bar.button.text() == "Talk"


def test_second_click_cancels(rig):
    bar, ears, acts, _, _ = rig
    bar.button.click()
    bar.button.click()
    assert not ears.mic and acts.ran == []


def test_hotkey_keeps_listening(rig):
    bar, ears, acts, _, say = rig
    bar.hotkey.emit()
    say("open brave")
    say("open brave")
    assert ears.mic and acts.ran == ["open", "open"]


def test_silence_closes_but_not_mid_sentence(rig):
    _, ears, _, m, _ = rig
    m.press(once=True)
    ears.stream = object()
    m._idle()
    assert ears.mic
    ears.stream = None
    m._idle()
    assert not ears.mic


def test_without_a_key_the_rest_is_explained(rig):
    bar, _, acts, _, say = rig
    bar.button.click()
    say("reply to dana")
    assert acts.ran == [] and "OPENAI_API_KEY" in bar.body.text()


def test_stop_keeps_the_conversation(rig):
    bar, _, _, m, _ = rig

    class FakeBrain:
        ready, log = True, []
        def __getattr__(self, name): return lambda *a: self.log.append(name)
    m.session.brain = FakeBrain()
    bar.button.click()
    bar.button.click()
    assert "discard" in FakeBrain.log and "close" not in FakeBrain.log
