import json
import threading
import time

import pytest
from PIL import Image

from enableos import actions, screen, task, win32
from enableos.catalog import Catalog
from enableos.memory import Memory
from enableos.task import ONGOING, QUESTION, RESUME, Player, Refused, Task, translate
from test_brain import SCR, rig, wait  # noqa: F401

CLICK = {"do": "click", "x": 5, "y": 5}
DONE = {"do": "finish", "outcome": "done", "summary": "Won"}


class FakeApi:
    model = "gpt-6-luna"

    def __init__(self, script): self.script, self.asked = list(script), []

    def ask(self, content, stop):
        self.asked.append(content[0]["text"])
        step = self.script.pop(0) if self.script else [CLICK]
        if isinstance(step, Exception):
            raise step
        turn = step if isinstance(step, dict) else {"why": "x", "actions": step}
        return {"output": [{"type": "function_call", "arguments": json.dumps(turn)}], "usage": {"input_tokens": 1000, "output_tokens": 100}}


@pytest.fixture
def play(monkeypatch):
    """A screen that changes after each action unless told otherwise."""
    world = type("W", (), {"front": 7, "shade": 0, "frozen": False})()

    def look():
        return screen.Shot("data:x", 0, 0, 1.0, (640, 360), world.front, Image.new("L", (32, 18), world.shade % 256))
    monkeypatch.setattr(screen, "look", look)
    monkeypatch.setattr(screen, "snapshot", lambda read=True: screen.Snapshot("Game", "g.exe", hwnd=world.front))
    monkeypatch.setattr(win32, "foreground", lambda: world.front)
    acts, ends, status = [], [], []

    def act(tool, args, stop):
        acts.append(tool)
        world.shade += 0 if world.frozen else 40
        return "ok"

    def make(script, budget=1.0, memory=None, **kw):
        p = Player(FakeApi(script), kw.pop("act", act), type("A", (), {})(), budget, status.append,
                   lambda o, s: ends.append((o, s)), memory, **kw)
        p.acts, p.ends, p.status, p.world = acts, ends, status, world
        return p
    return make


def test_one_request_runs_until_finished(play):
    p = play([*[[CLICK]] * 25, [DONE]])
    p.start("win")
    wait(lambda: p.ends, 15)
    assert p.acts == ["click_at"] * 25 and p.ends == [("done", "Won")] and p.task is None and p.status[-1] == ""


def test_notes_and_moves_carry_over(play):
    m = Memory(":memory:")
    p = play([{"why": "study", "notes": "buy, then start", "app_notes": "shop is right", "actions": [CLICK]}, [DONE]], memory=m)
    p.start("win", "WIN shows")
    wait(lambda: p.ends)
    assert "none yet" in p.api.asked[0] and "buy, then start" in p.api.asked[1] and "shop is right" in p.api.asked[1] and "1. study -> click 5 5: screen changed" in p.api.asked[1]
    again = play([[DONE]], memory=m)
    again.start("win")
    wait(lambda: len(again.ends) == 2)
    assert "shop is right" in again.api.asked[0] and "buy, then" not in again.api.asked[0]            # remembered for the next game


def test_a_failed_move_drops_the_rest_of_the_plan_and_is_reported(play):
    p = play([[CLICK, CLICK, CLICK], [DONE]])
    p.world.frozen = True
    p.start("win")
    wait(lambda: p.ends)
    assert len(p.acts) == 1 and "nothing visible changed" in p.api.asked[1]


def test_it_stops_when_nothing_works(play):
    p = play([])
    p.world.frozen = True
    p.start("win")
    wait(lambda: p.ends, 10)
    assert p.ends[0][0] == "blocked" and len(p.acts) == task.STUCK


def test_it_cannot_finish_without_seeing_the_result(play):
    p = play([[CLICK, DONE], [DONE]])
    p.start("win")
    wait(lambda: p.ends)
    assert len(p.api.asked) == 2


def test_it_never_acts_on_a_window_the_user_switched_to(play):
    p = play([])
    ask = p.api.ask

    def switch(content, stop):
        p.world.front = 8 if len(p.api.asked) == 0 else p.world.front
        return ask(content, stop)
    p.api.ask, p.api.script = switch, [[CLICK], [DONE]]
    p.start("win")
    wait(lambda: p.ends)
    assert p.acts == [] and "another window came to the front" in p.api.asked[1]


def test_stop_steer_and_limits(play):
    gate = threading.Event()

    def slow(tool, args, stop):
        gate.wait(3)
        return "ok"
    p = play([], act=slow)
    p.start("win")
    wait(lambda: p.api.asked)
    p.steer("use the left side")
    gate.set()
    wait(lambda: len(p.api.asked) > 1)
    assert "use the left side" in p.api.asked[1]
    p.stop()
    n = len(p.api.asked)
    time.sleep(0.4)
    assert p.ends == [] and len(p.api.asked) <= n + 1 and p.task is None
    q = play([], budget=0.0004)
    q.start("win")
    wait(lambda: q.ends)
    assert q.ends[0][0] == "paused" and "keep going" in q.ends[0][1]
    assert q.resume() and q.task.goal == "win"
    q.stop()


def test_refusals_are_explained(play):
    p = play([Refused("model_not_found")])
    p.start("win")
    wait(lambda: p.ends)
    assert p.ends == [("blocked", "I had to stop: model_not_found")]
    p = play([], may_look=lambda: False)
    p.start("win")
    wait(lambda: len(p.ends) == 2)
    assert p.api.asked == []


def test_the_quick_model_hands_long_jobs_over(rig):  # noqa: F811
    b, s = rig
    got = []
    b.on_task = lambda *a: got.append(a)
    s.script = [[("start_task", {"goal": "sort these", "done_when": "sorted"})]]
    b.ask([], SCR)
    wait(lambda: got)
    time.sleep(0.2)
    assert got == [("sort these", "sorted")] and s.n == 1 and s.calls == []


def test_wording():
    for x in ("play this", "keep clicking until it stops", "solve the puzzle", "delete all the drafts one by one"):
        assert ONGOING.search(x) and not QUESTION.match(x)
    assert QUESTION.match("what is every item here") and not ONGOING.search("open steam")
    assert RESUME.fullmatch("keep going") and not RESUME.fullmatch("continue to checkout")


def test_every_move_maps_to_a_real_action():
    for do in task.ACT["parameters"]["properties"]["actions"]["items"]["properties"]["do"]["enum"]:
        if do != "finish":
            tool, args = translate({"do": do, "x": 1, "y": 2, "to": {"x": 3, "y": 4}, "keys": "a", "text": "t"})
            assert set(args) <= set(actions.inspect.signature(getattr(actions.Actions, "do_" + tool)).parameters)


def test_sight_controls_are_checked(monkeypatch):
    done, asked = [], []
    a = actions.Actions(Catalog([]), lambda q: asked.append(q) or False)
    a.shot = screen.Shot("", 100, 50, 2.0, (640, 360), 7)
    monkeypatch.setattr(win32, "tap", lambda *x, **k: done.append(x[:3]))
    monkeypatch.setattr(screen, "name_at", lambda x, y: "")
    monkeypatch.setattr(screen, "words_at", lambda x, y: "Play")
    monkeypatch.setattr(win32, "foreground", lambda: 7)
    assert a.run("click_at", {"x": 10, "y": 20}) == "clicked" and done == [(120, 90, "left")] and not asked
    assert a.run("click_at", {"x": 700, "y": 20}).startswith("error")
    monkeypatch.setattr(screen, "words_at", lambda x, y: "Buy 500 gems $4.99")
    assert "declined" in a.run("click_at", {"x": 1, "y": 2}) and len(done) == 1
    monkeypatch.setattr(win32, "foreground", lambda: 8)
    assert a.run("click_at", {"x": 1, "y": 2}).startswith("error") and len(done) == 1


def test_talking_over_a_task_does_not_replace_it(monkeypatch):
    from enableos import session as mod
    monkeypatch.setattr(mod.screen, "snapshot", lambda read=True: screen.Snapshot())
    sent, ran = [], []

    class View:
        def __getattr__(self, n): return lambda *a: None

    class FakePlayer:
        task = Task("play")
        last = None
        def sort(self, t, api): return "not_for_me" if "news" in t else "about"
        def steer(self, t): sent.append(t)
        def stop(self): sent.append("STOPPED")

    class Acts:
        def run(self, tool, args, stop=None): ran.append(tool); return "ok"
    s = mod.Session(Catalog([]), View(), None, "m", Acts())
    s.player = FakePlayer()
    for said in ("and that was the evening news", "close the window", "boom", "set the volume to twenty"):
        s.on_start(), s.on_partial(said), s.on_final(said)
    s.pool.submit(lambda: None).result()
    s.sorter.submit(lambda: None).result()
    assert sent == ["close the window"] and ran == ["set_volume"]
    s.on_start(), s.on_final("stop")
    assert sent[-1] == "STOPPED"


def test_a_simple_request_that_drags_on_is_handed_over(rig):  # noqa: F811
    b, s = rig
    got = []
    b.on_task = lambda *a: got.append(a)
    s.script = [[("click", {"id": i, "final": False})] for i in range(9)]
    b.ask([], SCR, "sort my inbox by sender")
    wait(lambda: got)
    time.sleep(0.2)
    assert got == [("sort my inbox by sender", "")] and len(s.calls) == 4


def test_a_planned_click_is_dropped_when_something_else_slid_into_place(play, monkeypatch):
    p = play([[CLICK, {"do": "click", "x": 300, "y": 200}], [DONE]])
    monkeypatch.setattr(screen, "moved", lambda a, b, x, y: x == 300)
    p.start("win")
    wait(lambda: p.ends)
    assert p.acts == ["click_at"] and "something else is there now" in p.api.asked[1]


def test_moved_looks_only_around_the_target():
    a = Image.new("L", (320, 180), 200)
    b = a.copy()
    b.paste(20, (0, 0, 60, 40))
    one, two = (screen.Shot("", 0, 0, 1.0, (1280, 720), 7, x) for x in (a, b))
    assert screen.moved(one, two, 100, 60) and not screen.moved(one, two, 900, 500)
    c, d = Image.new("RGB", (320, 180), "#fde68a"), Image.new("RGB", (320, 180), "#bbf7d0")     # equally bright
    one, two = (screen.Shot("", 0, 0, 1.0, (1280, 720), 7, x) for x in (c, d))
    assert screen.moved(one, two, 100, 60) and screen.difference(one, two) == 1


def test_a_near_miss_is_moved_onto_the_words_it_names(monkeypatch):
    from enableos.task import aim
    where = {"Book hotel": [(30, 170, 110, 185)], "Owner: Ana": [(30, 110, 100, 120), (30, 200, 100, 210)], "Save": [(900, 600, 940, 615)]}
    monkeypatch.setattr(screen, "find_text", lambda shot, text: where.get(text, []))
    assert aim(None, "Book hotel", 155, 103) == (70, 177, "")           # one row off
    assert aim(None, "Book hotel", 150, 190) == (150, 190, "")          # right already
    assert aim(None, "Owner: Ana", 155, 103) == (155, 103, "")          # says nothing about which one
    assert aim(None, "Gone", 5, 5) == (5, 5, "")
    assert "is at (920, 607)" in aim(None, "Save", 100, 100)[2]


def test_the_aim_is_checked_before_acting(play, monkeypatch):
    p = play([[{"do": "click", "x": 10, "y": 10, "label": "Save"}], [DONE]])
    monkeypatch.setattr(screen, "find_text", lambda shot, text: [(500, 300, 540, 315)])
    p.start("win")
    wait(lambda: p.ends)
    assert p.acts == [] and "is at (520, 307)" in p.api.asked[1]


def test_text_is_found_in_a_picture():
    from PIL import ImageDraw, ImageFont
    im = Image.new("RGB", (640, 360), "white")
    ImageDraw.Draw(im).text((40, 200), "Book hotel", font=ImageFont.truetype("arial.ttf", 20), fill="black")
    shot = screen.Shot("", 0, 0, 1.0, im.size, 7, None, im)
    (l, t, r, b), = screen.find_text(shot, "book hotel")
    assert abs(l - 40) < 8 and 195 < t < b < 230 and not screen.find_text(shot, "Pay rent")


def test_an_incomplete_drag_is_never_guessed_at(play):
    p = play([[{"do": "drag", "x": 480, "y": 165, "to": {"x": 790}}], [DONE]])
    p.start("win")
    wait(lambda: p.ends)
    assert p.acts == [] and "a drag needs" in p.api.asked[1]
