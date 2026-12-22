import pytest

from enableos.catalog import Catalog, Entry, steam_games
from enableos.reflex import Reflex, call

CAT = Catalog([
    Entry("Steam", "steam"), Entry("Brave", "Brave"), Entry("Google Chrome", "Chrome"), Entry("Notepad", "np"),
    Entry("Visual Studio Code", "code"), Entry("Antigravity", "a"), Entry("Antigravity IDE", "b"),
    Entry("Dying Light", "steam://rungameid/239140", "game", r"D:\x"),
    Entry("BioShock Legacy Edition", "steam://rungameid/409710", "game", r"A:\b"),
    Entry("Command and Conquer", "steam://rungameid/1", "game", r"A:\c"),
])
R = Reflex(CAT)
OPEN = lambda t: call("open", target=t)
DL = call("open_game_files", game="Dying Light")


@pytest.mark.parametrize("text,calls", [
    ("Go to steam and open dying Light System files", [OPEN("Steam"), DL]),
    ("Go to Steam and open dyeing light system files", [OPEN("Steam"), DL]),
    ("Real quick make PC dark mode", [call("set_theme", mode="dark")]),
    ("turn off dark mode", [call("set_theme", mode="light")]),
    ("switch to light mode please", [call("set_theme", mode="light")]),
    ("Open Bio shock", [OPEN("BioShock Legacy Edition")]),
    ("launch command and conquer", [OPEN("Command and Conquer")]),
    ("open chrome", [OPEN("Google Chrome")]),
    ("open vs code", [OPEN("Visual Studio Code")]),
    ("open antigravity", [OPEN("Antigravity")]),
    ("Set the volume to thirty percent", [call("set_volume", level=30)]),
    ("Set the volume to 30%", [call("set_volume", level=30)]),
    ("volume to forty five", [call("set_volume", level=45)]),
    ("Open my downloads folder and mute the sound", [OPEN("downloads"), call("set_volume", mute=True)]),
    ("Open Brave then minimize this window", [OPEN("Brave"), call("window", action="minimize")]),
    ("OpenBrave then minimized this window", [OPEN("Brave"), call("window", action="minimize")]),
    ("open blue tooth settings", [OPEN("bluetooth settings")]),
    ("go to github dot com", [OPEN("https://github.com")]),
    ("and open notepad", [OPEN("Notepad")]),
])
def test_handles(text, calls):
    plan = R.parse(text)
    assert plan.calls == calls and plan.complete


@pytest.mark.parametrize("text", [
    "Do not open steam", "don't open steam", "open steam no wait open brave", "open steam if it is closed",
    "Reply to the last email and say I will be late", "why is steam so slow", "how do I open steam",
    "open steam settings", "delete my downloads folder", "turn chrome dark mode on", "open the door", "light",
    "set the volume to nine hundred", "open", "steam", "",
    "open bios hawk",  # too far from BioShock to act on alone; the model lane hears the audio
])
def test_leaves_alone(text):
    assert R.parse(text).calls == []


def test_mixed_request_keeps_the_rest_for_the_model():
    plan = R.parse("open brave and find me a cheap flight to denver")
    assert plan.calls == [OPEN("Brave")] and plan.rest == "find me a cheap flight to denver"


def test_early_needs_a_closed_clause():
    assert R.early("go to steam") == []
    assert R.early("go to steam and") == [OPEN("Steam")]
    assert R.early("go to steam and open dying") == [OPEN("Steam")]
    assert R.early("launch command and conquer") == []
    assert R.early("close this window and") == []
    assert R.early("do not open steam and") == []


def test_steam_manifests(tmp_path):
    apps = tmp_path / "steamapps"
    apps.mkdir()
    lib = str(tmp_path).replace("\\", "\\\\")
    (apps / "libraryfolders.vdf").write_text(f'"libraryfolders" {{ "0" {{ "path" "{lib}" }} }}')
    (apps / "appmanifest_239140.acf").write_text('"appid" "239140"\n"name" "Dying Light"\n"installdir" "Dying Light"')
    [g] = steam_games(tmp_path)
    assert g.name == "Dying Light" and g.path == str(apps / "common" / "Dying Light")
