"""A click-through layer that shows where Skyfall is acting: a ring or an outline, an arrow, and a label."""

from __future__ import annotations

import math
import sys
from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPainterPathStroker, QPen, QRegion
from PySide6.QtWidgets import QWidget

RADIUS, LINE = 20, 3
ACCENT = QColor("#0a84ff")

Fraction = tuple[float, float]


class Overlay(QWidget):
    def __init__(self, composited: bool = True):
        super().__init__()
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        flags |= Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
        if sys.platform.startswith("linux"):
            flags |= Qt.WindowType.X11BypassWindowManagerHint  # so that it can also cover panels
        self.setWindowFlags(flags)
        self.setWindowTitle("Skyfall marker")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, composited)
        self.on_shown: Callable[[], None] = lambda: None
        self._composited = composited
        self._font = QFont(self.font())
        self._font.setPixelSize(12)
        self._font.setWeight(QFont.Weight.Medium)
        self._centre, self._outline, self._arrow, self._label, self._text = QPointF(), None, None, None, ""
        self._scale = 1.0
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.clear)
        self._pulse = QVariantAnimation(self, startValue=1.9, endValue=1.0, duration=220)
        self._pulse.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._pulse.valueChanged.connect(self._pulsed)

    def _pulsed(self, value: float) -> None:
        self._scale = value
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.on_shown()

    def mark(
        self,
        at: Fraction,
        text: str,
        seconds: float | None = 1.1,  # None: until `clear`
        outline: tuple[float, float, float, float] | None = None,  # the control itself, drawn as a box instead of a ring
        arrow_from: Fraction | None = None,
    ) -> None:
        screen = QRectF(QGuiApplication.primaryScreen().geometry())
        w, h = screen.width(), screen.height()
        centre = QPointF(at[0] * w, at[1] * h)
        clearance = float(RADIUS)
        box = None
        if outline:
            box = QRectF(outline[0] * w - 4, outline[1] * h - 4, outline[2] * w + 8, outline[3] * h + 8)
            clearance = max(centre.y() - box.top(), box.bottom() - centre.y())

        arrow = None
        if arrow_from:
            start = QPointF(arrow_from[0] * w, arrow_from[1] * h)
            if math.hypot(start.x() - centre.x(), start.y() - centre.y()) > 90:
                # Stop short of the target so the head does not cover it.
                angle = math.atan2(centre.y() - start.y(), centre.x() - start.x())
                tip = QPointF(centre.x() - math.cos(angle) * (clearance + 8), centre.y() - math.sin(angle) * (clearance + 8))
                arrow = QPainterPath(start)
                arrow.lineTo(tip)
                for side in (-0.45, 0.45):
                    arrow.moveTo(tip)
                    arrow.lineTo(tip.x() - math.cos(angle + side) * 14, tip.y() - math.sin(angle + side) * 14)

        metrics = QFontMetricsF(self._font)
        self._text = metrics.elidedText(" ".join(text.split()), Qt.TextElideMode.ElideRight, 344)
        label = None
        if self._text:
            width = metrics.horizontalAdvance(self._text) + 18
            y = centre.y() + clearance + 8  # below the mark, unless that would leave the screen
            if y + 22 > h - 4:
                y = centre.y() - clearance - 30
            label = QRectF(min(max(centre.x() - width / 2, 6), w - width - 6), y, width, 22)

        # The window is only as large as the marks, so it is never in front of anything else.
        reach = RADIUS * (1.9 if self._composited else 1) + LINE
        area = box or QRectF(centre.x() - reach, centre.y() - reach, 2 * reach, 2 * reach)
        for part in (label, arrow.boundingRect() if arrow else None):
            area = area.united(part) if part else area
        area = area.adjusted(-6, -6, 6, 6).toAlignedRect()
        offset = QPointF(area.topLeft())
        self._centre = centre - offset
        self._outline, self._label = (r.translated(-offset) if r else None for r in (box, label))
        self._arrow = arrow.translated(-offset) if arrow else None

        self._pulse.stop()
        self._scale = 1.0
        self.setGeometry(area.translated(screen.topLeft().toPoint()))
        if not self._composited:
            self.setMask(self._shape())
        elif not outline:
            self._pulse.start()
        self.show()
        self.raise_()
        self.update()
        self._timer.stop()
        if seconds is not None:
            self._timer.start(int(seconds * 1000))

    def clear(self) -> None:
        self._timer.stop()
        self._pulse.stop()
        self.hide()

    def _lines(self) -> QPainterPath:
        path = QPainterPath()
        if self._outline:
            path.addRoundedRect(self._outline, 7, 7)
        else:
            path.addEllipse(self._centre, RADIUS * self._scale, RADIUS * self._scale)
        return path

    def _shape(self) -> QRegion:
        """Just the drawn parts, for desktops that cannot show a window see-through."""
        stroker = QPainterPathStroker(QPen(Qt.GlobalColor.black, LINE))
        stroked = stroker.createStroke(self._lines())
        if self._arrow:
            stroked = stroked.united(stroker.createStroke(self._arrow))
        region = QRegion()
        for polygon in stroked.simplified().toFillPolygons():
            region = region.united(QRegion(polygon.toPolygon()))
        return region.united(QRegion(self._label.toAlignedRect())) if self._label else region

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = QColor(ACCENT)
        fill.setAlphaF((0.12 if self._outline else 0.18) if self._composited else 1)
        p.setBrush(fill)
        p.setPen(QPen(ACCENT, LINE))
        p.drawPath(self._lines())
        if self._arrow:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(ACCENT, LINE, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(self._arrow)
        if self._label:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 200 if self._composited else 255))
            p.drawRoundedRect(self._label, 6, 6)
            p.setPen(Qt.GlobalColor.white)
            p.setFont(self._font)
            p.drawText(self._label, Qt.AlignmentFlag.AlignCenter, self._text)
