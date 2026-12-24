"""The voice model routes, the one that sees does the pressing, and it looks only once the page is there."""
import pytest
from PIL import Image

from enableos import actions, media, screen
from enableos.brain import Brain
from enableos.catalog import Catalog
from enableos.reflex import Reflex
from enableos.screen import Element, Shot, Snapshot
from test_brain import wait
from test_task import CLICK, DONE, play  # noqa: F401


def test_the_voice_model_has_no_hands():
    make = lambda pictures: {t["name"] for t in Brain("k", "m", None, None, None, None, pictures).tools}
    assert not make(True) & {"click", "press_keys", "look", "type_text"} and {"start_task", "web_search", "media"} <= make(True)
    assert "click" in make(False) and "start_task" not in make(False)       # without pictures there is nobody else to do it


@pytest.mark.parametrize("site,url", [
    ("youtube", "https://www.youtube.com/results?search_query=slow+jamz"), ("YouTube.com", "https://www.youtube.com/results?search_query=slow+jamz"),
    ("spotify", "https://open.spotify.com/search/slow%20jamz"), ("bandcamp", "https://www.google.com/search?q=slow+jamz+bandcamp")])
def test_searching_a_site_is_one_step(monkeypatch, site, url):
    went = []
    a = actions.Actions(Catalog([]), lambda q: False)
    monkeypatch.setattr(actions.Actions, "_start", staticmethod(lambda u, label: went.append(u) or label))
    a.run("web_search", {"query": "slow jamz", "site": site})
    assert went == [url]


def test_play_and_pause_are_not_a_toggle():
    r = Reflex(Catalog([]))
    act = lambda x: [c.kwargs.get("action") for c in r.parse(x).calls]
    assert act("play the song") == ["play"] and act("pause") == ["pause"] and act("play slow jamz") == []


def test_play_says_so_when_it_already_is(monkeypatch):
    async def found(window): return [media.Media("Song", "", True, 0, 9, True)]
    monkeypatch.setattr(media, "_all", found)
    with pytest.raises(RuntimeError, match="already playing"):
        media.play("", True)


def test_the_map_says_which_part_and_where():
    s = Snapshot("t", "x.exe", [Element("button", "Reply", (100, 200, 140, 220)), Element("item", "general", (0, 0, 20, 20))],
                 body=["## Messages", "hello " * 400, 0, "## popup: Quick switcher", 1])
    m = s.map(Shot("", 20, 10, 2.0, (9, 9)))
    assert m.index("## Messages") < m.index('button "Reply" @50,100') < m.index("## popup") < m.index("general")
    short = s.map(Shot("", 20, 10, 2.0, (9, 9)), 120)
    assert "hello" not in short and "Reply" in short and "general" in short     # prose goes first, controls stay


def test_the_last_move_ends_a_small_job_without_another_look(play):  # noqa: F811
    p = play([{"why": "x", "last": True, "actions": [CLICK]}, [DONE]])
    p.start("click it")
    wait(lambda: p.ends)
    assert p.ends == [("done", "")] and len(p.api.asked) == 1 and p.turns == 1
    q = play([{"why": "x", "last": True, "actions": [CLICK]}, [DONE]])
    q.world.frozen = True
    q.start("click it")
    wait(lambda: len(q.ends) == 2)
    assert len(q.api.asked) == 2 and "nothing visible changed" in q.api.asked[1]        # it did not work, so it is not over


def test_the_words_win_over_a_wrong_number():
    from enableos.task import check
    s = Snapshot("t", "x", [Element("link", "realflowweb", (0, 0, 9, 9)), Element("link", "Slow Jamz (Official Video)", (0, 9, 9, 19)),
                            Element("button", "Reply", (0, 0, 1, 1)), Element("button", "Reply", (0, 5, 1, 6)), Element("button", "", (0, 7, 1, 8))])
    a = {"id": 0}
    assert check(s, a, "Slow Jamz") == "" and a["id"] == 1
    assert "look again" in check(s, {"id": 0}, "Reply") and check(s, {"id": 3}, "Reply") == "" and check(s, {"id": 4}, "Send") == ""


@pytest.mark.parametrize("web,kind", [(True, "treeitem"), (False, "treeitem"), (True, "link")])
def test_list_entries_on_a_page_get_a_real_click(monkeypatch, web, kind):
    did = []
    el = Element(kind, "the hangout", (0, 0, 20, 20), ref=object())
    a = actions.Actions(Catalog([]), lambda q: False)
    a.seen = Snapshot("t", "discord.exe", [el], hwnd=7)
    monkeypatch.setattr(screen, "is_web", lambda h: web)
    monkeypatch.setattr(screen, "live_center", lambda e, s: (10, 10))
    monkeypatch.setattr(screen, "activate", lambda *x: did.append("automation") or True)
    monkeypatch.setattr(actions.win32, "at", lambda x, y: 7)
    monkeypatch.setattr(actions.win32, "tap", lambda *x, **k: did.append("mouse"))
    assert a.run("click", {"id": 0}).startswith("clicked") and did == ["mouse" if web and kind == "treeitem" else "automation"]


def test_a_highlight_does_not_end_the_job(play, monkeypatch):  # noqa: F811
    p = play([{"why": "x", "last": True, "actions": [CLICK]}, [DONE]])
    monkeypatch.setattr(screen, "difference", lambda a, b: 0.002)
    p.start("open it")
    wait(lambda: p.ends)
    assert len(p.api.asked) == 2 and "only a detail changed" in p.api.asked[1]


def test_it_waits_for_the_page_before_looking(play, monkeypatch):  # noqa: F811
    p = play([])
    shades = [0, 0, 90, 180, 180, 180]
    pic = lambda v: Shot("", 0, 0, 1.0, (640, 360), 7, Image.new("RGB", (32, 18), (v, v, v)))
    seen = []
    monkeypatch.setattr(p, "_see", lambda t: seen.append(1) or pic(shades[min(len(seen), 5)]))
    from enableos.task import Task
    p._settle(Task("x"), pic(0))
    assert len(seen) == 4           # saw it change, then saw it stand still


def test_rough_words_are_left_to_the_model_that_heard_them(monkeypatch):
    from enableos import session as mod
    monkeypatch.setattr(mod.screen, "snapshot", lambda read=True: Snapshot())
    ran, asked = [], []

    class View:
        def __getattr__(self, n): return lambda *a: None

    class Acts:
        def run(self, tool, args, stop=None): ran.append(tool); return "ok"

    class FakeBrain:
        ready, now, history = True, "", []
        def ask(self, done, snap, said): asked.append(said)
        def __getattr__(self, n): return lambda *a: None
    s = mod.Session(Catalog([]), View(), None, "m", Acts())
    s.brain = FakeBrain()
    s.on_start(), s.on_final("google store slow job jams")
    wait(lambda: asked)
    assert ran == []
    s.submit("google slow jamz")            # typed text is exact
    wait(lambda: ran)
    assert ran == ["web_search"]


def test_a_link_inside_a_heading_is_still_a_link(monkeypatch):
    """Video titles, headlines and search results are built this way. The entries also say which part of the app they are in."""
    from types import SimpleNamespace as N
    U = screen.U

    def node(kind, name, rect, role=""):
        props = {U.UIA_AriaRolePropertyId: role}
        return N(CachedControlType=kind, CachedName=name, CachedBoundingRectangle=N(left=rect[0], top=rect[1], right=rect[2], bottom=rect[3]),
                 CachedHasKeyboardFocus=False, CachedIsEnabled=True, CachedIsPassword=False, GetCachedPropertyValue=props.get)
    nodes = [node(50026, "", (0, 0, 500, 500), "main"), node(50020, "Slow Jamz", (10, 10, 200, 30)), node(50005, "Slow Jamz", (10, 10, 200, 30)),
             node(50020, "Slow Jamz", (10, 10, 200, 30)), node(50026, "Switcher", (100, 100, 300, 300), "dialog"),
             node(50007, "clips", (110, 110, 290, 130)), node(50000, "Help", (600, 0, 640, 20))]
    found = N(Length=len(nodes), GetElement=nodes.__getitem__)
    monkeypatch.setattr(screen, "_uia", lambda: N(ElementFromHandle=lambda h: N(FindAllBuildCache=lambda *a: found)))
    monkeypatch.setattr(screen, "_request", lambda uia: (None, None))
    s = Snapshot("t", "firefox.exe", hwnd=7)
    screen._read_controls(s)
    assert [(e.kind, e.name) for e in s.elements] == [("link", "Slow Jamz"), ("item", "clips"), ("button", "Help")]
    assert s.body == ["## main content", 0, "## main content > popup: Switcher", 1, "## rest of the window", 2]
