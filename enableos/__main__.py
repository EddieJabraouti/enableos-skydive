from __future__ import annotations

import argparse
import logging
import os
import sys

DEFAULT_MODEL = "gpt-realtime-2.1-mini"


PATIENCE = 8000     # ms to wait for the first word after a click


class Mic:
    """Talk takes one request and closes the microphone. The hotkey keeps it open until pressed again."""

    def __init__(self, bar, session, ears):
        from PySide6.QtCore import QTimer
        self.bar, self.session, self.ears, self.once = bar, session, ears, True
        self.idle = QTimer(bar)
        self.idle.setSingleShot(True)
        self.idle.timeout.connect(self._idle)
        bar.toggled.connect(lambda: self.press(once=True))
        bar.hotkey.connect(lambda: self.press(once=False))
        bar.answered.connect(session.reply)
        bar.heard_request.connect(self._heard)      # crosses from the ears thread to this one
        session.on_request = bar.heard_request.emit

    def press(self, once: bool) -> None:
        if self.ears.mic:
            self._close()
            self.session.stop()
            return
        self.once = once
        self.session.start()
        try:
            self.ears.start()
        except Exception as e:
            self.session.stop()
            self.bar.popup(f"Could not open the microphone: {e}")
            return
        self.bar.set_mic(True)
        if once:
            self.idle.start(PATIENCE)

    def _heard(self) -> None:
        if self.once and self.ears.mic:
            self._close()       # the request itself keeps running

    def _idle(self) -> None:
        if self.ears.mic and self.ears.stream is not None:
            self.idle.start(1000)       # mid-sentence
        elif self.ears.mic:
            self._close()

    def _close(self) -> None:
        self.idle.stop()
        self.ears.stop()
        self.bar.set_mic(False)


def first_instance() -> bool:
    """Two bars would both act on every command."""
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    first_instance.handle = k.CreateMutexW(None, False, "EnableOS-Skydive")     # held until exit
    return ctypes.get_last_error() != 183


def main() -> int:
    ap = argparse.ArgumentParser(prog="enableos", description="Voice control overlay for Windows")
    ap.add_argument("--plan", metavar="TEXT", help="show what the local lane would do with TEXT, without doing it")
    ap.add_argument("--start", action="store_true", help="start listening immediately, and keep listening")
    ap.add_argument("-v", "--verbose", action="store_true", help="log actions and timings to this terminal")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    if args.verbose:
        logging.getLogger("enableos").setLevel(logging.INFO)
    from .catalog import Catalog
    if args.plan:
        from .reflex import Reflex
        plan = Reflex(Catalog.load()).parse(args.plan)
        for c in plan.calls:
            print("local:", c.tool, c.kwargs)
        if not plan.complete:
            print("model:", plan.rest or args.plan)
        return 0

    from PySide6.QtWidgets import QApplication
    if not first_instance():
        print("EnableOS is already running.")
        return 1
    app = QApplication(sys.argv[:1])
    from . import models
    from .ears import Ears
    from .overlay import Overlay
    from .session import Keys, Session
    home = models.ensure()
    bar = Overlay()
    session = Session(Catalog.load(), bar, os.environ.get("OPENAI_API_KEY"),
                      os.environ.get("ENABLEOS_MODEL", DEFAULT_MODEL))
    ears = Ears(home, session)

    mic = Mic(bar, session, ears)
    # The key thread only emits a signal, so the microphone is always handled on the UI thread.
    Keys(bar.hotkey.emit, session.halt).start()
    bar.show()
    if args.start:
        mic.press(once=False)
    code = app.exec()
    ears.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
