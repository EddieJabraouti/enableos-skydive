"""The agent's own cursor. It only illustrates: the control was already pressed through Windows
automation, so this never delays the work and never touches the mouse you are holding.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

BLUE = QColor("#60a5fa")
_user32 = ctypes.WinDLL("user32")
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
TICK, TRAVEL, LINGER = 12, 160, 2200     # ms


class _Layer(QWidget):
    """A click-through window placed in physical pixels, the units Windows automation reports."""

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

    def place(self, x: int, y: int, w: int = 0, h: int = 0) -> None:
        # topmost, no activate, and no resize when no size is given
        _user32.SetWindowPos(int(self.winId()), -1, x, y, w, h, 0x0010 | (0 if w else 0x0001))

    def showEvent(self, e):
        super().showEvent(e)
        _user32.SetWindowDisplayAffinity(wintypes.HWND(int(self.winId())), 0x11)    # not in the model's screenshots


class _Outline(_Layer):
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fill = QColor(BLUE)
        fill.setAlpha(28)
        p.setBrush(fill)
        p.setPen(QPen(BLUE, 2))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 6, 6)


class _Pointer(_Layer):
    ripple = 0.0
    label = ""

    def __init__(self):
        super().__init__()
        self.setFixedSize(230, 64)      # the tip sits at (20, 20)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tip = QPointF(20, 20)
        if 0 < self.ripple < 1:
            ring = QColor(BLUE)
            ring.setAlphaF(1 - self.ripple)
            p.setPen(QPen(ring, 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(tip, 18 * self.ripple, 18 * self.ripple)
        arrow = QPolygonF([tip + QPointF(*d) for d in ((0, 0), (0, 19), (5, 14.5), (13, 14))])
        p.setPen(QPen(QColor("white"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor("#2563eb"))
        p.drawPolygon(arrow)
        if self.label:
            p.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
            text = p.fontMetrics().elidedText(self.label, Qt.ElideRight, 165)
            box = QRectF(34, 36, p.fontMetrics().horizontalAdvance(text) + 16, 22)
            path = QPainterPath()
            path.addRoundedRect(box, 8, 8)
            p.fillPath(path, QColor("#2563eb"))
            p.setPen(QColor("white"))
            p.drawText(box, Qt.AlignCenter, text)


class Ghost:
    def __init__(self):
        self.pointer, self.outline = _Pointer(), _Outline()
        self.at: tuple[float, float] | None = None
        self.path = ((0.0, 0.0), (0.0, 0.0))
        self.t = 0
        self.tick = QTimer(self.pointer)
        self.tick.setInterval(TICK)
        self.tick.timeout.connect(self._step)
        self.rest = QTimer(self.pointer)
        self.rest.setSingleShot(True)
        self.rest.timeout.connect(self.hide)

    def show(self, rect: tuple[int, int, int, int], label: str) -> None:
        l, t, r, b = rect
        goal = ((l + r) / 2, (t + b) / 2)
        start = self.at or (goal[0] - 120, goal[1] + 90)
        self.path, self.t = (start, goal), 0
        self.pointer.label, self.pointer.ripple = label, 0.0
        if r - l > 6 and b - t > 6:
            self.outline.show()
            self.outline.place(l - 4, t - 4, r - l + 8, b - t + 8)
        else:
            self.outline.hide()
        self._move(*start)
        self.pointer.show()
        self._move(*start)
        self.pointer.update()
        self.tick.start()
        self.rest.start(LINGER)

    def hide(self) -> None:
        self.tick.stop()
        self.pointer.hide()
        self.outline.hide()

    def _step(self) -> None:
        self.t += TICK
        (x0, y0), (x1, y1) = self.path
        k = 1 - (1 - min(1.0, self.t / TRAVEL)) ** 3
        self._move(x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
        if self.t > TRAVEL:
            self.pointer.ripple = min(1.0, (self.t - TRAVEL) / 300)
            self.pointer.update()
            if self.pointer.ripple >= 1:
                self.tick.stop()

    def _move(self, x: float, y: float) -> None:
        self.at = (x, y)
        tip = 20 * self.pointer.devicePixelRatioF()
        self.pointer.place(round(x - tip), round(y - tip))
