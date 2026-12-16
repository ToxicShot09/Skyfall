"""The panel's colours, sizes and type. `host/Sources/Skyfall/Style.swift` holds the same values for the
Mac: change both together.

The panel is ink on paper. Colour appears only when it means something: blue while Skyfall is
listening, amber when it needs the user, green when it is done, red when something is wrong.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication

WIDTH, ORB, RADIUS, PAD = 400, 56, 22, 16
SHADOW = 16  # the soft edge round the panel, inside its window

REGULAR, MEDIUM, BOLD = QFont.Weight.Normal, QFont.Weight.Medium, QFont.Weight.DemiBold

# name: (light, dark), each red, green, blue and, if it is see-through, how solid it is.
_TONES = {
    "listening": ((0, 92, 209), (102, 179, 255)),
    "waiting": ((153, 84, 0), (255, 179, 77)),
    "done": ((13, 110, 48), (92, 214, 135)),
    "problem": ((189, 31, 33), (255, 128, 117)),
    # The same colours as light falling on the panel: brighter, since no words are written in them.
    "listening_light": ((51, 140, 255), (77, 158, 255)),
    "waiting_light": ((255, 173, 31), (255, 158, 51)),
    "done_light": ((56, 204, 115), (71, 204, 122)),
    "problem_light": ((255, 92, 87), (255, 92, 87)),
    # The fill of fields and quiet buttons, and the line round them.
    "well": ((255, 255, 255, 0.72), (255, 255, 255, 0.07)),
    "line": ((0, 0, 0, 0.13), (255, 255, 255, 0.15)),
    "hover": ((0, 0, 0, 0.07), (255, 255, 255, 0.11)),
    # A main button is solid ink with the paper colour on it.
    "ink": ((18, 18, 20), (247, 247, 250)),
    "on_ink": ((255, 255, 255), (18, 18, 20)),
    "quiet": ((18, 18, 20, 0.70), (247, 247, 250, 0.72)),
    # On the Mac the panel is glass. Here it is solid, so it can be read over anything.
    "paper": ((246, 246, 248), (30, 31, 35)),
    "edge": ((0, 0, 0, 0.16), (255, 255, 255, 0.16)),
}

_STYLE = """
QPlainTextEdit, QTextEdit {{ background: transparent; border: none; color: {ink}; selection-background-color: {selection}; selection-color: {ink}; }}
QMenu {{ background: {paper}; color: {ink}; border: 1px solid {line}; border-radius: 10px; padding: 5px; font-size: 13px; }}
QMenu::item {{ padding: 6px 22px 6px 26px; border-radius: 6px; }}
QMenu::item:selected {{ background: {hover}; }}
QMenu::item:disabled {{ color: {quiet}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 5px 8px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 7px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {line}; border-radius: 3px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {quiet}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QToolTip {{ background: {paper}; color: {ink}; border: 1px solid {line}; padding: 4px 6px; }}
"""


class Look(QObject):
    """The colours for the system's light or dark setting, and a signal for when that changes."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _: self.changed.emit())

    @property
    def dark(self) -> bool:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark

    def __getitem__(self, name: str) -> QColor:
        r, g, b, *solid = _TONES[name][self.dark]
        colour = QColor(r, g, b)
        colour.setAlphaF(solid[0] if solid else 1)
        return colour

    def css(self, name: str) -> str:
        c = self[name]
        return f"rgba({c.red()}, {c.green()}, {c.blue()}, {c.alphaF():.3f})"

    def sheet(self) -> str:
        selection = self["listening_light"]
        selection.setAlphaF(0.32)
        return _STYLE.format(**{name: self.css(name) for name in _TONES}, selection=f"rgba({selection.red()}, {selection.green()}, {selection.blue()}, 0.32)")


_look: Look | None = None


def look() -> Look:
    global _look
    if _look is None:
        _look = Look()
    return _look


def font(size: int, weight: QFont.Weight = REGULAR) -> QFont:
    """The system's own typeface, at a size in pixels."""
    f = QFont(QGuiApplication.font())
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def reduce_motion() -> bool:
    """Whether the user asked the system for less movement."""
    try:
        hints = QGuiApplication.styleHints()
        wishes = hints.accessibility()  # each in a variable, or Python lets go of it too early
        return wishes.motionPreference() == Qt.MotionPreference.ReducedMotion
    except AttributeError:  # an older Qt
        if sys.platform != "win32":
            return False
        import ctypes

        animated = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(animated), 0)  # SPI_GETCLIENTAREAANIMATION
        return not animated.value
