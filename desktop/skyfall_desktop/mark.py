"""Skyfall's mark: squares inside squares, each turned by the same angle and just touching the one around it.

Everything about it follows from that one angle, the twist. At 20 degrees it is the logo. Moving the
twist winds the squares in and out, and it stays the logo all the way, so the mark itself can show
what Skyfall is doing: it follows the user's voice, winds while the model is thinking, makes a
quarter turn for each action, and comes to rest when there is nothing to do.

`host/Sources/Skyfall/Mark.swift` is the same for the Mac: change both together.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from skyfall_desktop.style import look

RESTING_TWIST = 20.0
SQUARES = 5


def draw_mark(p: QPainter, box: QRectF, twist: float, turn: float, scale: float, colour: QColor) -> None:
    side = min(box.width(), box.height())
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(box.center())
    p.rotate(turn)
    angle = math.radians(twist)
    shrink = 1 / (math.cos(angle) + math.sin(angle))  # the next square's corners rest on this one's sides
    edge = side * 0.8 * scale
    p.setPen(QPen(colour, side * 0.0417, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin))
    for n in range(SQUARES):
        p.setBrush(colour if n == SQUARES - 1 else Qt.BrushStyle.NoBrush)
        half, cos, sin = edge / 2, math.cos(angle * n), math.sin(angle * n)
        p.drawPolygon(QPolygonF([QPointF(x * cos - y * sin, x * sin + y * cos) for x, y in ((-half, -half), (half, -half), (half, half), (-half, half))]))
        edge *= shrink
    p.restore()


class MarkMotion:
    """How the mark is moving. Each frame eases towards where it should be, so states blend into one another."""

    def __init__(self):
        self.twist, self.turn, self.scale = RESTING_TWIST, 0.0, 1.0
        self.activity = "still"  # still | starting | listening | thinking | acting | waiting
        self.resting = True  # nothing is moving, so nothing needs to be drawn
        self._since, self._turn_goal = 0.0, 0.0

    def set(self, activity: str) -> None:
        if activity == self.activity:
            return
        if activity == "acting":
            self._turn_goal += 90
        self.activity, self._since, self.resting = activity, 0.0, False

    def nudge(self) -> None:
        """One more action of the same kind: turn again."""
        if self.activity == "acting":
            self._turn_goal += 90

    def flourish(self) -> None:
        """Finished: the squares wind up tight, then settle into the logo."""
        self.twist, self.resting = 58.0, False

    def advance(self, dt: float, level: float) -> None:
        dt = min(max(dt, 0), 0.1)
        self._since += dt
        t = self._since
        goal, size, speed = {
            "still": (RESTING_TWIST, 1, 6),
            "starting": (29 + 23 * math.sin(t * 1.5 - math.pi / 2), 1, 9),
            "thinking": (27 + 17 * math.sin(t * 2.4 - 0.4), 1, 9),
            "listening": (14 + 40 * level, 0.94 + 0.14 * level, 18),
            "acting": (24, 1, 9),
            "waiting": (RESTING_TWIST, 1 + 0.06 * math.sin(t * 3), 9),
        }[self.activity]

        def ease(value: float, target: float, k: float) -> float:
            return value + (target - value) * (1 - math.exp(-dt * k))

        self.twist, self.scale, self.turn = ease(self.twist, goal, speed), ease(self.scale, size, 12), ease(self.turn, self._turn_goal, 11)
        if self.activity == "still" and abs(self.twist - goal) < 0.05 and abs(self.turn - self._turn_goal) < 0.1 and abs(self.scale - 1) < 0.002:
            self.stop()

    def stop(self) -> None:
        """Straight to the logo."""
        self.twist, self.scale, self.turn, self._turn_goal = RESTING_TWIST, 1.0, 0.0, 0.0  # a quarter turn looks the same as none
        self.resting = True


class VoiceMeter:
    """How loud the microphone is, for the mark and the waveform. Used only for drawing; no sound is kept."""

    BARS = 46

    def __init__(self):
        self.clear()

    def clear(self) -> None:
        self.history, self.smooth, self._peak, self._time = [0.0] * self.BARS, 0.0, 0.0, 0.0

    def hear(self, rms: float, seconds: float) -> None:
        """`rms`: the loudness of one stretch of sound, 0 to 1."""
        # Speech sits around 0.01 to 0.2, and loudness is heard in ratios, so use decibels.
        level = min(max((20 * math.log10(max(rms, 0.00001)) + 50) / 38, 0), 1)
        self.smooth += (level - self.smooth) * (0.5 if level > self.smooth else 0.2)
        self._peak = max(self._peak, level)
        self._time += seconds
        if self._time >= 0.05:  # one bar for each twentieth of a second
            self.history = [*self.history[1:], self._peak]
            self._peak = self._time = 0.0


class MarkView(QWidget):
    def __init__(self, parent: QWidget, motion: MarkMotion):
        super().__init__(parent)
        self.motion, self.tone = motion, "ink"
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event) -> None:
        draw_mark(QPainter(self), QRectF(self.rect()), self.motion.twist, self.motion.turn, self.motion.scale, look()[self.tone])


class Waveform(QWidget):
    """The last few seconds of sound, newest on the right."""

    def __init__(self, meter: VoiceMeter):
        super().__init__()
        self.meter, self.faint = meter, False
        self.setFixedHeight(28)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(look()["listening"])
        step = self.width() / self.meter.BARS
        for n, level in enumerate(self.meter.history):
            height = max(3, level * self.height())
            # Older sound fades towards the left edge.
            p.setOpacity((0.35 + 0.65 * n / self.meter.BARS if level > 0.02 else 0.28) * (0.35 if self.faint else 1))
            p.drawRoundedRect(QRectF(n * step, (self.height() - height) / 2, 3, height), 1.5, 1.5)
