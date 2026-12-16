"""The small floating window: command field, status, answer, and the approval and stop buttons."""

from __future__ import annotations

import html
import re
import sys
from collections.abc import Callable

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget

from skyfall_desktop.icon import mark

WIDTH, MARGIN = 380, 14
MAX_FIELD_LINES, MAX_ANSWER_HEIGHT = 6, 340

# What Skyfall is doing, as the colour of the dot beside the status line: (light, dark).
DOTS = {
    "idle": ("#a3a7ae", "#6f747d"), "listening": ("#0a6cff", "#4f9dff"), "thinking": ("#e07a00", "#ff9f2e"),
    "acting": ("#1f9d4d", "#3ccb72"), "waiting": ("#c79a00", "#f2c533"), "problem": ("#d63939", "#ff6961"),
}  # fmt: skip

_LIGHT = {"bg": "#f7f7f8", "line": "#cfd1d6", "text": "#1c1d20", "muted": "#5d626b", "field": "#ffffff", "button": "#ffffff", "hover": "#ececef", "accent": "#0a6cff", "accent_hover": "#005ce0", "on_accent": "#ffffff"}
_DARK = {"bg": "#26272b", "line": "#43454b", "text": "#f1f2f4", "muted": "#a9adb6", "field": "#1b1c1f", "button": "#35373c", "hover": "#404248", "accent": "#2f7dff", "accent_hover": "#4b8eff", "on_accent": "#ffffff"}

_STYLE = """
QWidget {{ color: {text}; font-size: 13px; }}
QLabel {{ background: transparent; }}
#name, #detail {{ color: {muted}; font-size: 12px; }}
#status {{ font-weight: 600; }}
QPlainTextEdit {{ background: {field}; border: 1px solid {line}; border-radius: 7px; padding: 4px 5px; font-size: 14px; selection-background-color: {accent}; selection-color: {on_accent}; }}
QPlainTextEdit:focus {{ border-color: {accent}; }}
QPlainTextEdit:disabled {{ color: {muted}; background: {bg}; }}
QTextEdit {{ background: transparent; border: none; selection-background-color: {accent}; selection-color: {on_accent}; }}
QPushButton {{ background: {button}; border: 1px solid {line}; border-radius: 6px; padding: 4px 11px; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:focus {{ border-color: {accent}; }}
QPushButton#primary {{ background: {accent}; border-color: {accent}; color: {on_accent}; }}
QPushButton#primary:hover {{ background: {accent_hover}; }}
QToolButton {{ background: transparent; border: none; border-radius: 5px; padding: 3px; }}
QToolButton:hover {{ background: {hover}; }}
QToolButton::menu-indicator {{ image: none; }}
QMenu {{ background: {bg}; border: 1px solid {line}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {accent}; color: {on_accent}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 4px 6px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: {line}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
"""


def is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def _icon(kind: str, colour: str) -> QIcon:
    """Drawn rather than taken from a font, which may not have the character."""
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if kind == "close":
        p.setPen(QPen(QColor(colour), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(4.5, 4.5), QPointF(11.5, 11.5))
        p.drawLine(QPointF(11.5, 4.5), QPointF(4.5, 11.5))
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(colour))
        for x in (3.5, 8, 12.5):
            p.drawEllipse(QPointF(x, 8), 1.4, 1.4)
    p.end()
    return QIcon(pixmap)


def answer_html(text: str) -> str:
    """The model's bold is kept; everything else is shown as written."""
    safe = html.escape(text, quote=False)
    return re.sub(r"\*\*(\S(?:[^\n]*?\S)?)\*\*", r"<b>\1</b>", safe).replace("\n", "<br>")


class CommandField(QPlainTextEdit):
    """Wraps long text onto more lines and grows to fit. Enter sends, Shift+Enter starts a new line."""

    def __init__(self, on_submit: Callable[[], None], on_resize: Callable[[], None], on_escape: Callable[[], None]):
        super().__init__()
        self._on_submit, self._on_resize, self._on_escape = on_submit, on_resize, on_escape
        self.setPlaceholderText("Tell Skyfall what to do")
        self.setAccessibleName("Command")
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(2)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.textChanged.connect(self.refit)

    def refit(self) -> None:
        layout, block, lines = self.document().documentLayout(), self.document().begin(), 0
        while block.isValid():
            layout.blockBoundingRect(block)  # lays the line out, so its count is right
            lines += max(1, block.layout().lineCount())
            block = block.next()
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if lines > MAX_FIELD_LINES else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        height = QFontMetrics(self.font()).lineSpacing() * min(lines, MAX_FIELD_LINES) + 16
        if height != self.height():
            self.setFixedHeight(height)
            self._on_resize()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._on_submit()
        elif event.key() == Qt.Key.Key_Escape:
            self._on_escape()
        else:
            super().keyPressEvent(event)


class HUD(QWidget):
    """`on_submit` returns whether the command was taken; if not, it stays in the field."""

    def __init__(self, menu: QMenu, transparent: bool = True):
        super().__init__()
        self.on_submit: Callable[[str], bool] = lambda text: False
        self.on_stop: Callable[[], None] = lambda: None
        self.on_approval: Callable[[bool], None] = lambda granted: None
        self.on_toggle_listening: Callable[[], None] = lambda: None
        self.on_escape: Callable[[], None] = lambda: None
        self.on_close: Callable[[], None] = self.hide
        self.on_shown: Callable[[], None] = lambda: None  # the system's window may be a new one
        self._transparent, self._hidden_by_user, self._activity, self._answer = transparent, False, "idle", ""
        self._can_listen = False

        self.setWindowTitle("Skyfall")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, transparent)
        self.setFixedWidth(WIDTH)

        self.logo = QLabel()
        name = QLabel("Skyfall", objectName="name")
        self.menu_button = QToolButton(toolTip="Menu", accessibleName="Menu", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_button.setMenu(menu)
        self.close_button = QToolButton(toolTip="Hide", accessibleName="Close")
        self.close_button.clicked.connect(lambda: self.on_close())
        for button in (self.menu_button, self.close_button):
            button.setIconSize(QSize(16, 16))
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        top = QHBoxLayout()
        top.setSpacing(2)
        top.addWidget(self.logo)
        top.addSpacing(4)
        top.addWidget(name, 1)
        top.addWidget(self.menu_button)
        top.addWidget(self.close_button)

        self.field = CommandField(self._submit, self.fit, lambda: self.on_escape())
        self.dot = QLabel()
        self.dot.setFixedSize(9, 9)
        self.status = QLabel("Starting…", objectName="status", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        row = QHBoxLayout()
        row.setSpacing(7)
        row.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.status, 1)
        self.dot.setContentsMargins(0, 0, 0, 0)

        self.answer = QTextEdit(readOnly=True, accessibleName="Answer")
        self.answer.document().setDocumentMargin(0)
        self.answer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail = QLabel(objectName="detail", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # for setup commands

        self.listen = self._button("Hands-free: off", lambda: self.on_toggle_listening())
        self.stop = self._button("Stop", lambda: self.on_stop())
        self.deny = self._button("Don’t allow", lambda: self.on_approval(False))
        self.allow = self._button("Allow", lambda: self.on_approval(True))
        self.allow.setObjectName("primary")
        self.copy = self._button("Copy", self._copy_answer)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for button in (self.listen, self.stop, self.deny, self.allow, self.copy):
            buttons.addWidget(button)
        buttons.addStretch(1)

        column = QVBoxLayout(self)
        column.setContentsMargins(MARGIN, 8, MARGIN - 4, 12)
        column.setSpacing(7)
        column.addLayout(top)
        inner = QVBoxLayout()
        inner.setContentsMargins(0, 0, 4, 0)
        inner.setSpacing(7)
        inner.addWidget(self.field)
        inner.addLayout(row)
        inner.addWidget(self.answer)
        inner.addWidget(self.detail)
        inner.addLayout(buttons)
        column.addLayout(inner)

        for widget in (self.listen, self.answer, self.copy):
            widget.hide()
        self.set_mode("idle")
        self._apply_theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._apply_theme)
        self.fit()
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(area.right() - WIDTH - 15, area.top() + 12)

    def _button(self, title: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(title)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: action())
        return button

    # -- looks

    def _apply_theme(self, *_) -> None:
        self._colours = _DARK if is_dark() else _LIGHT
        self.setStyleSheet(_STYLE.format(**self._colours))
        self.logo.setPixmap(mark(18, is_dark(), self.devicePixelRatioF()))
        self.menu_button.setIcon(_icon("menu", self._colours["muted"]))
        self.close_button.setIcon(_icon("close", self._colours["muted"]))
        self.set_activity(self._activity)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(self._colours["bg"]))
        p.setPen(QPen(QColor(self._colours["line"]), 1))
        radius = 11 if self._transparent else 0
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    def mousePressEvent(self, event) -> None:
        # Any empty part of the window moves it. The system does the moving, so it also works where apps may not.
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def fit(self) -> None:
        """Make the window as tall as its content needs, keeping its top where the user put it."""
        if self.layout() is None:
            return
        for label in (self.status, self.detail):
            label.setVisible(bool(label.text()))
        self.layout().activate()
        self.setFixedHeight(max(96, self.layout().totalHeightForWidth(WIDTH) if self.layout().hasHeightForWidth() else self.layout().totalSizeHint().height()))

    # -- showing and keyboard focus

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.on_shown()

    def hide_for_user(self) -> None:
        """The user closed the window. It stays away until something needs them."""
        self._hidden_by_user = True
        self.hide()

    def reveal(self) -> None:
        self._hidden_by_user = False
        self.show()
        self.raise_()

    def focus_input(self) -> None:
        self._take_focus(True)
        self.reveal()
        self.activateWindow()
        self.field.setFocus()

    def release_focus(self) -> None:
        """Hand the keyboard back to the app the user was in, and stay out of its way.

        During a task this window must not have the keyboard, or Skyfall's own typing would land in it.
        """
        self._take_focus(False)

    def _take_focus(self, allowed: bool) -> None:
        refused = bool(self.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        if refused != allowed:
            return
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, not allowed)  # this also hides the window
        if not self._hidden_by_user:
            self.show()

    def covers(self, x: float, y: float) -> bool:
        """Whether a point of the main screen, as fractions, is under this window."""
        screen = QGuiApplication.primaryScreen().geometry()
        point = QPoint(screen.left() + round(x * screen.width()), screen.top() + round(y * screen.height()))
        return self.isVisible() and self.frameGeometry().adjusted(-3, -3, 3, 3).contains(point)

    # -- content

    def set_mode(self, mode: str) -> None:
        """idle | running | approval | setup (something to fix, then try again)"""
        self.field.setEnabled(mode == "idle")
        self.stop.setVisible(mode in ("running", "approval"))
        self.allow.setVisible(mode in ("approval", "setup"))
        self.deny.setVisible(mode == "approval")
        self.listen.setVisible(self._can_listen and mode != "approval")  # room for the buttons that matter then
        if mode == "setup":
            self.set_approval_titles("Try again", "")
        if mode in ("idle", "setup"):
            self._take_focus(True)
        self.fit()

    def set_approval_titles(self, allow: str = "Allow", deny: str = "Don’t allow") -> None:
        """The two approval buttons double as "I did it" and "Skip" in guide mode."""
        self.allow.setText(allow)
        self.deny.setText(deny)

    def set_activity(self, activity: str) -> None:
        self._activity = activity
        self.dot.setStyleSheet(f"margin-top: 4px; min-height: 9px; max-height: 9px; border-radius: 4px; background: {DOTS[activity][is_dark()]};")
        self.dot.setFixedHeight(13)

    def set_status(self, text: str, detail: str = "") -> None:
        self.status.setText(text)
        self.detail.setText(detail)
        self.answer.hide()
        self.copy.hide()
        self.fit()

    def show_answer(self, text: str, title: str, detail: str) -> None:
        self._answer = text
        self.status.setText(title)
        self.detail.setText(detail)
        self.answer.setHtml(answer_html(text))
        document = self.answer.document()
        document.setTextWidth(WIDTH - 2 * MARGIN - 8)
        self.answer.setFixedHeight(min(MAX_ANSWER_HEIGHT, int(document.size().height()) + 4))
        self.answer.verticalScrollBar().setValue(0)
        self.answer.show()
        self.copy.setText("Copy")
        self.copy.show()
        self.fit()

    def set_listening(self, on: bool, available: bool = True) -> None:
        self._can_listen = available
        self.listen.setVisible(available and self.deny.isHidden())
        self.listen.setText("Hands-free: on" if on else "Hands-free: off")
        self.fit()

    def _copy_answer(self) -> None:
        QGuiApplication.clipboard().setText(self._answer)
        self.copy.setText("Copied")

    def _submit(self) -> None:
        text = self.field.toPlainText().strip()
        if text and self.on_submit(text):
            self.field.clear()


def prepare_environment(environ: dict[str, str]) -> None:
    """Before Qt starts. On Wayland, only an X11 window may stay on top and choose its place."""
    if sys.platform.startswith("linux") and environ.get("WAYLAND_DISPLAY") and environ.get("DISPLAY"):
        environ.setdefault("QT_QPA_PLATFORM", "xcb")
