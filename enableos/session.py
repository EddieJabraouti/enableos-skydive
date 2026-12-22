"""Joins the two lanes. The local decider goes first; the model gets whatever it leaves."""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Protocol

from . import screen, win32
from .actions import Actions
from .brain import Brain
from .reflex import Reflex, clean

log = logging.getLogger(__name__)
STOP = re.compile(r"(?:(?:please|just|aria|no|ok|okay) )*(?:stop|cancel|abort|never ?mind|stop (?:it|that))(?: please)?")
YES = re.compile(r"(?:yes|yeah|yep|yup|sure|confirm|approve|do it|go ahead|yes please|yes do it)")
NO = re.compile(r"(?:no|nope|don't|do not|no thanks|deny|stop|cancel|never ?mind)")


class View(Protocol):
    def state(self, name: str) -> None: ...
    def heard(self, text: str) -> None: ...
    def did(self, text: str, ms: float | None) -> None: ...
    def popup(self, text: str) -> None: ...
    def ask(self, text: str) -> None: ...
    def dismiss(self) -> None: ...
    def level(self, value: float) -> None: ...
    def point(self, rect: tuple, label: str) -> None: ...


class Session:
    def __init__(self, catalog, view: View, key: str | None, model: str, actions=None, semantic=None):
        self.view = view
        self.reflex = Reflex(catalog, self.visible, lambda name: bool(win32.find_window(name)), semantic)
        self.actions = actions or Actions(catalog, self.confirm, view.point)
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="hands")      # one at a time, in order
        self.eyes = ThreadPoolExecutor(1, thread_name_prefix="eyes")
        self.brain = Brain(key, model, self.model_call, self.observe, self.say, self.brain_state) if key else None
        self.halted = threading.Event()     # replaced for every request; see _fresh
        self.fired: list = []
        self.results: list[Future] = []
        self.look_ahead: Future | None = None
        self.answer = False
        self.asking = threading.Event()
        self.answered = threading.Event()
        self.explained = False
        self.t_end: float | None = None     # when the user stopped talking; None while they still are

    # ---- lifecycle ----
    def start(self) -> None:
        if self.brain:
            self.brain.connect()
        self.eyes.submit(screen.snapshot)     # wakes accessibility in apps that build it on demand
        self.view.state("listening")

    def stop(self) -> None:
        """Closes the ears, not the conversation: the idle socket sends nothing and keeps the context."""
        self.halt()
        self._drop_audio()
        self.view.state("off")

    def halt(self) -> None:
        """Stop everything in flight, but keep listening."""
        self._fresh()
        self.view.dismiss()

    def _fresh(self) -> None:
        """The newest request wins: whatever the last one still had queued dies with its event."""
        self.halted.set()
        self.halted = threading.Event()
        self.reply(False)
        if self.brain:
            self.brain.cancel()

    # ---- ears ----
    def on_start(self) -> None:
        self.fired, self.results, self.t_end = [], [], None
        if not self.asking.is_set():
            self._drop_audio()      # leftovers from an utterance that was cut off
            self.look_ahead = self.eyes.submit(screen.snapshot)     # ready before the sentence ends

    def on_audio(self, pcm: bytes) -> None:
        if self.brain and not self.asking.is_set():
            self.brain.audio(pcm)

    def on_level(self, level: float) -> None:
        self.view.level(level)

    def on_partial(self, text: str) -> None:
        self.view.heard(text)
        if not self.asking.is_set():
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
        return bool(STOP.fullmatch(t)) or self.reflex.parse(text).complete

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

    def _decide(self, text: str, typed: str | None) -> None:
        self._remember(f"user: {text}")
        plan = self.reflex.understand(text)
        if plan.calls[:len(self.fired)] == self.fired:
            for c in plan.calls[len(self.fired):]:
                self._fire(c)
            complete = plan.complete
        else:
            complete = False        # later words changed the meaning: let the model sort it out
        if complete:
            self._drop_audio()
            self.pool.submit(self._after_reflex, text, list(self.results), self.halted)
        else:
            if not self.fired:
                self._fresh()
            self.pool.submit(self._hand_over, text, typed, list(self.results), self.halted)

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
        self.results.append(self.pool.submit(self._act, c.tool, c.kwargs, self.halted))

    def _act(self, tool: str, args: dict, halted: threading.Event) -> str:
        out = self.actions.run(tool, args, halted)
        ms = (time.perf_counter() - self.t_end) * 1000 if self.t_end else None
        log.info("%s %s -> %s (%s)", tool, args, out, f"{ms:.0f} ms" if ms else "mid-sentence")
        self._remember(f"you did: {tool} -> {out}")
        if out.startswith("error"):
            self.view.did(out.removeprefix("error: "), None)
        else:
            self.view.did("command finished" if tool == "run_powershell" else out, ms)
        return out

    def _after_reflex(self, text: str, results: list[Future], halted: threading.Event) -> None:
        outs = [f.result() for f in results]
        if not self.brain or halted.is_set():
            return
        if any(o.startswith("error") for o in outs):
            self._hand_over(text, text, results, halted)
        else:
            self.brain.note(f"(handled locally, nothing to do) I said: {text}. Result: {'; '.join(outs)}")

    def _hand_over(self, said: str, typed: str | None, results: list[Future], halted: threading.Event) -> None:
        if halted.is_set():
            return
        if not self.brain or not self.brain.ready:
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
        self.view.state("working")
        if typed:
            self.brain.ask_text(typed, done, snap.text(said))
        else:
            self.brain.ask(done, snap.text(said))

    def say(self, text: str) -> None:
        self._remember(f"you said: {text}")
        self.view.popup(text)

    def model_call(self, tool: str, args: dict) -> Future:
        return self.pool.submit(self._act, tool, args, self.halted)

    def observe(self) -> tuple[str, str | None]:
        before = self.actions.seen
        snap = self.eyes.submit(screen.settled, before, self.halted).result()
        self.actions.seen = snap
        shot, image = self.actions.shot, None
        if shot and shot.data_url:
            image, shot.data_url = shot.data_url, ""        # sent once; its geometry stays for click_at
        return snap.text(before=before), image

    def brain_state(self, s: str) -> None:
        log.info("model: %s", s)
        if s.startswith("error"):
            self.view.popup(s.removeprefix("error: "))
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
