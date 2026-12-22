"""The bar. Never takes focus, so the app you are controlling keeps it."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from . import screen
from .ghost import Ghost

STYLE = """
* { font-family: 'Segoe UI Variable Text', 'Segoe UI'; color: #e4e4e7; }
#card { background: rgba(24, 30, 42, 242); border: 1px solid rgba(255, 255, 255, 28); border-radius: 14px; }
#name { font-size: 15px; font-weight: 600; }
#heard { font-size: 14px; }
#did { font-size: 12px; color: #86efac; }
#body { font-size: 14px; }
QPushButton { background: rgba(255, 255, 255, 20); border: none; border-radius: 8px; padding: 6px 14px;
              font-size: 13px; }
QPushButton:hover { background: rgba(255, 255, 255, 40); }
#yes { background: #2563eb; font-weight: 600; }
#yes:hover { background: #3b76f0; }
#toggle { background: #2563eb; font-weight: 600; padding: 6px 16px; }
#toggle:hover { background: #3b76f0; }
#toggle[live="true"] { background: #dc2626; }
#quit { background: transparent; color: #a1a1aa; padding: 5px 8px; }
#quit:hover { background: rgba(255, 255, 255, 40); }
"""
COLOR = {"off": "#71717a", "listening": "#34d399", "working": "#60a5fa", "connecting": "#fbbf24",
         "offline": "#f87171"}
HINT = {"off": "Click Talk to start", "listening": "Listening", "working": "Working",
        "connecting": "Connecting", "offline": "Model offline; simple commands still work"}
WIDTH, MARGIN = 560, 16


class Dot(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(22, 22)
        self.color, self.level = QColor(COLOR["off"]), 0.0

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        halo = QColor(self.color)
        halo.setAlpha(70)
        c = self.rect().center() + QPoint(1, 1)
        for color, r in ((halo, 4 + 7 * self.level), (self.color, 4)):
            p.setBrush(color)
            p.drawEllipse(c, round(r), round(r))


class Overlay(QWidget):
    # Session threads call the lowercase methods below; the signals carry them to the UI thread.
    s_state, s_heard, s_popup, s_ask = Signal(str), Signal(str), Signal(str), Signal(str)
    s_did, s_dismiss, s_level = Signal(str, object), Signal(), Signal(float)
    s_task, s_watch = Signal(str), Signal(bool)
    s_point = Signal(object, str)
    toggled, answered = Signal(), Signal(bool)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.setFixedWidth(WIDTH + 2 * MARGIN)
        self.mode, self.asking, self.mic, self.job, self.learning = "off", False, False, "", False

        self.dot = Dot()
        name = QLabel("aria", objectName="name")
        self.line = QLabel(HINT["off"], objectName="heard")
        self.done = QLabel("", objectName="did")
        self.button = QPushButton("Talk", objectName="toggle")
        self.button.clicked.connect(lambda: self.toggled.emit())
        self.quit = QPushButton("✕", objectName="quit")
        self.quit.setToolTip("Quit")
        self.quit.setAccessibleName("Quit")
        self.quit.clicked.connect(lambda: QApplication.quit())
        row = QHBoxLayout()
        row.setSpacing(10)
        for x, stretch in ((self.dot, 0), (name, 0), (self.line, 1), (self.done, 0), (self.button, 0),
                           (self.quit, 0)):
            row.addWidget(x, stretch)

        self.body = QLabel("", objectName="body", wordWrap=True)
        for label in (self.line, self.done, self.body):
            label.setTextFormat(Qt.PlainText)       # shows model and screen text, so never as markup
        self.yes = QPushButton("Yes", objectName="yes")
        self.yes.clicked.connect(lambda: self.answered.emit(True))
        self.no = QPushButton("No")
        self.no.clicked.connect(lambda: self.answered.emit(False))
        self.shut = QPushButton("Close")
        self.shut.clicked.connect(lambda: self._dismiss())
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        for b in (self.no, self.yes, self.shut):
            buttons.addWidget(b)
        self.pop = QFrame()
        inner = QVBoxLayout(self.pop)
        inner.setContentsMargins(4, 10, 4, 2)
        inner.setSpacing(10)
        inner.addWidget(self.body)
        inner.addLayout(buttons)

        card = QFrame(objectName="card")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 120))
        card.setGraphicsEffect(shadow)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 9, 10, 9)
        lay.setSpacing(0)
        lay.addLayout(row)
        lay.addWidget(self.pop)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(MARGIN, 10, MARGIN, 20)
        outer.setSizeConstraint(QVBoxLayout.SetMinimumSize)
        outer.addWidget(card)
        self.pop.hide()

        self.ghost = Ghost()
        self.quiet = QTimer(self)
        self.quiet.setSingleShot(True)
        self.quiet.setInterval(4000)
        self.quiet.timeout.connect(self._rest)
        self.fade = QTimer(self)
        self.fade.setSingleShot(True)
        self.fade.timeout.connect(self._dismiss)
        for sig, fn in ((self.s_state, self._state), (self.s_task, self._task), (self.s_watch, self._watching), (self.s_heard, self._heard), (self.s_did, self._did),
                        (self.s_popup, self._popup), (self.s_ask, self._ask), (self.s_dismiss, self._dismiss),
                        (self.s_level, self._level), (self.s_point, self.ghost.show)):
            sig.connect(fn)

    def showEvent(self, e):
        super().showEvent(e)
        area = QApplication.primaryScreen().availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top())
        # People can record and stream the bar; only our own captures leave it out (see screen.grab).
        screen.own_bars.add(int(self.winId()))

    # ---- called from any thread ----
    def state(self, name): self.s_state.emit(name)
    def heard(self, text): self.s_heard.emit(text)
    def did(self, text, ms): self.s_did.emit(text, ms)
    def popup(self, text): self.s_popup.emit(text)
    def ask(self, text): self.s_ask.emit(text)
    def dismiss(self): self.s_dismiss.emit()
    def level(self, value): self.s_level.emit(value)
    def point(self, rect, label): self.s_point.emit(rect, label)
    def task(self, text): self.s_task.emit(text)
    def watching(self, on): self.s_watch.emit(on)

    # ---- UI thread ----
    @staticmethod
    def _fit(label, text, width, mode=Qt.ElideRight):
        label.setText(QFontMetrics(label.font()).elidedText(" ".join(text.split()), mode, width))

    def _state(self, name):
        self.mode = name
        self._refresh()

    def _watching(self, on):
        self.learning = on
        self._refresh()

    def _task(self, text):
        self.job = text
        self._refresh()

    def set_mic(self, on):
        """The button and the dot always tell the truth about the microphone."""
        self.mic = on
        self.button.setText("Stop" if on else "Talk")
        self.button.setProperty("live", on)
        self.button.style().polish(self.button)
        self._refresh()

    def _shown(self):
        if self.job:
            return "working"
        return self.mode if self.mic or self.mode == "working" else "off"

    def _refresh(self):
        self.dot.color, self.dot.level = QColor(COLOR[self._shown()]), 0.0
        self.dot.update()
        if not self.quiet.isActive():
            self._rest()

    def _heard(self, text):
        if text:
            self.done.clear()
            self._fit(self.line, text, 330, Qt.ElideLeft)     # keep the newest words visible
            self.quiet.start()

    def _did(self, text, ms):
        self._fit(self.done, text + (f"  {ms:.0f} ms" if ms else ""), 180)
        self._fit(self.line, self.line.text(), 150, Qt.ElideLeft)
        self.quiet.start()

    def _rest(self):
        self.done.clear()
        if self.job:            # goal, step and cost, for as long as the task runs
            self._fit(self.line, self.job, 330)
        elif self.learning and self.mic:
            self.line.setText("Watching: show me how")
        else:
            self.line.setText(HINT[self._shown()])

    def _open(self, text, asking):
        self.asking = asking
        self.body.setText(text if len(text) <= 900 else text[:900] + "\n… (cut: too long to show; say no if unsure)")
        self.yes.setVisible(asking)
        self.no.setVisible(asking)
        self.shut.setVisible(not asking)
        self.pop.show()
        self._resize()

    def _popup(self, text):
        if not self.asking:         # never cover a pending confirmation
            self._open(text, False)
            self.fade.start(min(20000, 5000 + 60 * len(text)))

    def _ask(self, text):
        self.fade.stop()
        self._open(text, True)

    def _dismiss(self):
        self.asking = False
        self.fade.stop()
        self.pop.hide()
        self._resize()

    def _resize(self):
        self.layout().activate()
        h = self.layout().totalHeightForWidth(self.width())
        self.resize(self.width(), h if h > 0 else self.sizeHint().height())

    def _level(self, value):
        if self.mic:
            self.dot.level = max(min(1.0, value * 12), self.dot.level * 0.8)
            self.dot.update()
