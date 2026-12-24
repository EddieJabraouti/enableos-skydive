"""Joins the two lanes. The local decider goes first; the model gets whatever it leaves."""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Protocol

from . import media, places, screen, watch, win32
from .actions import Actions
from .brain import Brain
from .habits import Habits
from .models import MEANING
from .demo import DONE, TRY, WATCH, Demo
from .reflex import FILLER, TAIL, Reflex, clean
from .task import ONGOING, QUESTION, RESUME, Api, Player
from .tutor import Tutor

log = logging.getLogger(__name__)
STOP = re.compile(r"(?:(?:please|just|aria|no|ok|okay) )*(?:stop|cancel|abort|never ?mind|stop (?:it|that))(?: please)?")
YES = re.compile(r"(?:yes|yeah|yep|yup|sure|confirm|approve|do it|go ahead|yes please|yes do it)")
NO = re.compile(r"(?:no|nope|don't|do not|no thanks|deny|stop|cancel|never ?mind)")

FORGET = re.compile(r"(?:please )?(?:forget (?:that|it|this|what i (?:just )?(?:showed|taught) you)|unlearn (?:that|it|this))")
FORGET_ALL = re.compile(r"(?:please )?forget everything(?: (?:you(?:'ve)?|i) .+)?")
PAUSE = re.compile(r"(?:please )?(?:stop|pause|turn off|quit) (?:learning|watching me)(?: (?:from me|for now|now))?")
LEARN = re.compile(r"(?:please )?(?:start|resume|turn on|keep) (?:learning|watching me)(?: (?:from me|again|now))?")
QUIET = 15          # seconds after a request before ordinary use counts again
STATS = re.compile(r"(?:(?:show(?: me)?|what are|how are) )?(?:(?:my|your|the) )?(?:stats|statistics|numbers)|how (?:well )?are you (?:doing|adapting|learning)(?: so far)?|"
                   r"how much (?:have|did) you (?:cost|costed|spent|spend|saved|save)(?: me)?(?: so far| this week)?")
WRONG = re.compile(r"(?:no|nope|wrong|not (?:that|this)|that(?:'s| is| was)(?: not| the)? (?:it|right|wrong)|undo (?:that|it))\b.*")
LEARNED = re.compile(r"what (?:have|did) (?:you learned?|i (?:teach|taught) you)(?: so far)?")

CANNOT = re.compile(r"\b(?:can(?:'|’)?t|cannot|could(?:n(?:'|’)t| not)|unable|not able|did(?:n(?:'|’)t| not) (?:find|work)|failed|stuck)\b", re.I)


class View(Protocol):
    def state(self, name: str) -> None: ...
    def heard(self, text: str) -> None: ...
    def did(self, text: str, ms: float | None) -> None: ...
    def popup(self, text: str) -> None: ...
    def ask(self, text: str) -> None: ...
    def dismiss(self) -> None: ...
    def level(self, value: float) -> None: ...
    def point(self, rect: tuple, label: str) -> None: ...
    def task(self, text: str) -> None: ...
    def watching(self, on: bool) -> None: ...
    def passive(self, on: bool) -> None: ...


class Session:
    def __init__(self, catalog, view: View, key: str | None, model: str, actions=None, semantic=None,
                 screenshots: str = "allow", memory=None, budget: float = 0.5, task_model: str = "gpt-6-luna"):
        self.view = view
        self.reflex = Reflex(catalog, self.visible, lambda name: bool(win32.find_window(name)), semantic,
                             memory.recall if memory else lambda text, exact: None,
                             self._habit if memory else lambda text, loose: None)
        self.memory, self.spoke = memory, 0.0
        self.habits = Habits(memory.graph, catalog, self._engaged) if memory else None
        if memory and semantic:
            memory.graph.use(semantic._embed, MEANING)
        self.tutor = Tutor(memory, catalog, view, self.offer) if memory else None
        self.actions = actions or Actions(catalog, self.confirm, view.point, screenshots, memory)
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="hands")      # one at a time, in order
        self.eyes = ThreadPoolExecutor(1, thread_name_prefix="eyes")
        self.brain = Brain(key, model, self.model_call, self.observe, self.say, self.brain_state,
                           screenshots != "never") if key else None
        self.screenshots = screenshots
        if self.brain:
            self.brain.on_task = self._start_task
        self.player = Player(Api(key, task_model), self._play_act, self.actions, budget, view.task, self.task_ended, memory,
                             self._may_look) if key else None
        self.demo = Demo(Api(key, task_model), memory, view.task, self.demo_ended) if key and memory else None
        if self.brain:
            self.brain.on_watch = self._start_demo
        self.sorter = ThreadPoolExecutor(1, thread_name_prefix="sorter")
        self.sort_api = Api(key, task_model) if key else None
        self.around: Future | None = None   # what the user was looking at when they began to speak
        self.request, self.utterance = "", 0
        self.count: dict | None = None      # the request being measured
        self.way: tuple[int, float] | None = None       # the route just used or learned, for "no, not that"
        self.corrected = False              # they just said the last one was wrong: no shortcuts this time
        self.halted = threading.Event()     # replaced for every request; see _fresh
        self.fired: list = []
        self.results: list[Future] = []
        self.look_ahead: Future | None = None
        self.answer = False
        self.asking = threading.Event()
        self.answered = threading.Event()
        self.explained = False
        self.t_end: float | None = None     # when the user stopped talking; None while they still are

    def _habit(self, text: str, loose: bool):
        return self.memory.graph.find(text, self.habits.here, loose)

    def _engaged(self) -> bool:
        """The user is dealing with the agent, or it is working: not ordinary use."""
        return self.on_task or self.asking.is_set() or bool(self.tutor and self.tutor.lesson) or time.monotonic() - self.spoke < QUIET

    def watch_habits(self) -> None:
        """Runs from launch to quit, whether or not Talk is on."""
        if self.habits:
            watch.start()
            self.habits.start()
            self.view.passive(not self.memory.graph.paused)

    def set_learning(self, on: bool | None = None) -> None:
        """None switches it over: the button on the bar."""
        if not self.memory:
            self.view.did("learning is turned off in .env", None)
            return
        on = self.memory.graph.paused if on is None else on
        self.memory.graph.paused = not on
        self.view.passive(on)
        self.view.did("learning from how you work" if on else "learning paused", None)

    # ---- lifecycle ----
    def start(self) -> None:
        watch.start()
        if self.brain:
            self.brain.connect()
        self.eyes.submit(screen.snapshot)     # wakes accessibility in apps that build it on demand
        self.view.state("listening")

    def stop(self) -> None:
        """Closes the ears, not the conversation: the idle socket sends nothing and keeps the context."""
        if self.tutor:
            self.tutor.end(replaced=True)
        self.halt()
        self._drop_audio()
        self.view.state("off")

    def cut_off(self) -> None:
        """Muted in the middle of a sentence: forget the half that was heard, leave running work alone."""
        self._drop_audio()

    def halt(self) -> None:
        """Stop everything in flight, but keep listening."""
        self._fresh()
        self.view.dismiss()

    def _fresh(self) -> None:
        """The newest request wins: whatever the last one still had queued dies with its event."""
        self.halted.set()
        self.halted = threading.Event()
        self.reply(False)
        if self.demo:
            self.demo.cancel()
        if self.player:
            self.player.stop()
        if self.brain:
            self.brain.cancel()

    # ---- ears ----
    def on_start(self) -> None:
        self.fired, self.results, self.t_end = [], [], None
        self.utterance += 1
        if not self.asking.is_set():
            self._drop_audio()      # leftovers from an utterance that was cut off
            self.look_ahead = self.eyes.submit(screen.snapshot)     # ready before the sentence ends
            if self.brain:
                self.around = self.eyes.submit(self._around)

    def on_audio(self, pcm: bytes) -> None:
        if self.brain and not self.asking.is_set():
            self.brain.audio(pcm)

    def on_level(self, level: float) -> None:
        self.view.level(level)

    def on_partial(self, text: str) -> None:
        self.spoke = time.monotonic()
        self.view.heard(text)
        if not self.asking.is_set() and not self.on_task:
            for c in self.reflex.early(text)[len(self.fired):]:
                self._fire(c)

    def visible(self) -> list[str]:
        """Names on screen when the user began to speak. Empty while still looking: never block on it."""
        look = self.look_ahead
        if not look or not look.done() or look.exception():
            return []
        return [e.name for e in look.result().elements]

    def is_complete(self, text: str) -> bool:
        t = clean(text)
        if self.asking.is_set():
            return bool(YES.fullmatch(t) or NO.fullmatch(t))
        if STOP.fullmatch(t) or self.reflex.parse(text).complete:
            return True
        # The model will probably get this one. If the screen moved on while they spoke, look again now:
        # the rest of the pause hides the time it takes.
        look = self.look_ahead
        if look and look.done() and not look.exception() and look.result().mark != watch.count:
            self.look_ahead = self.eyes.submit(screen.snapshot)
        return False

    def on_final(self, text: str, silence_ms: float = 0) -> None:
        self.t_end = time.perf_counter() - silence_ms / 1000
        t = clean(text)
        if self.asking.is_set():        # answers to a confirmation never leave this PC
            self._drop_audio()
            if YES.fullmatch(t) or NO.fullmatch(t):
                self.reply(bool(YES.fullmatch(t)))
            return
        if STOP.fullmatch(t):
            self._drop_audio()
            self.halt()
            return
        if not t:                       # a cough or a door
            self._drop_audio()
            return
        self._decide(text, None)

    def submit(self, text: str) -> None:
        """Text takes the same path as speech."""
        self.on_start()
        self.t_end = time.perf_counter()
        self._decide(text, text)

    @property
    def on_task(self) -> bool:
        return bool((self.player and self.player.task) or (self.demo and self.demo.active))

    def _during_task(self, text: str, typed: str | None) -> None:
        """A task survives being talked over: it ends when told to stop, or for a different request."""
        if self.demo and self.demo.active:
            self._drop_audio()
            if DONE.fullmatch(clean(text)):
                self.demo.done()
            else:
                self.demo.narrate(text)
            return
        plan = self.reflex.parse(text)
        if plan.complete and all(c.tool == "set_volume" or c.tool == "media" and c.kwargs["action"] not in ("restart", "jump") for c in plan.calls):
            self._drop_audio()
            for c in plan.calls:
                self.pool.submit(self._act, c.tool, c.kwargs, self.halted)
        elif len(text.split()) > 1:         # single words are mostly noise
            self.sorter.submit(self._sort, text, typed, self.utterance)
        else:
            self._drop_audio()

    def _sort(self, text: str, typed: str | None, utterance: int) -> None:
        """Said while a job runs. Something else entirely replaces the job: it must not carry on with the old one."""
        try:
            halted = self.halted
            kind = self.player.sort(text, self.sort_api)
            log.info("said during a job: %s", kind)
            current = utterance == self.utterance       # else the model's copy of the audio is already the next sentence
            if halted.is_set():
                return
            if current and kind != "new":
                self._drop_audio()
            if kind == "not_for_me":
                return
            if kind == "about" and self.player.task:
                self._remember(f"user: {text}")
                self.player.steer(text)
                return
            self.player.stop()
            self.player.last = None
            self.fired, self.results, self.look_ahead = [], [], None
            self.around = self.eyes.submit(self._around)
            self._decide(text, typed if current else text)
        except Exception:
            log.exception("sorting what was said")

    def _around(self) -> str:
        """What "this" and "the video" mean right now. Nothing is said about a private window."""
        h = win32.foreground()
        app = places.app_id(h, win32.exe(h)) if h and not win32.is_mine(h) else ""
        if not app:
            return ""
        title = win32.title(h)
        m = media.current(title)
        return f"In front: {title[:150] or app} ({app})" + (f"\nPlaying: {m}" if m else "")

    def _route(self, text: str):
        """A way that worked before for this very request, or None."""
        if not self.memory or not self.player or not self.memory.routes.known:
            return None
        def here():
            h = win32.foreground()
            return places.app_id(h, win32.exe(h)) if h else ""
        try:
            return self.memory.routes.find(text, here)
        except Exception:
            log.exception("route")
            return None

    # ---- measuring: who did it, how long it took, what it cost; never what was said ----
    def _measure(self) -> None:
        self._measured()        # the one before, if nothing has closed it yet
        self._measured()
        self.count = {"t": self.t_end or time.perf_counter(), "lane": "local", "cost": self.brain.spent if self.brain else 0, "end": 0.0, "ok": True}

    def _measured(self, ok: bool | None = None, extra: float = 0) -> None:
        c, self.count = self.count, None
        if c and c["end"] and self.memory:
            spent = (self.brain.spent if self.brain else 0) - c["cost"]
            self.memory.tally.add(c["lane"], (c["end"] - c["t"]) * 1000, max(0, spent) + extra, c["ok"] if ok is None else ok)

    def _here(self) -> str:
        try:
            return self.around.result(1.5) if self.around else ""
        except Exception:
            return ""

    def task_ended(self, outcome: str, summary: str) -> None:
        log.info("job ended: %s (%s)", outcome, self.player.lane if self.player else "")
        if self.count and self.player:
            self.count.update(lane=self.player.lane, end=time.perf_counter())
            self._measured(outcome == "done", self.player.spent)
        if outcome == "done" and self.player and self.player.route:
            self.way = self.player.route, time.monotonic()
        if outcome == "done":
            self._remember(f"you finished: {summary}")
            self.view.did("finished", None)
            if summary and self.player and self.player.turns > 3:       # what they asked for is on the screen already
                self.view.popup(summary)
        else:
            self.say(summary)

    def _may_look(self) -> bool:
        """Asked once per job, not once per picture."""
        if self.screenshots != "ask":
            return self.screenshots == "allow"
        return self.confirm("Send pictures of the active window to OpenAI while I do this?")

    def _play_act(self, tool: str, args: dict, stop: threading.Event) -> str:
        return self.pool.submit(self._act, tool, args, stop).result()

    def _start_demo(self) -> None:
        def go():       # on the hands thread, because it may have to ask
            if self.screenshots == "never":
                self.view.popup("I can't watch while screenshots are turned off in .env.")
            elif not self.demo:
                self.view.popup("Learning is turned off in .env, so I can't learn from watching.")
            elif self.screenshots == "allow" or self.confirm("Watch, and send pictures of it to OpenAI when you say done?"):
                if self.tutor:
                    self.tutor.end(replaced=True)
                self.view.dismiss()
                self.demo.start()
        self.pool.submit(go)

    def demo_ended(self, title: str, message: str) -> None:
        self._remember(f"the user showed you how to: {title}" if title else "watching taught you nothing")
        self.view.popup(message)

    def _start_task(self, goal: str, done_when: str = "", route=None) -> None:
        if not self.player.task:
            self.view.dismiss()
            route = route or (None if self.corrected else self._route(goal))
            self.player.lane, self.player.route = "luna", None
            log.info("job: %s%s", goal, " (known way)" if route else "")
            before = [x for x in list(self.brain.history)[-7:] if x != f"user: {goal}"] if self.brain else []
            self.player.start(goal, done_when, "\n".join(
                x for x in (self._here(), "Before this, all finished or dropped:\n" + "\n".join(before) if before else "") if x), self.request, route)

    def _decide(self, text: str, typed: str | None) -> None:
        self.spoke = time.monotonic()
        if self.on_task:
            self._during_task(text, typed)
            return
        plain = TAIL.sub("", FILLER.sub("", clean(text) + " ").strip())
        if self.player and WATCH.fullmatch(plain):
            self._drop_audio()
            self._start_demo()
            return
        if self.player and TRY.fullmatch(clean(text)):
            self._drop_audio()
            self._start_task(f"Do what the user showed you{': ' + self.demo.title if self.demo and self.demo.title else ''}")
            return
        if self.tutor:
            if self._about_memory(clean(text)):
                self._drop_audio()
                return
            self.tutor.begin(text)
        self._remember(f"user: {text}")
        self.request = text
        self._measure()
        self.corrected = bool(self.way and WRONG.fullmatch(clean(text)) and time.monotonic() - self.way[1] < 30)
        if self.corrected:
            self.memory.routes.forget(self.way[0])
        self.way = None
        plan = self.reflex.understand(text)
        if typed is None and self.brain and self.brain.ready and any(c.tool in ("web_search", "type_text") for c in plan.calls):
            plan.rest = text        # the local transcript is too rough to search for or to type
            plan.calls = list(self.fired)
        if plan.calls[:len(self.fired)] == self.fired:
            for c in plan.calls[len(self.fired):]:
                self._fire(c)
            complete = plan.complete
        else:
            complete = False        # later words changed the meaning: let the model sort it out
        if complete:
            self._drop_audio()
            self.pool.submit(self._after_reflex, text, list(self.results), self.halted)
        elif not self.fired and not self.corrected and (route := self._route(text)):
            self._drop_audio()
            self._fresh()
            self._start_task(text, route=route)
        else:
            if not self.fired:
                self._fresh()
            self.pool.submit(self._hand_over, text, typed, list(self.results), self.halted)

    def _about_memory(self, t: str) -> bool:
        if FORGET.fullmatch(t) and self.way and time.monotonic() - self.way[1] < 120:
            self.memory.routes.forget(self.way[0])
            self.way = None
            self.view.did("forgotten", None)
        elif FORGET.fullmatch(t) and self.tutor.forget_last():
            self.view.did("forgotten", None)
        elif FORGET_ALL.fullmatch(t):
            def wipe():
                if self.confirm("Forget everything you have taught me?"):
                    self.tutor.memory.forget()
                    for h in logging.getLogger("enableos").handlers:
                        if hasattr(h, "erase"):
                            h.erase()
                    self.view.did("forgotten", None)
            self.pool.submit(wipe)
        elif PAUSE.fullmatch(t) or LEARN.fullmatch(t):
            self.set_learning(bool(LEARN.fullmatch(t)))
        elif STATS.fullmatch(t):
            self.view.popup(self.memory.tally.report())
        elif LEARNED.fullmatch(t):
            known = self.tutor.memory.known
            lines = [f"“{(r.verb + ' ' + r.said).strip()}”: {r.goal}" for r in known[:8]] + [self.memory.graph.summary()]
            if ways := list(self.memory.routes.known.values()):
                lines.append(f"{len(ways)} jobs I can repeat by myself, such as: " + "; ".join(r.goal[:50] for r in ways[-4:]) + ".")
            self.view.popup("\n".join(x for x in lines if x)
                            or "Nothing yet. When I can't do something, do it yourself and I'll remember.")
        else:
            return False
        return True

    def offer(self, question: str) -> bool:
        """A question about learning. Never talks over a question that is already open."""
        return not self.asking.is_set() and self.confirm(question)

    def _drop_audio(self) -> None:
        if self.brain:
            self.brain.discard()

    def _remember(self, line: str) -> None:
        if self.brain:
            self.brain.remember(line)

    # ---- lanes ----
    def _fire(self, c) -> None:
        if not self.fired:
            self._fresh()
        self.fired.append(c)
        self._moved_on(c.tool)
        self.results.append(self.pool.submit(self._act, c.tool, c.kwargs, self.halted))

    def _moved_on(self, tool: str) -> None:
        """After something else was done, “continue” no longer means the old job."""
        if self.player and not self.player.task and tool not in ("set_volume", "look", "wait"):
            self.player.last = None

    def _act(self, tool: str, args: dict, halted: threading.Event) -> str:
        out = self.actions.run(tool, args, halted)
        if self.tutor and tool not in ("look", "wait") and not halted.is_set():
            self.tutor.acted(tool, args, not out.startswith("error"))
        ms = (time.perf_counter() - self.t_end) * 1000 if self.t_end else None
        if tool not in ("wait", "look"):
            log.info("for %r: %s -> %s (%s)", self.request, tool if tool == "type_text" else f"{tool} {args}", out[:200],
                     f"{ms:.0f} ms" if ms else "mid-sentence")
        self._remember(f"you did: {tool} -> {out}")
        if self.count and tool != "look":
            self.count.update(end=time.perf_counter(), ok=not out.startswith("error"))
            if tool in ("habit", "usual", "replay") and self.count["lane"] == "local":
                self.count["lane"] = "habit"
        if out.startswith("error"):
            self.view.did(out.removeprefix("error: "), None)
        else:
            self.view.did("command finished" if tool == "run_powershell" else out, ms)
        return out

    def _after_reflex(self, text: str, results: list[Future], halted: threading.Event) -> None:
        outs = [f.result() for f in results]
        failed = any(o.startswith("error") for o in outs)
        if not (failed and self.brain and not halted.is_set()):
            self._measured()
        if not self.brain or halted.is_set():
            return
        if failed:
            self._hand_over(text, text, results, halted)
        else:
            self.brain.note(f"(handled locally, nothing to do) I said: {text}. Result: {'; '.join(outs)}")

    def _hand_over(self, said: str, typed: str | None, results: list[Future], halted: threading.Event) -> None:
        if halted.is_set():
            return
        t = clean(said)
        if self.player and self.screenshots != "never" and not results:
            if RESUME.fullmatch(t) and self.player.resume():
                self._drop_audio()
                return
            # Only without the quick model: it hears the voice itself, and names the job better than the local transcript.
            if not (self.brain and self.brain.ready) and ONGOING.search(t) and not QUESTION.match(t) and not media.WATCHING.search(t):     # plainly a long job: no need to ask the quick model first
                self._drop_audio()
                self._start_task(said)
                return
        if not self.brain or not self.brain.ready:
            self._gave_up()
            if self.explained:      # with Talk left on, a popup per stray sentence would be unbearable
                self.view.did("needs the AI model", None)
            else:
                self.explained = True
                self.view.popup("I didn't understand that as a command I can do on this PC alone. "
                                "Bigger requests need a working OPENAI_API_KEY.")
            return
        done = [f.result() for f in results]
        # A snapshot from the start of the sentence is current unless we just changed something.
        fresh = done or not self.look_ahead
        snap = (self.eyes.submit(screen.snapshot) if fresh else self.look_ahead).result()
        if halted.is_set():
            return
        self.actions.seen = snap
        self.actions.acted = False
        if self.memory and (hint := self.memory.graph.hint(said)):
            self.brain.note(f"(background, not a request; learned from watching the user) {hint}")
        if self.count:
            self.count["lane"] = "router"
        self.brain.now = self._here()
        self.view.state("working")
        if typed:
            self.brain.ask_text(typed, done, snap)
        else:
            self.brain.ask(done, snap, said)

    def say(self, text: str) -> None:
        self._remember(f"you said: {text}")
        if CANNOT.search(text):         # an answer to a question is not a failure
            self._gave_up()
        self.view.popup(text)

    def _gave_up(self) -> None:
        if self.tutor:
            self.tutor.gave_up()

    def model_call(self, tool: str, args: dict) -> Future:
        self._moved_on(tool)
        return self.pool.submit(self._act, tool, args, self.halted)

    def observe(self) -> tuple[screen.Snapshot, str | None]:
        before = self.actions.seen
        snap = self.eyes.submit(screen.settled, before, self.halted, 0.7 if self.actions.acted else 0).result()
        self.actions.acted = False
        self.actions.seen = snap
        shot, image = self.actions.shot, None
        if shot and shot.data_url:
            image, shot.data_url = shot.data_url, ""        # sent once; its geometry stays for click_at
        return snap, image

    def brain_state(self, s: str) -> None:
        log.info("model: %s", s)
        if s.startswith("error"):
            self.view.popup(s.removeprefix("error: "))
        if s == "ready" and self.count and self.count["lane"] == "router" and not self.on_task:
            self.count["end"] = self.count["end"] or time.perf_counter()        # answered in words
            self._measured()
        self.view.state({"connecting": "connecting", "offline": "offline"}.get(s, "listening"))

    # ---- confirmation ----
    def confirm(self, question: str) -> bool:
        """Blocks the hands thread until the user answers. No answer means no."""
        self.answer = False
        self.answered.clear()
        self.asking.set()
        self.view.ask(question)
        self.answered.wait(20)
        self.asking.clear()
        self.view.dismiss()
        return self.answer

    def reply(self, yes: bool) -> None:
        if self.asking.is_set():
            self.answer = yes
            self.answered.set()


class Keys(threading.Thread):
    """Ctrl+Alt+Space toggles listening; Esc twice stops everything."""

    def __init__(self, toggle, halt):
        super().__init__(daemon=True, name="keys")
        self.toggle, self.halt = toggle, halt

    def run(self) -> None:
        import ctypes
        from ctypes import wintypes
        u, msg = win32.user32, wintypes.MSG()
        if not u.RegisterHotKey(None, 1, 0x0001 | 0x0002 | 0x4000, 0x20):
            log.warning("Ctrl+Alt+Space is taken by another app; use the button on the bar instead")
        was, last = False, 0.0
        while True:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0312:
                    self.toggle()
            down = bool(u.GetAsyncKeyState(0x1B) & 0x8000)
            now = time.monotonic()
            if down and not was and now - win32.last_injected_esc > 0.3:
                if now - last < 0.5:
                    self.halt()
                last = now
            was = down
            time.sleep(0.02)
