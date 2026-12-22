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
    s.elements.append(Element("edit", "To", (0, 0, 9, 9), state='focused, contains "Dana"'))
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


def test_look_uses_the_active_windows_monitor_not_the_mouses(monkeypatch):
    import mss
    left, right = ({"left": x, "top": 0, "width": 64, "height": 48} for x in (0, 64))
    grabbed = []

    class Fake:
        monitors = [{}, left, right]
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def grab(self, mon):
            grabbed.append(mon)
            return type("Raw", (), {"size": (64, 48), "bgra": bytes(64 * 48 * 4)})
    monkeypatch.setattr(mss, "MSS", Fake)
    monkeypatch.setattr(screen.win32, "cursor", lambda: (5, 5))
    monkeypatch.setattr(screen, "_middle", lambda h: (100, 20))
    assert screen.look().left == 64 and grabbed == [right]
