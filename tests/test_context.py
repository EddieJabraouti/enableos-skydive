"""A new request is about what is in front now, never about the last thing the agent was doing."""
import threading

import pytest

from enableos import media, screen, session as mod, task, tutor
from enableos.catalog import Catalog
from enableos.media import Media, pick
from enableos.memory import Memory, misfiled, vague
from enableos.reflex import Reflex
from enableos.task import Player, Refused, Task
from test_brain import SCR, rig, wait  # noqa: F401

CHESS = [["open", {"target": "https://www.chess.com/game/1"}]]


@pytest.fixture
def busy(monkeypatch):
    """A session in the middle of a chess job. `verdict` is what the model says about the next thing heard."""
    monkeypatch.setattr(mod.screen, "snapshot", lambda read=True: screen.Snapshot())
    monkeypatch.setattr(mod.Session, "_around", lambda self: "In front: A song - YouTube (youtube.com)")
    ran, asked = [], []

    class View:
        def __getattr__(self, n): return lambda *a: None

    class Acts:
        def run(self, tool, args, stop=None): ran.append((tool, args)); return "ok"

    class Brain:
        ready, now, history = True, "", ["user: play chess", "you did: open -> chess.com"]
        def ask_text(self, text, done, snap): asked.append((text, self.now))
        def ask(self, done, snap, said): asked.append(("(voice)", self.now))
        def __getattr__(self, n): return lambda *a: None
    s = mod.Session(Catalog([]), View(), None, "m", Acts())
    s.brain, s.ran, s.asked = Brain(), ran, asked
    s.player = Player(None, None, None, 1, lambda t: None, lambda *a: None)
    s.player.task = s.player.last = s.job = Task("play chess")

    def says(kind):
        class Api:
            model = "gpt-6-luna"
            def ask(self, content, *a):
                assert s.job.held.is_set() and "play chess" in content[0]["text"]
                if kind is None:
                    raise Refused("x")
                return {"output": [{"type": "function_call", "arguments": '{"kind": "%s"}' % kind}]}
        s.sort_api = Api()
    s.says = says
    return s


def test_a_different_request_replaces_the_running_job(busy):
    busy.says("new")
    busy.on_start(), busy.on_final("Play the video from the beginning.")
    wait(lambda: busy.ran)
    assert busy.ran == [("media", {"action": "restart"})] and busy.job.stop.is_set()
    assert not busy.player.task and not busy.player.resume()        # "continue" must not bring chess back


def test_the_model_is_told_what_is_in_front(busy):
    busy.says("new")
    busy.on_start(), busy.on_final("find the lyrics for this video")
    wait(lambda: busy.asked)
    assert busy.asked == [("(voice)", "In front: A song - YouTube (youtube.com)")] and busy.job.stop.is_set()


@pytest.mark.parametrize("kind,heard", [("about", ["castle early"]), ("not_for_me", []), (None, ["castle early"])])
def test_help_and_noise_leave_the_job_running(busy, kind, heard):
    busy.says(kind)
    busy.on_start(), busy.on_final("castle early")
    busy.sorter.submit(lambda: None).result()
    assert busy.job.said == heard and busy.player.task is busy.job and not busy.job.held.is_set() and not busy.ran


def test_a_new_job_knows_the_page_and_that_the_old_one_is_over(busy, monkeypatch):
    busy.player.task = None
    got = []
    monkeypatch.setattr(busy.player, "_go", got.append)
    busy.on_start()
    busy._start_task("summarise every comment here")
    q = Player._question(got[0], screen.Snapshot("t"), screen.Shot("data:x", 0, 0, 1.0, (9, 9), 7), "")[0]["text"]
    assert "youtube.com" in q and "finished or dropped" in q and q.index("Job: summarise") < q.index("Background")


def test_no_move_is_made_while_deciding(monkeypatch):
    acts, reply = [], {"output": [{"type": "function_call", "arguments": '{"why":"x","actions":[{"do":"press","keys":"a"}]}'}]}
    monkeypatch.setattr(screen, "snapshot", lambda read=True: screen.Snapshot("g", "g.exe", hwnd=7))
    from PIL import Image
    monkeypatch.setattr(screen, "look", lambda: screen.Shot("data:x", 0, 0, 1.0, (640, 360), 7, Image.new("L", (32, 18))))
    asked = threading.Event()

    class Api:
        model = "gpt-6-luna"
        def ask(self, *a): p.task and p.task.held.set(); asked.set(); return reply
    p = Player(Api(), lambda *a: acts.append(a) or "ok", type("A", (), {})(), 1, lambda s: None, lambda *a: None)
    p.start("win")
    assert asked.wait(3)
    threading.Event().wait(0.3)
    p.stop()
    threading.Event().wait(0.1)
    assert not acts


def test_rewinding_needs_no_model():
    r = Reflex(Catalog([]))
    for x in ("play the video from the beginning", "Play this YouTube video from the start.", "restart the song", "play it from the beginning",
              "can you play this from the beginning", "go back to the beginning of the video", "rewind this video", "start the video over from the beginning"):
        assert [c.kwargs for c in r.parse(x).calls] == [{"action": "restart"}], x
    for x in ("restart the computer", "play a video about cooking from the beginning", "start the show", "play chess", "start this video"):
        assert not any(c.kwargs.get("action") == "restart" for c in r.parse(x).calls), x


def test_the_video_is_the_one_in_front():
    song, video = Media("Song", "", True, 0, 9, False), Media("Clip", "", False, 0, 9, True)
    assert pick([song, video]) is video and pick([song]) is song
    assert pick([Media("Song", "", False, 0, 9, False)]) is None        # paused, and not what they are looking at
    assert media.shows("(3) A Song / Live - YouTube — Mozilla Firefox", "A Song / Live") and not media.shows("Chess.com", "A Song")


def test_a_bare_word_never_stands_for_one_place(tmp_path):
    m = Memory(tmp_path / "m.db")
    m.learn("play", CHESS, "open chess")
    assert m.known == [] and m.recall("play") is None
    assert [c.tool for c in Reflex(Catalog([]), learned=m.recall).parse("play").calls] == ["media"]
    assert m.recall("open blox fruits") is None and m.learn("open blox fruits", CHESS, "x") == m.recall("open blox fruits")
    assert vague("play it again") and not vague("play my game") and not tutor.related("play", "Play Chess Online for FREE")


def test_a_manual_is_kept_only_for_its_own_app():
    m = Memory(":memory:")
    wrong = "Chess.com game pages show a board; inspect it before taking a move."
    m.save_notes("youtube.com", wrong)
    assert m.notes("youtube.com") == "" and misfiled("youtube.com", wrong)
    for app, text in (("chess.com", wrong), ("youtube.com", "The player is at the left."), ("youtube.com", "YouTube links open twitch.tv"),
                      ("firefox.exe", "Firefox: type example.com and press Enter")):
        m.save_notes(app, text)
        assert m.notes(app) == text


def test_only_the_present_place_stays_in_the_conversation(rig):  # noqa: F811
    b, s = rig
    b.now = "In front: chess"
    b.ask([], SCR)
    wait(lambda: s.n == 1)
    b.now = "In front: youtube"
    b.ask([], SCR)
    wait(lambda: s.n == 2)
    now = [e["item"]["id"] for e in s.got if "<now>" in str(e.get("item"))]
    assert len(now) == 2 and [e["item_id"] for e in s.got if e["type"] == "conversation.item.delete"].count(now[0]) == 1


def test_the_log_stays_small_and_can_be_erased(tmp_path):
    import logging
    from enableos.__main__ import diary
    log, path = logging.getLogger("enableos"), tmp_path / "log.txt"
    before, level = list(log.handlers), log.level
    diary(path)
    mine = next(h for h in log.handlers if h not in before)
    try:
        log.info("for %r: open", "open brave")
        assert "open brave" in path.read_text("utf-8")
        mine.erase()
        assert not path.exists()
        log.info("again")
        assert "again" in path.read_text("utf-8") and "brave" not in path.read_text("utf-8")
    finally:
        log.removeHandler(mine)
        mine.close()
        log.setLevel(level)
