"""The dot: click it to talk, drag it anywhere. Mute and learning sit beside it. Never takes focus, so the app you are controlling keeps it.

It shows no transcript: its colour and movement say what is going on, and text appears only for something the user must know.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from . import screen
from .ghost import Ghost

STYLE = """
* { font-family: 'Segoe UI Variable Text', 'Segoe UI'; color: #ededf0; }
#card { background: rgba(17, 18, 22, 248); border: 1px solid rgba(255, 255, 255, 24); border-radius: 16px; }
#caption { background: rgba(17, 18, 22, 240); border: 1px solid rgba(255, 255, 255, 20); border-radius: 12px; padding: 4px 11px;
           font-size: 12px; color: #c9cad2; }
#body { font-size: 13px; }
QPushButton { background: rgba(255, 255, 255, 18); border: none; border-radius: 14px; min-height: 28px; padding: 0 14px;
              font-size: 12px; font-weight: 600; }
QPushButton:hover { background: rgba(255, 255, 255, 34); }
#dot { min-width: 44px; max-width: 44px; min-height: 44px; max-height: 44px; padding: 0; }
#mute, #learn, #quit { min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; padding: 0; }
#yes { background: #ededf0; color: #111216; }
#yes:hover { background: #ffffff; }
"""
COLOR = {"off": "#8b8c96", "muted": "#f0716b", "listening": "#4ade95", "working": "#6ea8fe", "connecting": "#f5c451",
         "offline": "#f0716b", "learning": "#a78bfa"}
HINT = {"off": "Click to talk", "muted": "Muted", "listening": "Listening", "working": "Working",
        "connecting": "Connecting", "offline": "Offline, simple commands still work"}
DOT, CARD, TEXT = 44, 320, 280      # the dot, an answer or question, and the longest caption
SPOT = (0.5, 0.0)                   # where on the screen it starts: top centre


class Dot(QPushButton):
    """The whole interface. The core follows the voice; an arc turns while something is going on."""
    dragged, dropped = Signal(QPoint), Signal()

    def __init__(self):
        super().__init__(objectName="dot")
        self.setFixedSize(DOT, DOT)
        self.setCursor(Qt.PointingHandCursor)
        self.state, self.level, self.phase, self.tick = "off", 0.0, 0.0, False
        self.grip: QPoint | None = None
        self.moved = False
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._turn)
        self.ok = QTimer(self)
        self.ok.setSingleShot(True)
        self.ok.timeout.connect(self._ticked)

    def show_state(self, state: str) -> None:
        self.state, self.level = state, 0.0
        self.timer.start() if state in ("working", "connecting") else self.timer.stop()
        self.update()

    def done(self) -> None:
        self.tick = True
        self.ok.start(800)
        self.update()

    def _ticked(self) -> None:
        self.tick = False
        self.update()

    def _turn(self) -> None:
        self.phase = (self.phase + 9) % 360
        self.update()

    # A click talks; a drag moves it.
    def mousePressEvent(self, e):
        self.grip, self.moved = e.globalPosition().toPoint(), False
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        at = e.globalPosition().toPoint()
        if self.grip and (self.moved or (at - self.grip).manhattanLength() > 6):
            self.moved = True
            self.setDown(False)
            self.dragged.emit(at - self.grip)
            self.grip = at

    def mouseReleaseEvent(self, e):
        self.grip = None
        if self.moved:
            self.setDown(False)
            self.dropped.emit()
        else:
            super().mouseReleaseEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, color = QPointF(self.width() / 2, self.height() / 2), QColor(COLOR[self.state])
        p.setPen(QPen(QColor(255, 255, 255, 60 if self.underMouse() else 28), 1))
        p.setBrush(QColor(17, 18, 22, 248))
        r = DOT / 2 - 3
        p.drawEllipse(c, r, r)
        if self.timer.isActive():
            p.setPen(QPen(color, 2.4, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(c.x() - r + 3, c.y() - r + 3, 2 * r - 6, 2 * r - 6), int(-self.phase * 16), 100 * 16)
        p.translate(c)
        if self.tick:
            p.setPen(QPen(QColor("#ededf0"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(-5.5, 0.5), QPointF(-1.5, 4.5), QPointF(6, -4)])
        elif self.state in ("off", "muted"):
            p.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap))       # a voice, flat while muted
            for i, tall in enumerate((2, 5, 7.5, 5, 2)):
                h = 0.1 if self.state == "muted" else tall
                p.drawLine(QPointF((i - 2) * 4.4, -h), QPointF((i - 2) * 4.4, h))
        else:
            size = 5 + 7.5 * self.level
            halo = QColor(color)
            halo.setAlpha(50)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(0, 0), size + 2.5, size + 2.5)
            p.setBrush(color)
            p.drawEllipse(QPointF(0, 0), size, size)


def microphone(p: QPainter, ink: QColor, crossed: bool) -> None:
    p.setPen(QPen(ink, 1.5, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(-2.4, -7, 4.8, 8.6), 2.4, 2.4)
    p.drawArc(QRectF(-4.9, -5.6, 9.8, 9.8), 180 * 16, 180 * 16)
    p.drawLine(QPointF(0, 4.3), QPointF(0, 6.8))
    if crossed:
        p.drawLine(QPointF(-6, -6.5), QPointF(6, 6.5))


class Icon(QPushButton):
    """A round button with a drawn icon, so it stays sharp at every display scale."""

    def __init__(self, kind: str, name: str, size: int = 28):
        super().__init__(objectName=kind)
        self.kind, self.on = kind, False
        self.setFixedSize(size, size)
        self.label(name)

    def label(self, name: str) -> None:
        self.setToolTip(name)
        self.setAccessibleName(name)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hover, c = self.underMouse(), QPointF(self.width() / 2, self.height() / 2)
        back = QColor(52, 53, 60, 250) if hover else QColor(17, 18, 22, 248)
        p.setPen(Qt.NoPen)
        p.setBrush(back)
        p.drawEllipse(self.rect())
        lit = COLOR["learning" if self.kind == "learn" else "muted"]
        ink = QColor(lit if self.on else "#4d4e57" if not self.isEnabled() else "#ededf0" if hover else "#8b8c96")
        p.setPen(QPen(ink, 1.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.translate(c)
        if self.kind == "quit":
            p.drawLine(QPointF(-3.5, -3.5), QPointF(3.5, 3.5))
            p.drawLine(QPointF(3.5, -3.5), QPointF(-3.5, 3.5))
            return
        if self.kind == "learn":        # three linked dots: the graph it builds
            a, b, c = QPointF(-4.6, 3.2), QPointF(0, -4.6), QPointF(4.8, 2.4)
            p.drawPolyline([a, b, c])
            p.setPen(Qt.NoPen)
            p.setBrush(ink)
            for at in (a, b, c):
                p.drawEllipse(at, 2.3, 2.3)
            return
        microphone(p, ink, self.on)


class Overlay(QWidget):
    # Session threads call the lowercase methods below; the signals carry them to the UI thread.
    s_state, s_popup, s_ask = Signal(str), Signal(str), Signal(str)
    s_did, s_dismiss, s_level = Signal(str, object), Signal(), Signal(float)
    s_task, s_watch, s_passive = Signal(str), Signal(bool), Signal(bool)
    s_point = Signal(object, str)
    toggled, muting, teaching, answered = Signal(), Signal(), Signal(), Signal(bool)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.mode, self.asking, self.mic, self.job, self.learning = "off", False, False, "", False
        self.muted = self.near = False
        self.note = ""              # a passing message; hovering shows the state instead
        self.spot: QPoint | None = None     # the middle of the dot's top edge, on the desktop

        self.button = Dot()
        self.button.clicked.connect(lambda: self.toggled.emit())
        self.button.dragged.connect(self._drag)
        self.button.dropped.connect(self._drop)
        self.mute = Icon("mute", "Mute microphone")
        self.mute.clicked.connect(lambda: self.muting.emit())
        self.learn = Icon("learn", "Learning from how you work is off")
        self.learn.clicked.connect(lambda: self.teaching.emit())
        self.quit = Icon("quit", "Quit")
        self.quit.clicked.connect(lambda: QApplication.quit())
        self.other = QWidget()      # as wide as quit, so the dot stays put when quit appears
        self.other.setFixedSize(self.quit.size())
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addStretch(1)
        for x in (self.other, self.mute, self.button, self.learn, self.quit):
            row.addWidget(x)
        row.addStretch(1)

        self.caption = QLabel("", objectName="caption")
        self.caption.setTextFormat(Qt.PlainText)
        self.body = QLabel("", objectName="body", wordWrap=True)
        self.body.setTextFormat(Qt.PlainText)       # shows model and screen text, so never as markup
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
        self.pop = QFrame(objectName="card")
        self.pop.setFixedWidth(CARD)
        inner = QVBoxLayout(self.pop)
        inner.setContentsMargins(15, 13, 11, 11)
        inner.setSpacing(12)
        inner.addWidget(self.body)
        inner.addLayout(buttons)
        shadow = QGraphicsDropShadowEffect(self.pop)
        shadow.setBlurRadius(20)
        shadow.setOffset(0, 3)
        shadow.setColor(QColor(0, 0, 0, 110))
        self.pop.setGraphicsEffect(shadow)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(6)
        outer.addLayout(row)
        outer.addWidget(self.caption, 0, Qt.AlignHCenter)
        outer.addWidget(self.pop, 0, Qt.AlignHCenter)
        for x in (self.other, self.quit, self.caption, self.pop):
            x.hide()

        self.ghost = Ghost()
        self.quiet = QTimer(self)
        self.quiet.setSingleShot(True)
        self.quiet.setInterval(3500)
        self.quiet.timeout.connect(self._hush)
        self.fade = QTimer(self)
        self.fade.setSingleShot(True)
        self.fade.timeout.connect(self._dismiss)
        self.away = QTimer(self)        # leaving is checked, not reported: Windows skips it when the window changes shape
        self.away.setInterval(250)
        self.away.timeout.connect(self._left)
        for sig, fn in ((self.s_state, self._state), (self.s_task, self._task), (self.s_watch, self._watching),
                        (self.s_passive, self._passive), (self.s_did, self._did), (self.s_popup, self._popup), (self.s_ask, self._ask),
                        (self.s_dismiss, self._dismiss), (self.s_level, self._level), (self.s_point, self.ghost.show)):
            sig.connect(fn)

    def showEvent(self, e):
        super().showEvent(e)
        if self.spot is None:
            self.spot = self._saved()
        self._fit()
        # People can record and stream the dot; only our own captures leave it out (see screen.grab).
        screen.own_bars.add(int(self.winId()))

    # ---- where it is ----
    def _saved(self) -> QPoint:
        area = QApplication.primaryScreen().availableGeometry()
        at = QSettings("EnableOS", "EnableOS").value("spot")
        if isinstance(at, QPoint) and QApplication.screenAt(at + QPoint(0, DOT // 2)):     # that monitor may be gone
            return at
        return QPoint(area.left() + int(area.width() * SPOT[0]), area.top() + int(area.height() * SPOT[1]) + 4)

    def _drag(self, by: QPoint) -> None:
        if self.spot is not None:
            self.spot += by
            self._fit()

    def _drop(self) -> None:
        QSettings("EnableOS", "EnableOS").setValue("spot", self.spot)

    def _fit(self) -> None:
        """As small as what it shows, around the dot, and never off the screen."""
        self.layout().activate()
        self.resize(self.layout().totalSizeHint() if self.pop.isHidden() else
                    self.layout().totalSizeHint().expandedTo(self.layout().totalMinimumSize()))
        if self.spot is None:
            return
        area = (QApplication.screenAt(self.spot + QPoint(0, DOT // 2)) or QApplication.primaryScreen()).availableGeometry()
        x = max(area.left(), min(area.right() - self.width() + 1, self.spot.x() - self.width() // 2))
        y = max(area.top(), min(area.bottom() - self.height() + 1, self.spot.y()))
        self.move(x, y)

    def enterEvent(self, e):
        self.near = True
        self.away.start()
        self._refresh()

    def _left(self) -> None:
        if not self.frameGeometry().adjusted(-6, -6, 6, 6).contains(QCursor.pos()):
            self.near = False
            self.away.stop()
            self._refresh()

    # ---- called from any thread ----
    def state(self, name): self.s_state.emit(name)
    def heard(self, text): pass         # never shown: the local transcript is rough, and seeing it is a distraction
    def did(self, text, ms): self.s_did.emit(text, ms)
    def popup(self, text): self.s_popup.emit(text)
    def ask(self, text): self.s_ask.emit(text)
    def dismiss(self): self.s_dismiss.emit()
    def level(self, value): self.s_level.emit(value)
    def point(self, rect, label): self.s_point.emit(rect, label)
    def task(self, text): self.s_task.emit(text)
    def watching(self, on): self.s_watch.emit(on)
    def passive(self, on): self.s_passive.emit(on)

    # ---- UI thread ----
    def _say(self, text):
        """Stays until replaced."""
        self.quiet.stop()
        self.note = text
        self._refresh()

    def _state(self, name):
        self.mode = name
        self._refresh()

    def _watching(self, on):
        self.learning = on
        self._refresh()

    def _passive(self, on):
        """Always shown, because it runs while the microphone is off."""
        self.learn.on = on
        self.learn.label("Learning from how you work: click to pause" if on else "Not learning: click to start")
        self._refresh()

    def _task(self, text):
        self.job = text
        self._refresh()

    def set_mic(self, on):
        """The dot always tells the truth about the microphone."""
        self.mic = on
        self.set_muted(False)

    def set_muted(self, on):
        self.muted = self.mute.on = on
        self.mute.label("Unmute microphone" if on else "Mute microphone")
        self._refresh()

    def _shown(self):
        if self.muted:              # said before anything else: a job may be running, but nobody is listening
            return "muted"
        if self.job:
            return "working"
        return self.mode if self.mic or self.mode == "working" else "off"

    def status(self) -> str:
        """What hovering says."""
        if self.job:
            return self.job + ("  ·  muted" if self.muted else "")
        if self.learning and self.mic:
            return "Watching: show me how"
        return HINT[self._shown()] + ("  ·  learning" if self.learn.on and self._shown() == "off" else "")

    def _refresh(self):
        self.button.setAccessibleName("Stop" if self.mic else "Talk")
        if self.button.state != self._shown():
            self.button.show_state(self._shown())
        self.button.update()
        self.quit.setVisible(self.near)
        self.other.setVisible(self.near)
        self.learn.update()
        self.mute.setEnabled(self.mic)
        text = self.note or (self.status() if self.near else "Watching: show me how" if self.learning and self.mic else "")
        self.caption.setText(self.caption.fontMetrics().elidedText(" ".join(text.split()), Qt.ElideRight, TEXT))
        self.caption.setVisible(bool(text) and self.pop.isHidden())
        self._fit()

    def _did(self, text, ms):
        """Success is a tick. Words are for what cannot be seen on the screen: a failure, or something learned."""
        if ms is not None or text == "finished":
            self.button.done()
            return
        self.note = text
        self.quiet.start()
        self._refresh()

    def _hush(self):
        self.note = ""
        self._refresh()

    def _open(self, text, asking):
        self.asking = asking
        self.body.setText(text if len(text) <= 900 else text[:900] + "\n… (cut: too long to show; say no if unsure)")
        self.yes.setVisible(asking)
        self.no.setVisible(asking)
        self.shut.setVisible(not asking)
        self.body.setFixedHeight(self.body.heightForWidth(CARD - 26))
        self.pop.show()
        self._refresh()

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
        self._refresh()

    def _level(self, value):
        if self.mic and not self.muted:
            self.button.level = max(min(1.0, value * 12), self.button.level * 0.8)
            self.button.update()
