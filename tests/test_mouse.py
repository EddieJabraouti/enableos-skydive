"""Holding the button down: strokes, long presses, and the button always coming up again."""
import threading

import pytest
from PIL import Image, ImageDraw

from enableos import actions, screen, win32
from enableos.catalog import Catalog
from enableos.screen import Element, Snapshot
from enableos.task import translate
from test_task import CLICK, DONE, play, wait  # noqa: F401


@pytest.fixture
def mouse(monkeypatch):
    log = []
    monkeypatch.setattr(win32, "move", lambda x, y: log.append((round(x), round(y))))
    monkeypatch.setattr(win32, "_button", lambda name, up=False: log.append("up" if up else "down"))
    monkeypatch.setattr(win32, "is_mine", lambda h: False)
    return log


def test_a_stroke_goes_through_every_point_with_the_button_down(mouse):
    win32.drag([(10, 10), (40, 10), (40, 60)], threading.Event())
    assert mouse[:2] == [(10, 10), "down"] and mouse[-1] == "up" and (40, 10) in mouse and mouse[-2] == (40, 60) and mouse.count("down") == 1


def test_the_button_comes_up_when_stopped(mouse):
    stop = threading.Event()
    stop.set()
    win32.drag([(10, 10), (900, 10)], stop)
    assert mouse == [(10, 10), "down", "up"]


def test_the_model_can_drag_draw_and_hold():
    assert translate({"do": "drag", "x": 1, "y": 2, "to": {"x": 3, "y": 4}}) == ("drag", {"x": 1, "y": 2, "path": [[3, 4]]})
    assert translate({"do": "drag", "path": [[1, 2], [3, 4], {"x": 5, "y": 6}]}) == ("drag", {"x": 1, "y": 2, "path": [[3, 4], [5, 6]]})
    assert translate({"do": "hold", "x": 1, "y": 2, "seconds": 2}) == ("drag", {"x": 1, "y": 2, "path": [], "seconds": 2})
    assert translate({"do": "hold", "keys": "w", "seconds": 2})[0] == "hold_keys"
    assert translate({"do": "drag", "x": 1, "y": 2, "path": [[3]]})[1]["path"] is None


def test_a_thin_line_counts_as_something():
    a = Image.new("RGB", (640, 360), "white")
    b = a.copy()
    ImageDraw.Draw(b).line((100, 100, 200, 160), fill="black")
    one, two = (screen.Shot("", 0, 0, 1.0, (640, 360), 7, None, i) for i in (a, b))
    assert screen.marked(one, two, [(100, 100), (200, 160)]) and not screen.marked(one, one, [(100, 100), (200, 160)])
    assert not screen.marked(one, two, [(400, 200), (500, 300)])


def test_a_wrapper_with_the_same_name_is_not_what_gets_pressed(monkeypatch):
    pressed = []
    monkeypatch.setattr(screen, "live_center", lambda el, snap: (15, 15))
    monkeypatch.setattr(screen, "is_web", lambda h: False)
    monkeypatch.setattr(screen, "activate", lambda el, *a: pressed.append(el.kind) or True)
    a = actions.Actions(Catalog([]), lambda q: True)
    a.show = lambda *x: None
    s = Snapshot("t", "x.exe", [Element("item", "Rectangle", (0, 0, 30, 30), 1), Element("button", "Rectangle", (4, 4, 26, 26), 2),
                                Element("item", "Files", (0, 40, 30, 60), 3), Element("button", "Files", (200, 0, 230, 30), 4)])
    a._press(s.elements[0], s)
    a._press(s.elements[2], s)
    assert pressed == ["button", "item"]


def test_choosing_what_is_already_chosen_does_not_drop_the_plan(play, monkeypatch):  # noqa: F811
    s = Snapshot("Draw", "g.exe", [Element("item", "Line", (0, 0, 30, 30)), Element("button", "Line", (4, 4, 26, 26), state="on"),
                                   Element("button", "Oval", (40, 0, 70, 30), state="off")], hwnd=7)
    monkeypatch.setattr(screen, "snapshot", lambda read=True: s)
    pick = lambda x, n: {"do": "click", "x": x, "y": 15, "label": n}
    p = play([[pick(15, "Line"), {"do": "drag", "x": 5, "y": 5, "to": {"x": 50, "y": 60}}], [pick(55, "Oval"), CLICK], [DONE]])
    p.world.frozen = True
    p.start("draw")
    wait(lambda: p.ends)
    assert "was already chosen" in p.api.asked[1] and p.acts == ["click_at", "drag", "click_at"]     # Oval is off, so that one did fail


@pytest.mark.parametrize("style,enabled,front", [(0x94000000, 1, 1), (0x94C00000, 1, 2), (0x94000000, 0, 2)])
def test_a_floating_toolbar_is_part_of_its_window_and_a_dialog_is_not(monkeypatch, style, enabled, front):
    fake = type("U", (), {"GetForegroundWindow": lambda s: 2, "GetWindow": lambda s, h, k: 1 if h.value == 2 else None, "GetWindowLongW": lambda s, h, i: style,
                          "IsWindowVisible": lambda s, h: 1, "IsWindowEnabled": lambda s, h: enabled})()
    monkeypatch.setattr(win32, "user32", fake)
    assert win32.foreground() == front
