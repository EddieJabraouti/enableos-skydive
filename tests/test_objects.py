"""Action + object against a pretend desktop, and the semantic layer when its model is installed."""
import pytest

from enableos import models
from enableos.catalog import Catalog, Entry
from enableos.reflex import Reflex, call

CAT = Catalog([Entry(n, n) for n in ("Discord", "Steam", "Google Chrome", "Spotify", "Notepad", "Dying Light")])
SCREEN = ["Library", "Store", "Send", "Reply", "Reply all", "Edit", "Edit", "Friends & Chat", "Mute"]
OPEN = {"discord", "google chrome", "chrome", "Discord", "Google Chrome"}


def reflex(semantic=None):
    return Reflex(CAT, lambda: SCREEN, lambda n: n in OPEN, semantic)


@pytest.mark.parametrize("text,want", [
    ("close Discord", call("window", action="close", app="discord")),
    ("quit chrome", call("window", action="close", app="chrome")),
    ("minimise Discord", call("window", action="minimize", app="discord")),
    ("put chrome on the left", call("window", action="snap_left", app="chrome")),
    ("click the library button", call("click_named", name="Library")),
    ("press reply all", call("click_named", name="Reply all")),
    ("click reply", call("click_named", name="Reply")),
    ("go to the store tab", call("click_named", name="Store")),
    ("click friends and chat", call("click_named", name="Friends & Chat")),
    ("press control shift t", call("press_keys", keys="ctrl+shift+t")),
    ("press enter", call("press_keys", keys="enter")),
    ("Type Hello Dana, thank you", call("type_text", text="Hello Dana, thank you")),
    ("take a screenshot", call("screenshot")), ("lock my computer", call("lock")),
    ("close this tab", call("shortcut", name="close tab")), ("undo that", call("shortcut", name="undo")),
])
def test_action_and_object(text, want):
    plan = reflex().parse(text)
    assert plan.calls == [want] and plan.complete


@pytest.mark.parametrize("text", ["close the door", "quit my job", "click the banana button", "press charges",
                                  "minimize the damage", "write an email to dana", "kill spotify"])
def test_objects_that_are_not_there(text):
    assert reflex().parse(text).calls == []


def test_two_controls_with_one_name_is_not_a_guess(monkeypatch):
    r = Reflex(CAT, lambda: ["Edit photo", "Edit video"])
    assert r.parse("click edit").calls == []


def test_type_then_press():
    assert reflex().parse("type hello there and press enter").calls == [
        call("type_text", text="hello there"), call("press_keys", keys="enter")]


@pytest.fixture(scope="module")
def smart():
    folder = models.HOME / models.MEANING
    if not (folder / "tokenizer.json").exists():
        pytest.skip("semantic model not downloaded")
    from enableos.semantic import Semantic
    return reflex(Semantic(folder))


@pytest.mark.parametrize("text,want", [
    ("it's way too loud in here", call("set_volume", change=-15)),
    ("I want to play some Dying Light", call("open", target="Dying Light")),
    ("I'm done with Discord", call("window", action="close", app="Discord", guessed=True)),
    ("these white windows are blinding me", call("set_theme", mode="dark")),
    ("that is way too noisy", call("set_volume", change=-15)),
    ("pair my headphones", call("open", target="bluetooth settings")),
])
def test_meaning(smart, text, want):
    assert smart.understand(text).calls == [want]


@pytest.mark.parametrize("text", [
    "how do I take a screenshot", "post this on Discord", "Discord crashed again yesterday", "uninstall Steam",
    "it's not too loud", "I'm done with Spotify", "what's the capital of France", "delete everything in downloads",
])
def test_meaning_stays_out_of_it(smart, text):
    assert smart.understand(text).calls == []


def test_no_part_of_a_request_is_dropped(smart):
    down, up = call("set_volume", change=-15), call("open", target="Discord")
    assert smart.understand("it's way too loud and open discord").calls == [down, up]
    assert smart.understand("open discord and it's way too loud").calls == [up, down]
    plan = smart.understand("it's way too loud and email dana about the party")
    assert plan.calls == [down] and plan.rest == "email dana about the party"
