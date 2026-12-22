from __future__ import annotations

import argparse
import logging
import os
import sys

DEFAULT_MODEL = "gpt-realtime-2.1-mini"


class Mic:
    """Talk stays on until Stop. The button and the hotkey do the same thing."""

    def __init__(self, bar, session, ears):
        self.bar, self.session, self.ears = bar, session, ears
        bar.toggled.connect(self.press)
        bar.answered.connect(session.reply)

    def press(self) -> None:
        if self.ears.mic:
            self.ears.stop()
            self.bar.set_mic(False)
            self.session.stop()
            return
        self.session.start()
        try:
            self.ears.start()
        except Exception as e:
            self.session.stop()
            self.bar.popup(f"Could not open the microphone: {e}")
            return
        self.bar.set_mic(True)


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
    ap.add_argument("--start", action="store_true", help="start listening immediately")
    ap.add_argument("-v", "--verbose", action="store_true", help="log actions and timings to this terminal")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    if args.verbose:
        logging.getLogger("enableos").setLevel(logging.INFO)
    from .catalog import Catalog
    if args.plan:
        from .reflex import Reflex
        from . import models, win32
        from .semantic import Semantic
        plan = Reflex(Catalog.load(), is_open=lambda n: bool(win32.find_window(n)),
                      semantic=Semantic(models.ensure() / models.MEANING)).understand(args.plan)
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
    from .semantic import Semantic
    from .session import Keys, Session
    home = models.ensure()
    bar = Overlay()
    session = Session(Catalog.load(), bar, os.environ.get("OPENAI_API_KEY"),
                      os.environ.get("ENABLEOS_MODEL", DEFAULT_MODEL),
                      semantic=Semantic(home / models.MEANING))
    ears = Ears(home, session)

    mic = Mic(bar, session, ears)
    # The key thread only emits a signal, so the microphone is always handled on the UI thread.
    Keys(bar.toggled.emit, session.halt).start()
    bar.show()
    if args.start:
        mic.press()
    code = app.exec()
    ears.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
