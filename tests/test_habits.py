import threading

import pytest

from enableos import actions, habits, places, screen, win32
from enableos.catalog import Catalog, Entry
from enableos.graph import Graph, tidy_title
from enableos.habits import Habits, allowed, stable
from enableos.memory import Memory
from enableos.places import Place
from enableos.reflex import Reflex
from test_brain import wait

CAT = Catalog([Entry("Brave", "Brave"), Entry("Discord", "Discord")])
USAGE = "https://platform.openai.com/usage"


def used(m, times=4):
    """Several sittings: Discord, then osu!, then a page; inside Discord, settings and then a tab."""
    g, now = m.graph, 1_000_000.0
    for _ in range(times):
        now += 90_000
        g.visit("discord.exe", "Discord", "Discord", now=now)
        g.press("discord.exe", "discord.exe", "User Settings", now=now + 5)
        g.press("discord.exe", "discord.exe", "Voice and Video", now=now + 9)
        g.visit("osu!.exe", "osu!", "osu!", now=now + 60)
        g.visit("platform.openai.com", "platform.openai", "https://platform.openai.com/", USAGE, "Usage - OpenAI API", now=now + 120)
    return g


@pytest.fixture
def mem():
    m = Memory(":memory:")
    used(m)
    return m


def what(m, text, here="", loose=False):
    hit = m.graph.find(text, here, loose)
    return hit and (hit[0], [m.graph.nodes[i].name for i in hit[1].get("ids", [hit[1].get("id")])])


@pytest.mark.parametrize("said,name", [("open the usage page", "Usage - OpenAI API"), ("Can you pull up usage please", "Usage - OpenAI API"),
                                       ("open voice and video in discord", "Voice and Video"), ("open osu", "osu!")])
def test_a_habit_answers_a_request(mem, said, name):
    assert what(mem, said) == ("habit", [name])


@pytest.mark.parametrize("said", ["what is my usage", "usage", "open the usual suspects", "open garden", "open voice and video in slack", "delete usage"])
def test_other_requests_are_left_alone(mem, said):
    assert mem.graph.find(said) is None


def test_once_or_twice_is_not_a_habit():
    m = Memory(":memory:")
    used(m, 2)
    assert m.graph.find("open the usage page") is None and m.graph.usual() == []


def test_buttons_without_an_app_only_count_where_the_user_is(mem):
    assert what(mem, "open voice and video", "discord.exe") == ("habit", ["Voice and Video"])
    assert mem.graph.find("open voice and video", "osu!.exe") is None


def test_two_equal_matches_are_a_question(mem):
    now = 9_000_000.0
    for n in range(4):
        mem.graph.visit("aws.com", "aws", "https://aws.com/", "https://aws.com/usage", "Usage - AWS", now=now + n * 9000)
    assert mem.graph.find("open usage") is None and what(mem, "open usage aws")


def test_the_usual_follows_the_order_across_apps(mem):
    assert what(mem, "open my usual stuff") == ("usual", ["Discord", "osu!", "platform.openai"])
    assert what(mem, "set up my usual apps for osu")[1][0] == "osu!"


def test_menus_are_remembered_and_links_stay_inside_an_app(mem):
    g = mem.graph
    ids = {n.name: i for i, n in g.nodes.items()}
    assert g.before(ids["Voice and Video"]) == ids["User Settings"] and g.before(ids["User Settings"]) is None
    assert (ids["Voice and Video"], ids["osu!"]) not in [(a, b) for a in g.out for b in g.out[a]]


def test_flicking_between_windows_is_one_visit():
    g = Memory(":memory:").graph
    for n in range(20):
        g.visit("a.exe", "A", "A", now=1000.0 + n * 20), g.visit("b.exe", "B", "B", now=1010.0 + n * 20)
    assert [n.seen for n in g.nodes.values() if n.kind == "app"] == [1, 1]


def test_it_survives_a_restart_and_can_be_forgotten(tmp_path):
    import time
    m = Memory(tmp_path / "m.db")
    now = time.time()
    for n in range(4):
        m.graph.visit("x.com", "x", "https://x.com/", "https://x.com/lists", "My lists", now=now - n * 9000)
    m.save_notes("x.com", "menu on the left")
    m.graph.paused = True
    again = Memory(tmp_path / "m.db")
    assert again.graph.paused and again.graph.out == m.graph.out and again.graph.into == m.graph.into and len(again.graph.nodes) == len(m.graph.nodes)
    again.forget()
    assert not again.graph.nodes and not again.notes("x.com") and not again.graph.summary()


def test_old_one_offs_are_dropped(tmp_path):
    m = Memory(tmp_path / "m.db")
    m.graph.visit("a.exe", "A", "A", now=1000.0)
    assert not [n for n in Memory(tmp_path / "m.db").graph.nodes.values() if n.kind == "app"]


def test_the_model_only_gets_what_fits(mem):
    h = mem.graph.hint("check my usage costs", "discord.exe")
    assert USAGE in h and "User Settings then Voice and Video" in h
    assert mem.graph.hint("write a poem") == ""


def test_reflex_uses_habits_last(mem):
    r = Reflex(CAT, habits=lambda t, loose: mem.graph.find(t, "", loose))
    assert [c.tool for c in r.parse("open the usage page and mute").calls] == ["habit", "set_volume"]
    assert [c.tool for c in r.parse("open discord").calls] == ["open"]
    assert [c.tool for c in r.parse("open my usual stuff").calls] == ["usual"] and "habit" not in [c.tool for c in r.parse("don't open usage").calls]


def test_a_button_in_a_closed_menu_opens_the_menu_first(mem, monkeypatch):
    did, opened = [], []
    a = actions.Actions(CAT, lambda q: True, memory=mem)
    monkeypatch.setattr(win32, "foreground", lambda: 7)
    monkeypatch.setattr(win32, "exe", lambda h: "discord.exe" if opened else "x.exe")
    monkeypatch.setattr(screen, "snapshot", lambda read=True: screen.Snapshot())
    monkeypatch.setattr(a, "do_open", lambda target: opened.append(target) or "ok")
    monkeypatch.setattr(a, "do_click_when_ready", lambda name, exe: did.append(name) or "ok")
    out = a.run(*mem.graph.find("open voice and video in discord"))
    assert out == "pressed Voice and Video" and opened == ["Discord"] and did == ["User Settings", "Voice and Video"]
    assert a.run("usual", {"ids": (999,)}) == "opened "


@pytest.mark.parametrize("p,ok", [
    (Place("url", "https://github.com/a/b", "repo", "firefox.exe"), True), (Place("app", "Word", "essay", "word.exe"), True),
    (Place("private"), False), (Place("shell"), False), (None, False), (Place("app", "", "Bitwarden", "bitwarden.exe"), False),
    (Place("url", "https://www.my-bank.com/home", "Accounts", "firefox.exe"), False),
    (Place("url", "https://x.com/login", "X", "firefox.exe"), False), (Place("url", "https://x.com/a", "Sign in - X", "firefox.exe"), False)])
def test_sensitive_places_are_never_noted(p, ok):
    assert allowed(p) is ok


def test_searches_are_not_places():
    assert stable("https://www.google.com/search?q=my+illness") == "" and stable("https://youtube.com/watch?v=1#t") == "https://youtube.com/watch?v=1"
    assert tidy_title("(3) Inbox - Mail — Mozilla Firefox") == "Inbox - Mail" and tidy_title("Docs - Personal - Microsoft\u200b Edge") == "Docs"


def test_a_place_counts_once_it_stays_and_not_when_the_agent_left_it(monkeypatch):
    m = Memory(":memory:")
    h = Habits(m.graph, CAT, lambda: False)
    now = [Place("app", "Discord", "Discord", "discord.exe")]
    monkeypatch.setattr(win32, "foreground", lambda: 7)
    monkeypatch.setattr(win32, "exe", lambda x: now[0].exe)
    monkeypatch.setattr(win32, "title", lambda x: "t")
    monkeypatch.setattr(places, "current", lambda c, t: now[0])
    names = lambda: [n.name for n in m.graph.nodes.values() if n.kind == "app"]
    h._look(count=False), h._look(), h._look()
    assert names() == []
    now[0] = Place("app", "Brave", "Brave", "x.exe")
    h._look()
    assert names() == []
    h._look()
    assert names() == ["Brave"]


def test_it_stands_aside_while_the_user_talks_to_the_agent(monkeypatch):
    looks, busy = [], [True]
    monkeypatch.setattr(habits, "idle", lambda: 0)
    monkeypatch.setattr(habits, "LOOK", 0.02)
    m = Memory(":memory:")
    h = Habits(m.graph, CAT, lambda: busy[0])
    monkeypatch.setattr(h, "_look", lambda count=True: looks.append(count))
    h.start()
    threading.Event().wait(0.15)
    assert not looks
    busy[0] = False
    wait(lambda: len(looks) > 2)
    h.over.set()
    assert looks[0] is False and looks[1] is True


VEC = {"api costs": [1, 0, 0], "usage - open ai api": [.6, .8, 0], "osu": [0, 0, 1]}


def meaning(vec, asked=None):
    import numpy as np
    return lambda t: (asked is not None and asked.append(t)) or np.array(vec.get(t, [0, 0, 0]), np.float32)


def test_meaning_needs_a_clear_winner(mem):
    mem.graph.use(meaning(VEC), "a")
    wait(lambda: len(mem.graph._vectors) == 6)
    assert what(mem, "open api costs", loose=True) == ("habit", ["Usage - OpenAI API"]) and mem.graph.find("open api costs") is None
    mem.graph.use(meaning({**VEC, "osu": [.55, 0, 0]}), "b")          # another model: worked out again
    wait(lambda: len(mem.graph._vectors) == 6)
    assert mem.graph.find("open api costs", loose=True) is None


def test_fingerprints_are_saved_so_a_request_never_waits_for_them(tmp_path):
    import time
    now, asked = time.time(), []
    m = Memory(tmp_path / "m.db")
    m.graph.use(meaning(VEC, asked), "a")
    for n in range(4):
        m.graph.visit("x.com", "x", "https://x.com/", USAGE, "Usage - OpenAI API", now=now + n * 9000)
        assert ("usage - open ai api" in asked) == (n >= 2)         # the moment it becomes a habit, and only once
    assert asked.count("usage - open ai api") == 1
    again, asked2 = Memory(tmp_path / "m.db"), []
    again.graph.use(meaning(VEC, asked2), "a")
    assert what(again, "open api costs", loose=True) == ("habit", ["Usage - OpenAI API"]) and asked2 == ["api costs"]
    again.forget()
    assert not again.graph._vectors and not again.db.execute("select * from meaning").fetchall()


def test_the_same_words_are_looked_up_not_searched(mem, monkeypatch):
    from enableos import graph
    monkeypatch.setattr(graph.fuzz, "ratio", lambda *a: pytest.fail("searched"))
    assert what(mem, "open usage") == ("habit", ["Usage - OpenAI API"]) and what(mem, "open osu") == ("habit", ["osu!"])


def test_a_renamed_page_is_found_by_its_new_name_only(mem):
    mem.graph.visit("platform.openai.com", "platform.openai", "https://platform.openai.com/", USAGE, "Spending - OpenAI API", now=9e6)
    assert what(mem, "open spending") == ("habit", ["Spending - OpenAI API"]) and mem.graph.find("open usage") is None


def test_a_request_goes_from_speech_to_the_habit_without_a_model(mem, monkeypatch):
    from enableos.session import Session
    monkeypatch.setattr(screen, "snapshot", lambda read=True: screen.Snapshot())
    ran, shown = [], []

    class View:
        def __getattr__(self, n): return lambda *a: shown.append((n, *a))

    class Acts:
        def run(self, tool, args, stop): ran.append((tool, args)); return "ok"
    s = Session(CAT, View(), None, "m", Acts(), memory=mem)
    assert not s._engaged()
    s.on_start(), s.on_final("Can you open the usage page?")
    wait(lambda: ran)
    assert ran[0][0] == "habit" and mem.graph.nodes[ran[0][1]["id"]].target == USAGE and s._engaged()
    s.on_start(), s.on_final("Stop learning.")
    assert mem.graph.paused and ("passive", False) in shown
    s.on_start(), s.on_final("Start learning again.")
    s.on_start(), s.on_final("What have you learned?")
    assert not mem.graph.paused and any(x[0] == "popup" and "3 apps and sites" in x[1] for x in shown)
    s.stop()
