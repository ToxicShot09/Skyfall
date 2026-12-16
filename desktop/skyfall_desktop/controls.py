"""The small parts the panel is made of: words, buttons, the field, and lists that scroll when they are long."""

from __future__ import annotations

import html
import math
import re
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QLinearGradient, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget

from skyfall_desktop import glyphs
from skyfall_desktop.style import BOLD, MEDIUM, REGULAR, font, look

MAX_FIELD_LINES = 6


class Words(QLabel):
    """Text in one of the panel's colours. It wraps, or with `lines` ends in “…” after that many."""

    def __init__(self, text: str = "", size: int = 13, weight: QFont.Weight = REGULAR, tone: str = "ink", lines: int | None = None, leading: float = 0):
        super().__init__(text)
        self.setFont(font(size, weight))
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.lines, self._tone, self._leading, self._faded = lines, tone, leading, 1.0
        self._laid: tuple | None = None
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(lines != 1)
        self.setSizePolicy(policy)

    def set_tone(self, tone: str) -> None:
        if tone != self._tone:
            self._tone = tone
            self.update()

    def restyle(self, size: int, weight: QFont.Weight, tone: str) -> None:
        self.setFont(font(size, weight))
        self._laid = None
        self.set_tone(tone)
        self.updateGeometry()

    def set_lines(self, lines: int | None) -> None:
        if lines != self.lines:
            self.lines = lines
            self.updateGeometry()

    def fade(self, amount: float) -> None:
        self._faded = amount
        self.update()

    def _lay(self, width: float) -> tuple[list[str], float]:
        """The lines of text, and how tall each is."""
        key = (width, self.text(), self.lines)
        if self._laid and self._laid[0] == key:
            return self._laid[1:]
        metrics, rows = QFontMetricsF(self.font()), []
        paragraphs = self.text().split("\n")
        for n, paragraph in enumerate(paragraphs):
            layout = QTextLayout(paragraph, self.font())
            layout.setTextOption(QTextOption(Qt.AlignmentFlag.AlignLeft))
            option = layout.textOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)
            layout.beginLayout()
            while True:
                last = self.lines is not None and len(rows) == self.lines - 1
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(max(width, 1))
                start, length = line.textStart(), line.textLength()
                if last:
                    more = " …" if n < len(paragraphs) - 1 and start + length >= len(paragraph) else ""
                    rows.append(metrics.elidedText(paragraph[start:] + more, Qt.TextElideMode.ElideRight, width))
                    break
                rows.append(paragraph[start : start + length].rstrip())
            layout.endLayout()
            if self.lines is not None and len(rows) >= self.lines:
                break
            if not paragraph:
                rows.append("")
        self._laid = (key, rows, math.ceil(metrics.height()) + self._leading)
        return self._laid[1:]

    def hasHeightForWidth(self) -> bool:
        return self.lines != 1

    def heightForWidth(self, width: int) -> int:
        rows, height = self._lay(width)
        return math.ceil(len(rows) * height - self._leading)

    def sizeHint(self) -> QSize:
        metrics = QFontMetricsF(self.font())
        width = max((metrics.horizontalAdvance(line) for line in self.text().split("\n")), default=0)
        return QSize(math.ceil(width) + 1, math.ceil(metrics.height()))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setFont(self.font())
        p.setPen(look()[self._tone])
        p.setOpacity(self._faded)
        rows, height = self._lay(self.width())
        ascent = QFontMetricsF(self.font()).ascent()
        top = max(0, (self.height() - len(rows) * height + self._leading) / 2)
        for n, row in enumerate(rows):
            p.drawText(QPointF(0, top + n * height + ascent), row)


class Glyph(QWidget):
    """An icon beside some words."""

    def __init__(self, name: str, size: int = 14, tone: str = "quiet", box: int = 18, height: int | None = None):
        super().__init__()
        self.name, self._size, self._tone = name, size, tone
        self.setFixedSize(box, height or box)

    def paintEvent(self, event) -> None:
        side = (self.width() - self._size) / 2, (self.height() - self._size) / 2
        glyphs.draw(QPainter(self), self.name, QRectF(*side, self._size, self._size), look()[self._tone])


def swap_rows(layout: QLayout, widgets: list[QWidget], keep: int = 0) -> None:
    """Replace what is in a layout after the first `keep` widgets."""
    while layout.count() > keep:
        old = layout.takeAt(keep).widget()
        old.hide()
        old.deleteLater()
    for widget in widgets:
        layout.addWidget(widget)
        widget.show()  # at once, or it does not count when the panel is measured


class _Button(QPushButton):
    """What every button here shares: it answers to the pointer, shows the keyboard's place, and gives a little when pressed."""

    radius = 8.0

    def __init__(self, title: str, action: Callable[[], None]):
        super().__init__(title)
        self.setAutoDefault(False)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: action())

    @property
    def hot(self) -> bool:
        return self.isEnabled() and self.underMouse()

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(self.rect())
        if self.isDown():
            p.translate(box.center())
            p.scale(0.96, 0.96)
            p.translate(-box.center())
        self.draw(p, box)
        if self.hasFocus():
            p.setOpacity(1)
            p.setPen(QPen(look()["listening"], 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box.adjusted(1, 1, -1, -1), self.radius, self.radius)

    def draw(self, p: QPainter, box: QRectF) -> None:
        raise NotImplementedError

    def fill(self, p: QPainter, box: QRectF, colour: QColor, line: QColor | None = None) -> None:
        p.setBrush(colour)
        p.setPen(QPen(line, 1) if line else Qt.PenStyle.NoPen)
        inset = 0.5 if line else 0
        p.drawRoundedRect(box.adjusted(inset, inset, -inset, -inset), self.radius, self.radius)


class IconButton(_Button):
    """A small round button with an icon. Its name shows when the pointer rests on it."""

    def __init__(self, icon: str, label: str, action: Callable[[], None], size: int = 26, solid: bool = False):
        super().__init__("", action)
        self.icon_name, self.solid, self.radius = icon, solid, size / 2
        self.setFixedSize(size, size)
        self.set(icon, label)

    def set(self, icon: str, label: str, solid: bool | None = None) -> None:
        self.icon_name, self.solid = icon, self.solid if solid is None else solid
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.update()

    def draw(self, p: QPainter, box: QRectF) -> None:
        if self.solid or self.hot:
            self.fill(p, box, look()["ink" if self.solid else "hover"])
        size = round(box.width() * 0.56)
        inner = QRectF((box.width() - size) / 2, (box.height() - size) / 2, size, size)
        glyphs.draw(p, self.icon_name, inner, look()["on_ink" if self.solid else "ink" if self.hot else "quiet"], 1.6)


class WordButton(_Button):
    """A button with words on it. At most one `solid` button shows at a time: the thing most people want next."""

    radius = 11.0

    def __init__(self, title: str, action: Callable[[], None], icon: str = "", solid: bool = False):
        super().__init__(title, action)
        self.icon_name, self.solid = icon, solid
        self.setFont(font(13, MEDIUM))
        self.setFixedHeight(34)

    def set_solid(self, solid: bool) -> None:
        self.solid = solid
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(QFontMetrics(self.font()).horizontalAdvance(self.text()) + 30 + (18 if self.icon_name else 0), 34)

    def draw(self, p: QPainter, box: QRectF) -> None:
        if self.solid:
            p.setOpacity(0.86 if self.hot else 1)
            self.fill(p, box, look()["ink"])
        else:
            self.fill(p, box, look()["well"], look()["line"])
            if self.hot:
                self.fill(p, box, look()["hover"])
        _words_with_icon(p, box, self.text(), self.font(), look()["on_ink" if self.solid else "ink"], self.icon_name, 12, 6)


class QuietButton(_Button):
    """A button that looks like text until the pointer is over it. `OUTSET` is its empty edge on each side."""

    OUTSET = 8

    def __init__(self, title: str, action: Callable[[], None], icon: str = "", tone: str = "quiet", icon_last: bool = False):
        super().__init__(title, action)
        self.icon_name, self._tone, self._icon_last = icon, tone, icon_last
        self.setFont(font(12, MEDIUM))
        self.setFixedHeight(24)

    def sizeHint(self) -> QSize:
        return QSize(QFontMetrics(self.font()).horizontalAdvance(self.text()) + 2 * self.OUTSET + 1 + (15 if self.icon_name else 0), 24)

    def draw(self, p: QPainter, box: QRectF) -> None:
        if self.hot:
            self.fill(p, box, look()["hover"])
        _words_with_icon(p, box, self.text(), self.font(), look()["ink" if self.hot else self._tone], self.icon_name, 11, 4, self._icon_last)


def _words_with_icon(p: QPainter, box: QRectF, text: str, face: QFont, colour: QColor, icon: str, size: int, gap: int, icon_last: bool = False) -> None:
    metrics = QFontMetricsF(face)
    wide = metrics.horizontalAdvance(text)
    x = box.center().x() - (wide + (size + gap if icon else 0)) / 2
    if icon and not icon_last:
        glyphs.draw(p, icon, QRectF(x, box.center().y() - size / 2, size, size), colour, 1.7)
        x += size + gap
    p.setPen(colour)
    p.setFont(face)
    p.drawText(QPointF(x, box.center().y() + (metrics.ascent() - metrics.descent()) / 2), text)
    if icon and icon_last:
        glyphs.draw(p, icon, QRectF(x + wide + gap, box.center().y() - size / 2, size, size), colour, 1.7)


class IdeaRow(_Button):
    """One line to choose from under the field."""

    radius = 9.0

    def __init__(self, icon: str, text: str, action: Callable[[], None]):
        super().__init__(text, action)
        self.icon_name = icon
        self.setFont(font(13))
        self.setFixedHeight(30)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the field keeps the keyboard, and the list stays open
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def draw(self, p: QPainter, box: QRectF) -> None:
        if self.hot:
            self.fill(p, box, look()["hover"])
        glyphs.draw(p, self.icon_name, QRectF(10, box.center().y() - 7, 14, 14), look()["quiet"])
        metrics = QFontMetricsF(self.font())
        p.setFont(self.font())
        p.setPen(look()["ink" if self.hot else "quiet"])
        text = metrics.elidedText(" ".join(self.text().split()), Qt.TextElideMode.ElideRight, box.width() - 44)
        p.drawText(QPointF(36, box.center().y() + (metrics.ascent() - metrics.descent()) / 2), text)


class KeyCap(QLabel):
    """A key, drawn as one."""

    def __init__(self, name: str):
        super().__init__(name)
        self.setFont(font(11, MEDIUM))
        self.setFixedSize(QFontMetrics(self.font()).horizontalAdvance(name) + 12, 18)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(look()["line"], 1))
        p.setBrush(look()["well"])
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        p.setPen(look()["quiet"])
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class KeyHint(QWidget):
    """Words with keys among them: “Hold [right Ctrl] to talk”."""

    def __init__(self):
        super().__init__()
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(5)
        self._parts: list = []

    def show_parts(self, *parts: str | tuple[str, ...]) -> None:
        """Strings are words; a tuple holds the names of keys."""
        if parts == tuple(self._parts):
            return
        self._parts = list(parts)
        widgets: list[QWidget] = []
        for part in parts:
            widgets += [KeyCap(key) for key in part] if isinstance(part, tuple) else [Words(part, 12, tone="quiet", lines=1)]
        swap_rows(self._row, widgets)

    @property
    def text(self) -> str:
        return " ".join(" ".join(part) if isinstance(part, tuple) else part for part in self._parts)


class StepRow(QWidget):
    """An icon and what was done."""

    def __init__(self, icon: str, text: str, tone: str = "quiet", strong: bool = False):
        super().__init__()
        self.words = Words(text, 13, MEDIUM if strong else REGULAR, tone, lines=2)
        self.icon = Glyph(icon if glyphs.has(icon) else "step", 14, tone, 18, self.words.sizeHint().height())
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.words, 1)

    def set(self, icon: str, text: str, tone: str, strong: bool) -> None:
        self.icon.name, self.icon._tone = icon if glyphs.has(icon) else "step", tone
        self.icon.update()
        self.words.restyle(13, MEDIUM if strong else REGULAR, tone)
        self.words.setText(text)
        self.words.fade(1)


class _Fade(QWidget):
    """Words fade out at the bottom edge of a list when there is more below."""

    def __init__(self, parent: QScrollArea | QTextEdit):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._bar = parent.verticalScrollBar()
        self._bar.valueChanged.connect(self._look)
        self._bar.rangeChanged.connect(self._look)
        self.hide()

    def _look(self, *_) -> None:
        area = self.parentWidget()
        self.setGeometry(0, area.height() - 20, area.width() - 8, 20)
        self.setVisible(self._bar.value() < self._bar.maximum() - 2)
        self.raise_()

    def paintEvent(self, event) -> None:
        paper, clear = look()["paper"], look()["paper"]
        clear.setAlpha(0)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, clear)
        gradient.setColorAt(1, paper)
        QPainter(self).fillRect(self.rect(), gradient)


class StepList(QScrollArea):
    """Every step, as tall as it needs up to a limit, with the newest in view."""

    LIMIT = 190

    def __init__(self):
        super().__init__()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("Steps")
        self._inner = QWidget()
        self._column = QVBoxLayout(self._inner)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(8)
        self.setWidget(self._inner)
        self._shown: list[tuple[str, str]] = []
        self._fade = _Fade(self)

    def show_steps(self, steps: list[tuple[str, str]]) -> None:
        """`steps`: (text, kind)."""
        same = len(self._shown) if steps[: len(self._shown)] == self._shown else 0
        swap_rows(self._column, [StepRow(kind, text) for text, kind in steps[same:]], keep=same)
        self._shown = list(steps)

    def refit(self, width: int) -> None:
        for row in self.findChildren(StepRow):
            row.layout().invalidate()
            row.updateGeometry()
        self._column.invalidate()
        tall = max(0, self._column.totalHeightForWidth(width)) if self._shown else 0
        self._inner.setMinimumHeight(tall)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if tall > self.LIMIT else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(min(tall, self.LIMIT))
        self.verticalScrollBar().setMaximum(max(0, tall - self.LIMIT))
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())


class Reading(QTextEdit):
    """Text to read and copy from: as tall as it needs up to a limit, then it scrolls."""

    def __init__(self, name: str, size: int, limit: int, weight: QFont.Weight = REGULAR, tone: str = "ink"):
        super().__init__(readOnly=True, accessibleName=name)
        self._limit, self._size, self._weight, self._tone, self._source, self._rich = limit, size, weight, tone, "", False
        self.document().setDocumentMargin(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._fade = _Fade(self)

    def show_text(self, text: str, rich: bool = False) -> None:
        self._source, self._rich = text, rich
        self.redraw()
        self.verticalScrollBar().setValue(0)

    def redraw(self) -> None:
        """Again, in the colours of now."""
        self.document().setDefaultFont(font(self._size, self._weight))
        body = answer_html(self._source) if self._rich else f'<p style="line-height:118%; margin:0">{html.escape(self._source, quote=False).replace(chr(10), "<br>")}</p>'
        self.setHtml(f'<div style="color:{look().css(self._tone)}">{body}</div>' if not self._rich else body)

    def refit(self, width: int) -> None:
        document = self.document()
        # Measured at the width it will have, not the width it has now: the first time, that is not set yet.
        document.setTextWidth(width)
        tall = math.ceil(document.size().height())
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if tall > self._limit else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(min(self._limit, tall))


class CommandField(QPlainTextEdit):
    """Wraps long text onto more lines and grows to fit. Enter sends, Shift+Enter starts a new line,
    and the up arrow brings back what was asked before."""

    def __init__(self, on_submit: Callable[[], None], on_change: Callable[[], None], on_escape: Callable[[], None]):
        super().__init__()
        self._on_submit, self._on_change, self._on_escape = on_submit, on_change, on_escape
        self.history: list[str] = []  # newest first
        self._at, self._draft = -1, ""
        self.setFont(font(15))
        self.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.setAccessibleName("Command")
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        self.textChanged.connect(self._changed)

    def _changed(self) -> None:
        self.refit()
        self._on_change()

    def refit(self) -> None:
        layout, block, lines = self.document().documentLayout(), self.document().begin(), 0
        while block.isValid():
            layout.blockBoundingRect(block)  # lays the line out, so its count is right
            lines += max(1, block.layout().lineCount())
            block = block.next()
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if lines > MAX_FIELD_LINES else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        height = math.ceil(QFontMetricsF(self.font()).lineSpacing() * min(lines, MAX_FIELD_LINES)) + 1
        if height != self.height():
            self.setFixedHeight(height)
            self._on_change()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refit()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._on_change()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._on_change()

    def replace(self, text: str) -> None:
        self.setPlainText(text)
        self.moveCursor(self.textCursor().MoveOperation.End)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._on_submit()
        elif key == Qt.Key.Key_Escape:
            self.clear() if self.toPlainText() else self._on_escape()
        elif key == Qt.Key.Key_Up and self._recall(1) or key == Qt.Key.Key_Down and self._recall(-1):
            pass
        else:
            self._at = -1 if event.text() else self._at
            super().keyPressEvent(event)

    def _recall(self, step: int) -> bool:
        """Go through earlier tasks, if the arrow would not have moved the cursor inside the text."""
        text = self.toPlainText()
        browsing = 0 <= self._at < len(self.history) and text == self.history[self._at]
        if text and not browsing:
            return False
        if not browsing:
            self._at, self._draft = -1, text
        to = self._at + step
        if to < -1 or to >= len(self.history):
            return browsing
        self._at = to
        self.replace(self.history[to] if to >= 0 else self._draft)
        return True


class CommandBar(QWidget):
    """The field with its button: microphone while it is empty, send once there is something to send."""

    def __init__(self, field: CommandField, button: IconButton):
        super().__init__()
        self._field = field
        self.setCursor(Qt.CursorShape.IBeamCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 6, 7, 6)
        row.setSpacing(8)
        inner = QVBoxLayout()
        inner.setContentsMargins(0, 5, 0, 5)
        inner.addStretch(1)
        inner.addWidget(field)
        inner.addStretch(1)
        row.addLayout(inner, 1)
        row.addWidget(button, 0, Qt.AlignmentFlag.AlignBottom)
        self.setMinimumHeight(42)

    def mousePressEvent(self, event) -> None:
        self._field.setFocus()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(look()["well"])
        p.setPen(QPen(look()["quiet" if self._field.hasFocus() else "line"], 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)


class Well(QWidget):
    """A quiet box for a few things side by side."""

    def __init__(self):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(14, 10, 8, 10)
        self.row.setSpacing(10)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(look()["well"])
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)


# -- the model's answer


def _inline(words: str) -> str:
    """Bold, italics and inline code. A link is shown with its address and cannot be clicked: the model may
    be repeating something a web page told it to say."""
    parts = re.split(r"`([^`\n]+)`", html.escape(words, quote=False))
    for n in range(0, len(parts), 2):
        part = re.sub(r"!?\[([^\]\n]+)\]\(([^)\s]+)\)", lambda m: m[1] if m[1] == m[2] else f"{m[1]} ({m[2]})", parts[n])
        part = re.sub(r"\*\*(\S(?:[^\n]*?\S)?)\*\*", r"<b>\1</b>", part)
        parts[n] = re.sub(r"(?<![\w*])\*(?![\s*])([^*\n]*[^\s*])\*(?![\w*])", r"<i>\1</i>", part)
    for n in range(1, len(parts), 2):
        parts[n] = f"<code>{parts[n]}</code>"
    return "".join(parts)


def answer_html(text: str) -> str:
    """The formatting small models actually use: paragraphs, lists, headings, code, bold and italics. Anything else is shown as written."""
    ink, quiet, well = look().css("ink"), look().css("quiet"), look().css("hover")
    blocks: list[str] = []
    words: list[str] = []
    items: list[str] = []
    code: list[str] | None = None

    def flush() -> None:
        if words:
            blocks.append(f'<p style="color:{ink}; line-height:120%; margin:0 0 8px 0">{"<br>".join(_inline(w) for w in words)}</p>')
        if items:
            blocks.append(f'<table cellspacing="0" cellpadding="0" style="margin:0 0 8px 0">{"".join(items)}</table>')
        words.clear()
        items.clear()

    def flush_code() -> None:
        inside = html.escape("\n".join(code or []), quote=False)
        blocks.append(f'<table width="100%" cellspacing="0" cellpadding="9" style="margin:0 0 8px 0"><tr><td bgcolor="{well}"><pre style="color:{ink}; font-size:12px; margin:0">{inside}</pre></td></tr></table>')

    for line in text.splitlines():
        bare = line.strip()
        if bare.startswith("```"):
            if code is None:
                flush()
                code = []
            else:
                flush_code()
                code = None
        elif code is not None:
            code.append(line)
        elif not bare:
            flush()
        elif m := re.match(r"#{1,6}\s+(.+)$", bare):
            flush()
            blocks.append(f'<p style="color:{ink}; font-weight:{int(BOLD)}; margin:4px 0 6px 0">{_inline(m[1])}</p>')
        elif m := re.match(r"([-*•]|\d{1,3}[.)])\s+(.+)$", bare):
            if words:
                flush()
            lead = line[: len(line) - len(line.lstrip())].replace("\t", "  ")
            indent = 16 * min(len(lead) // 2, 3)
            marker = m[1] if m[1][0].isdigit() else "•"
            items.append(
                f'<tr><td width="{20 + indent}" align="right" style="color:{quiet}; padding-right:8px">{marker}</td>'
                f'<td style="color:{ink}; padding-bottom:4px"><p style="line-height:118%; margin:0">{_inline(m[2])}</p></td></tr>'
            )
        else:
            if items:
                flush()
            words.append(bare)
    if code is not None:
        flush_code()
    flush()
    return "".join(blocks)
