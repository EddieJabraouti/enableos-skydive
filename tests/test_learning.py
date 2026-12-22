import time

import pytest

from enableos import actions, places, screen, tutor, win32
from enableos.catalog import Catalog, Entry
from enableos.memory import Memory, sound
from enableos.places import Place
from enableos.reflex import Reflex
from enableos.tutor import Did, Lesson, verdict

BLOX = [["open_place", {"place": "2753915549"}]]
CAT = Catalog([Entry("Brave", "Brave"), Entry("Word", "Word"), Entry("Roblox Player", "R")])


@pytest.fixture
def mem():
    m = Memory(":memory:")
    m.learn("open blocks fruits", BLOX, "join")
    return m


@pytest.mark.parametrize("said", ["open blox fruits", "Open Blocks Fruits.", "launch block fruits", "play blox fruit",
                                  "hey can you open black's fruits please", "open bloxfruits on roblox", "I want to play blocks fruits"])
def test_any_transcription_finds_it(mem, said):
    p = Reflex(CAT, learned=mem.recall).parse(said)
    assert p.complete and [c.tool for c in p.calls] == ["replay"]


@pytest.mark.parametrize("said", ["close blocks fruits", "open fruit ninja", "open black ops", "open brave", "open word",
                                  "what is blox fruits", "don't open blox fruits", "open blocks"])
def test_other_requests_do_not(mem, said):
    assert "replay" not in [c.tool for c in Reflex(CAT, learned=mem.recall).parse(said).calls]


def test_works_inside_a_longer_request(mem):
    p = Reflex(CAT, learned=mem.recall).parse("open blox fruits and set the volume to thirty")
    assert [c.tool for c in p.calls] == ["replay", "set_volume"] and p.complete


def test_scores_corrections_and_forgetting(mem, tmp_path):
    first = mem.recall("open blox fruits")
    mem.judge(first, True)
    assert mem.get(first).score == 3
    second = mem.learn("open blox fruits", [["open", {"target": "https://x.com/"}]], "x")
    assert mem.recall("open blocks fruits") == second and len(mem.known) == 1
    mem.judge(second, False), mem.judge(second, False)
    assert mem.recall("open blox fruits") is None           # failed twice: stop using it
    disk = Memory(tmp_path / "m.db")
    i = disk.learn("open blox fruits", BLOX, "join")
    disk.learn("get my game going", BLOX, "join")           # two phrases, one routine
    again = Memory(tmp_path / "m.db")
    assert {r.id for r in again.known} == {i} and len(again.known) == 2
    again.forget(i)
    assert not again.known and not again.db.execute("select * from phrase").fetchall()


go = lambda kind, target, about="", exe="b.exe": Did("go", exe, place=Place(kind, target, about, exe))
click = lambda name, exe="b.exe": Did("click", exe, name)
GAME = go("roblox", "2753915549", "Roblox", places.ROBLOX)


@pytest.mark.parametrize("items,kw,want", [
    ([click("Roblox", "shell"), click("x", "r.exe"), Did("gap"), GAME], dict(screen_text="Blox Fruits loading"), "learn"),
    ([click("Roblox", "shell"), GAME], {}, "ask"),
    ([click("Play")], dict(told=False), "nothing"),                         # never asks about background talk
    ([GAME], dict(failed=False, told=False, done=[["web_search", {"query": "blocks fruits"}]], screen_text="Blox Fruits"), "learn"),
    ([GAME], dict(said="open roblox", failed=False, told=False, screen_text="Roblox"), "nothing"),
    ([go("url", "https://youtube.com/watch?v=1", "Cats - YouTube")],
     dict(said="open youtube", failed=False, done=[["open", {"target": "https://youtube.com"}]]), "nothing"),
    ([GAME], dict(replaced=True), "nothing"),
    ([GAME], dict(private=True, screen_text="Blox Fruits"), "nothing"),
    ([click("Blox Fruits"), Did("gap", "b.exe"), click("Play")], {}, "lost"),
    ([click("Inbox")], dict(failed=False), "nothing"),                      # it worked, and life went on
    ([go("url", "https://r.com/Blox-Fruits", "Blox Fruits - Roblox")], dict(failed=False), "learn"),
    ([click("Blox Fruits"), Did("gap", "news.exe"), go("url", "https://n.com/", "News", "news.exe")], {}, "learn"),
    ([], {}, "nothing"),
])
def test_verdicts(items, kw, want):
    l = Lesson(items=items, **{"said": "open blocks fruits", "failed": True, "told": True, **kw})
    what, steps = verdict(l)
    assert what == want and (what not in ("learn", "ask") or len(steps) == 1)


def test_roblox_itself_is_not_mistaken_for_the_game():
    for text in ("Roblox", "Roblox Player Roblox", "Roblox Home Avatar Party More Continue"):
        assert not tutor.related("open blocks fruits", text)
    assert tutor.related("open blocks fruits", "Home Charts Blox Fruits 412K playing")


def test_only_what_matters_is_kept():
    items = [click("Start", "shell"), go("app", "Brave"), click("Games"), go("url", "https://a.com/x"), click("Like")]
    assert tutor.to_steps(tutor.simplify(items)) == [["open", {"target": "https://a.com/x"}],
                                                     ["click_when_ready", {"name": "Like", "exe": "b.exe"}]]


@pytest.mark.parametrize("raw,want", [
    ("example.com/watch?v=1", "https://example.com/watch?v=1"), ("https://u:p@a.com/x?token=abc#f", "https://a.com/x"),
    ("https://a.com/cb?code=9&x=1", "https://a.com/cb"), ("cats and dogs", ""), ("file:///C:/x", ""), ("javascript:alert(1)", ""), ("", "")])
def test_addresses_lose_their_secrets(raw, want):
    assert places.tidy(raw) == want


def test_roblox_log_gives_the_first_game_joined(tmp_path):
    t = lambda s: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(s))
    now = time.time()
    (tmp_path / "a.log").write_text(
        f"{t(now - 500)},1,a,6 [FLog::Output] ! Joining game 'old' place 111 at 1.1.1.1\n"
        f"{t(now + 1)},1,a,6 [FLog::Output] ! Joining game 'x' place 2753915549 at 1.1.1.1\n"
        f"{t(now + 9)},1,a,6 [FLog::GameJoinLoadTime] Report game_join_loadtime: placeid:7449423635, join_time:0\n")
    assert places.roblox_place(now, tmp_path) == "2753915549"
    assert places.roblox_place(now + 60, tmp_path) == ""


def test_replay_runs_each_step_and_stops_at_a_failure(monkeypatch, mem):
    started, asked = [], []
    monkeypatch.setattr(actions.os, "startfile", started.append)
    a = actions.Actions(CAT, lambda q: asked.append(q) or False, memory=mem)
    assert a.run("replay", {"id": mem.recall("open blox fruits")}).startswith("did what you showed me")
    assert started == ["roblox://experiences/start?placeId=2753915549"]
    bad = mem.learn("clear it out", [["click_when_ready", {"name": "Delete all", "exe": "x.exe"}], BLOX[0]], "x")
    assert a.run("replay", {"id": bad}).startswith("error: step 1 of 2") and len(asked) == 1 and len(started) == 1
    assert a.run("open_place", {"place": "1&x=calc"}).startswith("error")


def test_a_lesson_from_clicks_to_memory(monkeypatch):
    """The real watching loop, with a scripted hand and screen."""
    t0, here = time.monotonic(), Place("url", "https://a.com/", "Home", "b.exe")

    class U:
        def GetSystemMetrics(self, n): return 0
        def GetAsyncKeyState(self, k): return 0x8000 if k == 1 and 0.3 < time.monotonic() - t0 < 0.36 else 0
        def WindowFromPoint(self, p): return 1
    monkeypatch.setattr(win32, "user32", U())
    monkeypatch.setattr(win32, "foreground", lambda: 1)
    monkeypatch.setattr(win32, "is_mine", lambda h: False)
    monkeypatch.setattr(win32, "exe", lambda h: "b.exe")
    monkeypatch.setattr(win32, "cursor", lambda: (5, 5))
    monkeypatch.setattr(tutor, "point", lambda x, y: ("some tile", "b.exe"))
    monkeypatch.setattr(places, "current", lambda c, s: here if time.monotonic() - t0 < 0.6 else
                        Place("url", "https://a.com/Blox-Fruits", "Blox Fruits", "b.exe"))
    monkeypatch.setattr(screen, "snapshot", lambda: screen.Snapshot("Blox Fruits"))
    monkeypatch.setattr(tutor.time, "sleep", lambda s: None)
    shown = []
    view = type("V", (), {"did": lambda self, t, ms: shown.append(t), "watching": lambda self, on: None})()
    m = Memory(":memory:")
    tu = tutor.Tutor(m, CAT, view, lambda q: pytest.fail("should not need to ask"))
    tu.begin("open blocks fruits")
    tu.gave_up()
    end = time.monotonic() + 5
    while not shown and time.monotonic() < end:
        threading_wait()
    assert m.get(m.recall("open blox fruits")).steps == [["open", {"target": "https://a.com/Blox-Fruits"}]]
    assert tu.forget_last() and not m.known


def threading_wait():
    import threading
    threading.Event().wait(0.02)


def test_sound():
    assert sound("blocks fruits") == sound("Blox Fruits") and sound("photo") == sound("foto")


def test_a_title_that_animates_is_still_the_same_place():
    assert Place("app", "Terminal", "* working", "t.exe") == Place("app", "Terminal", "+ working", "t.exe")


def test_turning_to_another_app_ends_the_part_that_counts():
    items = [click("Blox Fruits"), click("Play"), click("Mail", "shell"), go("app", "Mail", "Mail", "mail.exe")]
    assert tutor.until_moved_on("open blocks fruits", items) == items[:2]
    assert tutor.until_moved_on("open blocks fruits", [*items[:2], GAME]) == [*items[:2], GAME]


def test_a_game_that_loads_slowly_is_still_learned(monkeypatch):
    """The user clicks once, then waits far longer than the normal pause while the game starts."""
    t0 = time.monotonic()
    t = lambda: time.monotonic() - t0

    class U:
        def GetSystemMetrics(self, n): return 0
        def GetAsyncKeyState(self, k): return 0x8000 if k == 1 and 0.3 < t() < 0.36 else 0
        def WindowFromPoint(self, p): return 1
    monkeypatch.setattr(win32, "user32", U())
    monkeypatch.setattr(win32, "foreground", lambda: 1)
    monkeypatch.setattr(win32, "is_mine", lambda h: False)
    monkeypatch.setattr(win32, "exe", lambda h: "x.exe")
    monkeypatch.setattr(win32, "cursor", lambda: (5, 5))
    monkeypatch.setattr(tutor, "IDLE", 0.6)
    monkeypatch.setattr(tutor, "point", lambda x, y: ("Roblox Player", "shell"))
    monkeypatch.setattr(places, "current", lambda c, s: Place("shell", exe="shell") if t() < 0.6 else
                        Place("app", "Roblox Player", "Roblox", places.ROBLOX) if t() < 2.2 else GAME.place)
    monkeypatch.setattr(screen, "snapshot", lambda: screen.Snapshot("Roblox", body=["Blox Fruits"]))
    m, view = Memory(":memory:"), type("V", (), {"__getattr__": lambda s, n: lambda *a: None})()
    tu = tutor.Tutor(m, CAT, view, lambda q: True)
    tu.begin("open blocks fruits")
    tu.gave_up()
    end = time.monotonic() + 8
    while not m.known and time.monotonic() < end:
        threading_wait()
    assert m.get(m.recall("open blox fruits")).steps == BLOX
