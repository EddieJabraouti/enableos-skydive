"""Jobs that worked are repeated without a model, checked at every step, and dropped when wrong."""
import pytest
from PIL import Image

from enableos import screen, win32
from enableos.brain import price
from enableos.memory import Memory
from enableos.routes import arrived, expectation, locate, meant
from enableos.screen import Element, Snapshot
from enableos.session import STATS, WRONG
from enableos.tally import WEEK
from test_context import busy  # noqa: F401
from test_task import DONE, FakeApi, Player, wait

APP = "chat.exe"


def page(title, *names):
    return Snapshot(title, APP, [Element("item", n, (0, i * 20, 100, i * 20 + 18), area="Servers") for i, n in enumerate(names)], hwnd=7)


HOME = "Home", "2 unread, the hangout", "work", "gaming"
HANGOUT = "the hangout", "general", "memes", "clips"


@pytest.fixture
def app(monkeypatch):
    """A small app: pressing the hangout goes there, pressing anything else goes to a dead end."""
    w = type("W", (), {"at": HOME, "acts": [], "ends": [], "broken": False})()
    shades = {"Home": 0, "the hangout": 120, "Lost": 200}
    monkeypatch.setattr(screen, "snapshot", lambda read=True: page(*w.at))
    monkeypatch.setattr(screen, "look", lambda: screen.Shot("data:x", 0, 0, 1.0, (640, 360), 7, Image.new("L", (32, 18), shades[w.at[0]])))
    monkeypatch.setattr(win32, "foreground", lambda: 7)
    monkeypatch.setattr(win32, "exe", lambda h: APP)
    w.memory = Memory(":memory:")

    def act(tool, args, stop):
        w.acts.append((tool, args))
        name = next((n for i, n in enumerate(w.at[1:]) if i == args.get("id")), "")
        w.at = HANGOUT if "hangout" in name and not w.broken else ("Lost", "nothing")
        return "ok"

    def run(goal, script, route=None, risk=None, may_look=lambda: True, heard=""):
        acts = type("A", (), {"risk": lambda self, t, a: risk})()
        w.player = p = Player(FakeApi(script), act, acts, 1, lambda s: None, lambda o, s: w.ends.append(o), w.memory, may_look=may_look)
        n = len(w.ends)
        p.start(goal, heard=heard, route=route)
        wait(lambda: len(w.ends) > n, 15)
        return p
    w.run = run
    return w


PRESS = [{"do": "click", "id": 0, "label": "2 unread, the hangout"}]


def learned(app):
    app.run("Go to the hangout server", [PRESS, [DONE]], heard="go to the hang out server")
    return next(iter(app.memory.routes.known.values()))


def test_the_second_time_needs_no_model(app):
    r = learned(app)
    app.at, app.acts[:] = ("Home", "work", "gaming", "5 mentions, the hangout"), []     # moved, and another count
    found = app.memory.routes.find("open the hang out", lambda: APP)
    assert found is r
    p = app.run("open the hang out", [], route=found, may_look=lambda: False)           # no picture may be sent
    assert app.ends[-1] == "done" and p.api.asked == [] and p.spent == 0 and p.lane == "route" and app.acts == [("click", {"id": 2})]


@pytest.mark.parametrize("gone", [True, False])
def test_a_way_that_fails_goes_to_the_model_and_is_not_trusted_again(app, monkeypatch, gone):
    r = learned(app)
    app.at = ("Home", "work") if gone else HOME
    app.broken = not gone
    monkeypatch.setattr("enableos.task.Player._until", staticmethod(lambda t, ok, most: (s := screen.snapshot()) if ok(screen.snapshot()) else None))
    p = app.run("open the hangout", [[DONE]], route=r)
    assert "Tried the way that worked before" in p.api.asked[0] and p.lane == "luna"
    assert app.memory.routes.find("open the hangout", lambda: APP) is None


def test_risky_or_corrected_jobs_are_not_kept(app):
    app.run("Go to the hangout server", [PRESS, [DONE]], risk="this sends something")
    assert not app.memory.routes.known
    app.at = HOME
    app.memory.graph.paused = True
    app.run("Go to the hangout server", [PRESS, [DONE]])
    assert not app.memory.routes.known


def test_a_failed_job_is_not_kept(app):
    app.run("Go to the hangout server", [PRESS, [{"do": "finish", "outcome": "blocked", "summary": "no"}]])
    assert app.ends == ["blocked"] and not app.memory.routes.known


def test_only_the_same_request_finds_it(app):
    learned(app)
    find = lambda t, here=APP: app.memory.routes.find(t, lambda: here)
    for t in ("go to the hangout", "Open the hangout server please", "take me to the hang out"):
        assert find(t), t
    for t in ("mute the hangout", "leave the hangout server", "go to the hangout and say hi", "don't open the hangout", "go to the first server",
              "open the hangout 2", "go to work", "open it", "server", ""):
        assert not find(t), t
    assert not find("go to the hangout", "other.exe") and find("go to the hangout in chat", "other.exe")    # from elsewhere, name the app


def test_words_about_the_moment_are_never_a_route():
    assert meant("click the first video") is None and meant("open that one") is None and meant("open the memes channel")[0] == ["memes"]


def test_names_are_found_despite_counts_but_never_guessed():
    step = {"name": "2 unread, the hangout", "kind": "item", "area": "Servers"}
    assert locate(page("x", "a", "9 mentions, the hangout"), step).id == 1
    assert locate(page("x", "the hangout", "1 unread, the hangout"), step) is None
    assert locate(page("x", "the hangover"), step) is None


def test_arrival_is_checked():
    e = expectation(page(*HOME), page(*HANGOUT), APP)
    assert arrived(page(*HANGOUT), APP, e) and not arrived(page(*HOME), APP, e) and not arrived(page(*HANGOUT), "b.exe", e)
    assert expectation(page(*HOME), page(*HOME), APP) is None


def test_luna_hears_of_related_ways(app):
    learned(app)
    assert "the hangout” in Servers" in app.memory.routes.hint("mute the hangout", APP)
    assert not app.memory.routes.hint("open settings", APP) and not app.memory.routes.hint("mute the hangout", "b.exe")
    app.at = HOME
    p = app.run("mute the hangout", [[DONE]])
    assert "worked before like this" in p.api.asked[0]


def test_everything_forgotten_includes_ways_and_numbers(app):
    learned(app)
    app.memory.tally.add("route", 100, 0, True)
    app.memory.forget()
    assert not app.memory.routes.known and "Nothing measured" in app.memory.tally.report()


def test_the_report():
    t = Memory(":memory:").tally
    for lane, ms, cost, at in (("local", 50, 0, 900), ("route", 900, 0, 950), ("luna", 5000, .002, 960), ("router", 1000, .001, 970), ("luna", 1, 1, -WEEK)):
        t.add(lane, ms, cost, lane != "luna", 1e9 + at)
    said = t.report(1e9 + 1000)
    assert "4 requests, 50% done without AI (the week before: 0%)" in said
    assert "1 used something learned from you, typically in 0.9 s" in said and "2 needed AI, typically 3.0 s each, $0.003" in said and "1 did not work" in said


def test_ways_to_ask():
    for x in ("stats", "show me my stats", "how are you doing", "how much have you cost me this week"):
        assert STATS.fullmatch(x), x
    for x in ("no not that", "wrong server", "that's not it", "nope"):
        assert WRONG.fullmatch(x), x
    assert not WRONG.fullmatch("open notes") and not STATS.fullmatch("open the stats page")


def test_the_price_of_listening():
    use = {"input_token_details": {"audio_tokens": 1000, "text_tokens": 1000, "cached_tokens_details": {"text_tokens": 1000}}, "output_token_details": {"text_tokens": 100}}
    assert price(use) == pytest.approx((1000 * 10 + 1000 * .06 + 100 * 2.4) / 1e6) and price({}) == 0


def test_no_not_that_forgets_the_way(busy):  # noqa: F811
    m = Memory(":memory:")
    busy.memory, busy.player.task = m, None
    i = m.routes.learn("go to the hangout", "", APP, [["find", {"name": "x", "kind": ""}]], {"app": APP, "title": "x", "marks": []})
    busy.way = i, __import__("time").monotonic()
    busy._decide("no not that one", None)
    assert not m.routes.known and busy.corrected


def test_your_own_words_find_it_however_the_model_put_it():
    r, e = Memory(":memory:").routes, {"app": APP, "title": "x", "marks": []}
    r.learn("Open the memes (text channel) in Discord in the hangout server/tab.", "open the memes channel", APP, [["find", {"name": "memes", "kind": ""}]], e)
    assert r.find("go to memes", lambda: APP) and not r.find("mute memes", lambda: APP)
    for _ in range(2):      # nothing on screen says "play", so once is not enough
        r.learn("Play Slow Jamz by Kanye West", "play slow gems by carne west", APP, [["find", {"name": "Kanye West - Slow Jamz", "kind": ""}]], e)
    assert r.find("play slow jams by kanye west", lambda: APP) and not r.find("play slow gems by carne west", lambda: APP)
    r.learn("Go to my chat with fellows", "go to my chat with fellers", APP, [["find", {"name": "fellers (direct message)", "kind": ""}]], e)
    assert r.find("open my chat with fellers", lambda: APP)            # where it ended shows which of the two was heard right
    r.judge(r.find("go to memes", lambda: APP).id, False)
    assert not r.find("go to memes", lambda: APP) and r.db.execute("select count(*) from route").fetchone()[0] == 2


def test_a_way_to_something_with_another_name_must_work_twice():
    r = Memory(":memory:").routes
    way, end = [["find", {"name": "Minecraft SMP", "kind": ""}]], {"app": APP, "title": "minecraftsmp", "marks": []}
    say = "Go to the Discord server Minecraft SMP (the hangout)", "go to the hangout server", APP
    r.learn(*say, way, end)
    assert not r.find("go to the hangout", lambda: APP) and not r.hint("the hangout", APP)
    r.learn(*say, [["find", {"name": "the hangout", "kind": ""}]], {**end, "title": "thehangout"})      # the right one wins at once
    assert r.find("go to the hangout", lambda: APP).steps[0][1]["name"] == "the hangout" and not r.unsure
    for _ in range(2):
        assert not r.find("go to my class page", lambda: APP)
        r.learn("go to my class page", "", APP, way, end)
    assert r.find("go to my class page", lambda: APP)


def test_luna_can_overrule_a_swapped_name(app):
    p = app.run("Go to Minecraft SMP", [[DONE]], heard="go to the hangout")
    assert "go by what the user said: go to the hangout" in p.api.asked[0]


def test_what_was_pressed_is_named_by_what_is_its_own():
    row = lambda y, n: [Element("item", n, (0, y, 300, y + 20)), Element("text", "Name", (0, y, 100, y + 20))]     # every row has a "Name" cell
    s = Snapshot("Files", "e.exe", [*row(0, "Receipts"), *row(20, "Packing lists")])
    assert s.under(50, 30).name == "Packing lists" == s.under(50, 30, "packing lists").name and s.under(500, 30) is None
