import threading
import threading

from enableos import ocr, screen
from enableos.screen import Element, Snapshot


def snap(*names, hwnd=1, title="App", text=()):
    els = [Element("button", n, (0, 0, 9, 9)) for n in names]
    return Snapshot(title, "app.exe", els, body=[*range(len(els)), *text], hwnd=hwnd)


def test_likely_picks_what_was_named():
    s = snap("Library", "Store", "Library settings", "Reply", "Reply all")
    assert s.likely("click the library button") == [0]
    assert s.likely("reply all to this") == [4]
    assert s.likely("open the thing") == [] and s.likely("") == []


def test_likely_offers_every_equal_match():
    assert snap("Edit", "Edit", "Save").likely("click edit") == [0, 1]


def test_changes():
    a = snap("Play", "Stop")
    assert "nothing visible changed" in snap("Play", "Stop").changes(a)
    assert 'new: button "Pause"' in snap("Pause", "Stop").changes(a) and 'gone: button "Play"' in snap("Pause", "Stop").changes(a)
    c, d = snap("Mute"), snap("Mute")
    d.elements[0].state = "on"
    assert d.changes(c) == 'now: button "Mute" (on)'
    assert "different window" in snap("Play", hwnd=2).changes(a)
    assert "most of the content" in snap(*map(str, range(40))).changes(a)


def test_text_marks_order_state_and_cuts():
    s = snap("Send", text=["Hello Dana"])
    s.elements.append(Element("edit", "To", (0, 0, 9, 9), state='focused, contains "Dana"', id=1))
    s.body.append(1)
    s.cut = 3
    out = s.text("press send")
    assert '[0] button "Send"\n  Hello Dana\n[1] edit "To" (focused, contains "Dana")' in out
    assert "probably: [0]" in out and "3 more items" in out


def test_settled_returns_as_soon_as_something_changes(monkeypatch):
    a, b = snap("Play"), snap("Pause")
    frames = [snap("Play"), b, snap("Never")]
    monkeypatch.setattr(screen, "snapshot", lambda: frames.pop(0))
    assert screen.settled(a, threading.Event()) is b


def test_ocr_line_splits_at_wide_gaps():
    row = [("STORE", (0, 0, 50, 10)), ("LIBRARY", (80, 0, 140, 10)), ("Big", (200, 0, 220, 10)), ("Picture", (224, 0, 260, 10))]
    assert [t for t, _ in ocr.split(row)] == ["STORE", "LIBRARY", "Big Picture"]


def test_look_sees_only_the_active_window(monkeypatch):
    grabbed = []

    class U:
        def GetWindowRect(self, h, ref):
            r = ref._obj
            r.left, r.top, r.right, r.bottom = 100, 50, 400, 250
            return 1
    monkeypatch.setattr(screen.win32, "user32", U())
    monkeypatch.setattr(screen.win32, "foreground", lambda: 1)
    monkeypatch.setattr(screen.win32, "is_mine", lambda h: False)
    monkeypatch.setattr(screen, "grab", lambda m, a: grabbed.append(a) or ((a["width"], a["height"]), bytes(a["width"] * a["height"] * 4)))
    shot = screen.look()
    assert grabbed == [{"left": 100, "top": 50, "width": 300, "height": 200}] and (shot.left, shot.top) == (100, 50)


def test_numbers_stay_put_and_updates_say_what_moved():
    def read(*names, hwnd=9):
        s = Snapshot("App", "a.exe", [Element("button", n, (0, 0, 9, 9), key=(n,)) for n in names], body=[*range(len(names))], hwnd=hwnd)
        screen._number(s)
        return s
    pad = [f"Item {i}" for i in range(20)]
    a, b = read("Save", "Open", *pad), read("New", "Save", *pad)
    num = {e.name: e.id for e in a.elements}
    assert b.by_id(num["Save"]).name == "Save" and b.by_id(num["Open"]) is None
    up = b.update(a, "click save")
    assert f"gone: [{num['Open']}]" in up and "new, at the top:" in up and f"probably: [{num['Save']}]" in up
    b2 = read("New", "Save", *pad)
    b2.elements[1].state = "focused"
    assert b2.update(b) == f'now [{num["Save"]}] button "Save" (focused)'
    assert read("Save", hwnd=10).update(b) is None          # another window: send it whole


def test_our_own_captures_leave_the_bar_out(monkeypatch):
    class Shot:
        size, bgra = (10, 4), b"\xff" * 160
    class M:
        def grab(self, area): return Shot
    class U:
        def IsWindowVisible(self, h): return True
        def GetWindowRect(self, h, ref):
            r = ref._obj
            r.left, r.top, r.right, r.bottom = 103, 49, 106, 52
            return 1
    monkeypatch.setattr(screen.win32, "user32", U())
    monkeypatch.setattr(screen, "own_bars", {1})
    monkeypatch.setattr(screen, "own_ghosts", set())
    _, px = screen.grab(M(), {"left": 100, "top": 50, "width": 10, "height": 4})
    black = {(i % 10, i // 10) for i in range(40) if px[i * 4:i * 4 + 4] == bytes(4)}
    assert black == {(x, y) for x in (3, 4, 5) for y in (0, 1)}


def test_a_focus_change_alone_is_not_the_result(monkeypatch):
    def shot(state="", *more):
        els = [Element("button", "Go", (0, 0, 9, 9), state=state), *(Element("edit", m, (0, 0, 9, 9)) for m in more)]
        return Snapshot("App", "a.exe", els, body=[*range(len(els))], hwnd=1)
    reads = [shot("focused"), shot("focused"), shot("focused", "New name")]
    monkeypatch.setattr(screen, "snapshot", lambda: reads.pop(0))
    assert len(screen.settled(shot(), threading.Event()).elements) == 2
