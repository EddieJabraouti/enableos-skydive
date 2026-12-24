from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from . import env

DEFAULT_MODEL = "gpt-realtime-2.1-mini"
TASK_MODEL = "gpt-6-luna"               # for long jobs and games, done by sight


class Mic:
    """Talk stays on until Stop. Mute lets go of the microphone and nothing else: a running job carries on."""

    def __init__(self, bar, session, ears):
        self.bar, self.session, self.ears, self.on = bar, session, ears, False
        bar.muting.connect(self.mute)
        bar.teaching.connect(lambda: session.set_learning())
        bar.toggled.connect(self.press)
        bar.answered.connect(session.reply)

    def press(self) -> None:
        if self.on:
            self.on = False
            self.ears.stop()
            self.bar.set_mic(False)
            self.session.stop()
            return
        self.session.start()
        if self._listen():
            self.on = True
            self.bar.set_mic(True)
        else:
            self.session.stop()

    def mute(self) -> None:
        if not self.on:
            return
        if self.ears.mic:
            self.ears.stop()
            self.session.cut_off()
            self.bar.set_muted(True)
        elif self._listen():
            self.bar.set_muted(False)

    def _listen(self) -> bool:
        try:
            self.ears.start()
            return True
        except Exception as e:
            self.bar.popup(f"Could not open the microphone: {e}")
            return False


def say(text: str, icon: int) -> None:
    """To the terminal if there is one, otherwise in a message box."""
    if sys.stdout is not None:
        print(text)
        return
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "EnableOS", icon | 0x10000)     # in front


def first_instance() -> bool:
    """Two bars would both act on every command."""
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    first_instance.handle = k.CreateMutexW(     # held until exit
        None, False, os.environ.get("ENABLEOS_INSTANCE", "EnableOS-Skydive"))       # a build can be tried beside a live copy
    return ctypes.get_last_error() != 183


def check(path: str) -> int:
    """Exercises every native piece once and writes what happened, to prove a build is complete."""


    def settings():
        file = env.load()
        return f"{file or 'no .env file'}, key {'set' if os.environ.get('OPENAI_API_KEY') else 'not set'}"

    def catalog():
        from .catalog import Catalog
        return f"{len(Catalog.load().entries)} apps"

    def ears():
        from . import models
        from .ears import Ears
        Ears(models.ensure(), None)
        return "loaded"

    def meaning():
        from . import models
        from .semantic import Semantic
        return str(Semantic(models.ensure() / models.MEANING).classify("it's way too loud"))

    def controls():
        from . import screen
        return f"{len(screen.snapshot().elements)} controls"

    def reading():
        from PIL import Image, ImageDraw, ImageFont

        from . import ocr
        img = Image.new("RGBA", (400, 80), "white")
        ImageDraw.Draw(img).text((20, 15), "LIBRARY", "black", ImageFont.truetype("arial.ttf", 36))
        return str([t for t, _ in ocr.read(img.tobytes(), 400, 80, 0, 0)])

    def shot():
        from . import screen
        return f"{len(screen.look().data_url)} bytes"

    def sound():
        import sounddevice as sd

        from . import win32
        from pycaw.pycaw import AudioUtilities
        AudioUtilities.GetSpeakers().EndpointVolume.GetMute()
        return f"{len(sd.query_devices())} devices, window {win32.foreground() != 0}"

    lines, bad = [], 0
    for part in (settings, catalog, ears, meaning, controls, reading, shot, sound):
        try:
            lines.append(f"ok   {part.__name__}: {part()}")
        except Exception as e:
            bad += 1
            lines.append(f"FAIL {part.__name__}: {type(e).__name__}: {e}")
    Path(path).write_text("\n".join(lines), "utf-8")
    return bad


def diary(path: Path) -> None:
    """What was asked and what was done about it, on this PC only, so a wrong move can be traced. Half a megabyte at most."""
    from logging.handlers import RotatingFileHandler

    class Diary(RotatingFileHandler):
        def erase(self) -> None:
            """Part of "forget everything"."""
            with self.lock:
                self.close()
                self.stream = None
                for f in (path, Path(f"{path}.1")):
                    f.unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = Diary(path, maxBytes=250_000, backupCount=1, encoding="utf-8", delay=True)
    out.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
    log = logging.getLogger("enableos")
    log.setLevel(logging.INFO)
    log.addHandler(out)


def main() -> int:
    ap = argparse.ArgumentParser(prog="enableos", description="Voice control overlay for Windows")
    ap.add_argument("--plan", metavar="TEXT", help="show what the local lane would do with TEXT, without doing it")
    ap.add_argument("--start", action="store_true", help="start listening immediately")
    ap.add_argument("-v", "--verbose", action="store_true", help="log actions and timings to this terminal")
    ap.add_argument("--check", metavar="FILE", help="test every component and write the result to FILE")
    args = ap.parse_args()
    if args.check:
        return check(args.check)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    if args.verbose:
        logging.getLogger("enableos").setLevel(logging.INFO)
    env.load()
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
        say("EnableOS is already running. Look for the bar at the top of your screen.", 0x40)
        return 1
    app = QApplication(sys.argv[:1])
    from . import models
    from .ears import Ears
    from .memory import Memory
    from .overlay import Overlay
    from .semantic import Semantic
    from .session import Keys, Session
    bar = Overlay()
    if models.missing():
        bar._say("First run: downloading speech models (81 MB)")
        bar.button.setEnabled(False)
        bar.show()
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(models.ensure)
            while not job.done():
                app.processEvents()
                time.sleep(0.02)
            job.result()
        bar.button.setEnabled(True)
        bar._say("Starting")
        app.processEvents()
    home = models.HOME
    diary(home.parent / "log.txt")
    session = Session(Catalog.load(), bar, os.environ.get("OPENAI_API_KEY"),
                      os.environ.get("ENABLEOS_MODEL", DEFAULT_MODEL),
                      semantic=Semantic(home / models.MEANING), screenshots=env.screenshots(),
                      memory=Memory(home.parent / "memory.db") if env.learning() else None,
                      budget=env.budget(), task_model=os.environ.get("ENABLEOS_TASK_MODEL", TASK_MODEL))
    ears = Ears(home, session)

    mic = Mic(bar, session, ears)
    # The key thread only emits a signal, so the microphone is always handled on the UI thread.
    Keys(bar.toggled.emit, session.halt).start()
    bar.show()
    bar._refresh()
    session.watch_habits()
    if args.start:
        mic.press()
    code = app.exec()
    ears.stop()
    return code


def run() -> int:
    """The windowed exe has no console, so a crash has to say something itself."""
    try:
        return main()
    except Exception as e:
        logging.exception("EnableOS stopped")
        if sys.stderr is None:
            say(f"EnableOS stopped. {type(e).__name__}: {e}", 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(run())
