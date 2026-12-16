"""The floating window: one panel that changes shape to show only what matters right now.

`host/Sources/Skyfall/PanelView.swift` is the same panel for the Mac.
"""

from __future__ import annotations

import math
import re
import sys
import time
from collections.abc import Callable
from functools import lru_cache

from PySide6.QtCore import QEasingCurve, QElapsedTimer, QPoint, QPropertyAnimation, QRect, QRectF, QSettings, QSizeF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QActionGroup, QColor, QGuiApplication, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QLayout, QMenu, QVBoxLayout, QWidget

from skyfall_desktop import style
from skyfall_desktop.controls import CommandBar, CommandField, Glyph, IconButton, IdeaRow, KeyHint, QuietButton, Reading, StepList, StepRow, Well, WordButton, Words, swap_rows
from skyfall_desktop.mark import MarkMotion, MarkView, VoiceMeter, Waveform
from skyfall_desktop.style import BOLD, MEDIUM, ORB, PAD, RADIUS, REGULAR, SHADOW, WIDTH, look

# key: (name, what it means)
MODES = {
    "auto": ("Act for me", "Skyfall does the clicking and typing"),
    "confirm": ("Ask before each step", "Nothing happens until you allow it"),
    "guide": ("Guide me", "Skyfall points, you click"),
}
SUGGESTIONS = (("said", "Explain each setting on this page"), ("lines", "Summarise what is on my screen"), ("list", "Open a new note and start a packing list"))
KEEP_RECENTS = 20

TONES = {"listening": "listening", "transcribing": "listening", "setup": "waiting", "approval": "waiting", "guide": "waiting", "done": "done", "failed": "problem"}
ACTIVITIES = {"starting": "starting", "listening": "listening", "transcribing": "thinking", "approval": "waiting", "guide": "waiting"}
ANNOUNCED = {"paused": "Paused", "approval": "Skyfall needs your OK", "guide": "Your turn", "done": "Done", "stopped": "Stopped", "failed": "Something went wrong", "setup": "Skyfall needs something"}
# States in which the user may type here. In the others the keyboard belongs to the user's app.
TYPING = ("setup", "starting", "ready", "paused", "done", "stopped", "failed")


def duration(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60} s"


def _forget_sizes(layout: QLayout) -> None:
    """Layouts inside layouts keep the sizes they measured, even after the words in them change."""
    layout.invalidate()
    for n in range(layout.count()):
        item = layout.itemAt(n)
        if inner := item.layout():
            _forget_sizes(inner)
        elif (part := item.widget()) and part.layout():
            _forget_sizes(part.layout())
            part.updateGeometry()


def _blend(under: QColor, over: QColor, amount: float) -> QColor:
    return QColor(*(round(u + (o - u) * amount) for u, o in zip(under.getRgb()[:3], over.getRgb()[:3], strict=True)))


@lru_cache(maxsize=32)
def _shadow(width: int, height: int, radius: int, ratio: float, dark: bool) -> QPixmap:
    """A soft shadow round a rounded box of this size, with `SHADOW` of room on every side."""
    pixmap = QPixmap(round((width + 2 * SHADOW) * ratio), round((height + 2 * SHADOW) * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    reach, drop, strength = SHADOW - 3, 3, 0.40 if dark else 0.17
    total = sum(range(1, reach + 1))
    for out in range(reach, 0, -1):  # each layer adds to the ones outside it
        p.setBrush(QColor(0, 0, 0, round(255 * strength * (reach + 1 - out) / total)))
        p.drawRoundedRect(QRectF(SHADOW - out, SHADOW - out + drop, width + 2 * out, height + 2 * out), radius + out, radius + out)
    p.end()
    return pixmap


class HUD(QWidget):
    """`on_submit` takes a command; what the window does about it is up to the caller."""

    def __init__(self, menu: QMenu, transparent: bool = True, settings: QSettings | None = None):
        super().__init__()
        nothing = lambda *_: None  # noqa: E731
        self.on_submit: Callable[[str], None] = nothing
        self.on_stop: Callable[[], None] = nothing
        self.on_pause: Callable[[], None] = nothing
        self.on_resume: Callable[[], None] = nothing
        self.on_approval: Callable[[bool], None] = nothing
        self.on_retry: Callable[[], None] = nothing
        self.on_open_log: Callable[[], None] = nothing
        self.on_toggle_listening: Callable[[], None] = nothing
        self.on_mode: Callable[[str], None] = nothing
        self.on_escape: Callable[[], None] = nothing
        self.on_close: Callable[[], None] = self.hide_for_user
        self.on_shown: Callable[[], None] = nothing  # the system's window may be a new one
        self.loudness: Callable[[], float] = lambda: 0.0  # how loud the microphone has been since the last call
        self.stop_keys: tuple[str, ...] = ()
        self.talk_keys: tuple[str, ...] = ()

        # What it shows. `_refresh` puts it on the window.
        self.phase, self.title, self.detail = "starting", "Getting ready", ""
        self.task, self.steps, self.acting, self.stopping = "", [], False, False  # steps: (text, kind)
        self.question, self.reason, self.answer, self.summary, self.speed = "", "", "", "", ""
        self.transcript, self.notice, self.queued = "", "", ""
        self.can_listen = self.hands_free = self.can_retry = self.show_all_steps = self.tucked = False
        self.mode, self._started_at, self._before_listening = "auto", time.monotonic(), None

        self._settings, self._menu, self._transparent = settings, menu, transparent
        self._hidden_by_user, self._busy = False, True
        saved = settings.value("recentTasks") if settings else None
        self.recents: list[str] = [saved] if isinstance(saved, str) else list(saved or [])

        self.setWindowTitle("Skyfall")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, transparent)

        self._margin = SHADOW if transparent else 0
        self._stage = QWidget(self)  # as large as the panel; what does not fit is cut off at its edge
        self._column = QWidget(self._stage)
        self._build()
        self.motion, self.meter = MarkMotion(), self.wave.meter
        self.mark = MarkView(self._stage, self.motion)

        # Moving parts
        self._frames, self._since = QTimer(self, interval=33), QElapsedTimer()
        self._frames.timeout.connect(self._tick)
        self._seconds = QTimer(self, interval=1000)
        self._seconds.timeout.connect(self._show_progress)
        self._quiet_down, self._uncopy = QTimer(self, singleShot=True), QTimer(self, singleShot=True, interval=1600)
        self._quiet_down.timeout.connect(lambda: self.note(""))
        self._uncopy.timeout.connect(self._copy_shown)
        self._effect = QGraphicsOpacityEffect(self._column, enabled=False)
        self._column.setGraphicsEffect(self._effect)
        self._appear = QPropertyAnimation(self._effect, b"opacity", self, duration=220, startValue=0.0, endValue=1.0, easingCurve=QEasingCurve.Type.OutCubic)
        self._appear.finished.connect(lambda: self._effect.setEnabled(False))
        self._grow = QVariantAnimation(self, duration=300, easingCurve=QEasingCurve.Type.OutQuint)
        self._grow.valueChanged.connect(self._grown_to)
        self._grow.finished.connect(self._grown)

        # Where it is: the corner that stays put when it grows or shrinks, the one nearest a corner of the screen.
        self._size, self._goal = QSizeF(WIDTH, 120), QSizeF(WIDTH, 120)
        self._window_box = QRect()
        self._pressed_at: QPoint | None = None
        self._dragging = False
        self._moved = QTimer(self, singleShot=True, interval=250)
        self._moved.timeout.connect(self._remember_place)
        self._restore_place()

        self._busy = False
        look().changed.connect(self._apply_theme)
        self._apply_theme()
        self._enter("starting")

    # -- the parts, top to bottom. Each state shows some of them.

    def _build(self) -> None:
        column = QVBoxLayout(self._column)
        column.setContentsMargins(0, PAD, 0, PAD)
        column.setSpacing(12)

        def row(*parts, left: int = PAD, right: int = PAD, spacing: int = 8) -> QHBoxLayout:
            """Widgets side by side; a number is a gap, and None takes the space that is left."""
            line = QHBoxLayout()
            line.setContentsMargins(left, 0, right, 0)
            line.setSpacing(spacing)
            for part in parts:
                if part is None:
                    line.addStretch(1)
                elif isinstance(part, int):
                    line.addSpacing(part)
                elif isinstance(part, tuple):
                    line.addWidget(*part)
                else:
                    line.addWidget(part)
            column.addLayout(line)
            return line

        # The same place in every state, so the eye can stay there. The mark is drawn at the left of it.
        self.heading = Words("", 13, BOLD, lines=1)
        self.stop_task = QuietButton("Stop task", lambda: self.on_stop())
        self.copy = IconButton("copy", "Copy the answer", self._copy_answer)
        self.pause = IconButton("pause", "Pause, and say what to do differently", lambda: self.on_pause(), 28)
        self.stop = IconButton("stop", "Stop", lambda: self.on_stop(), 28)
        self.menu_button = IconButton("menu", "Menu", lambda: self._menu.popup(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height() + 4))))
        self.shrink = IconButton("minus", "Shrink to a button", lambda: self.tuck(True))
        self.close_button = IconButton("close", "Hide", lambda: self.on_close())
        header = row(34, (self.heading, 1), self.stop_task, self.copy, self.pause, self.stop, self.menu_button, self.shrink, self.close_button, right=PAD - 5, spacing=2)
        header.addStrut(26)

        self.task_label = Words("", 15, MEDIUM, lines=2)
        self.words = Words("", 12, tone="quiet")
        self.report = Reading("Details", 13, 160, tone="quiet")
        self.question_text = Reading("Question", 16, 260, MEDIUM)
        self.reason_label = Words("", 12, tone="quiet")
        self.transcript_label = Words("", 18, lines=8, leading=2)
        for part in (self.task_label, self.words, self.report, self.question_text, self.reason_label, self.transcript_label):
            row(part)
        self.wave = Waveform(VoiceMeter())
        self.wave_hint = Words("", 12, tone="quiet", lines=1)
        row((self.wave, 1), self.wave_hint, spacing=16)
        self.answer_text = Reading("Answer", 14, 340)
        row(self.answer_text)

        self.step_list = StepList()
        self.last_step, self.now_step = StepRow("check", ""), StepRow("look", "")
        for part in (self.step_list, self.last_step, self.now_step):
            row(part)
        self.steps_toggle = QuietButton("", self._toggle_steps, "right")
        self.stop_hint = KeyHint()
        self.again = QuietButton("Run again", lambda: self.on_submit(self.task), "retry")
        self.clear_button = QuietButton("Clear", self._dismiss)
        row(self.steps_toggle, None, self.again, self.clear_button, self.stop_hint, left=PAD - QuietButton.OUTSET, right=PAD - QuietButton.OUTSET, spacing=0)
        self.stop_hint.setContentsMargins(0, 0, QuietButton.OUTSET, 0)

        self.field = CommandField(self._submit, self._field_changed, self._escape)
        self.listen = IconButton("mic", "Listen hands-free", self._field_button, 30)
        self.bar = CommandBar(self.field, self.listen)
        row(self.bar)
        self.queue_box = Well()
        self.queued_label = Words("", 14, MEDIUM, lines=2)
        self.change = QuietButton("Change", self._change_queued)
        self.queue_box.row.addWidget(Glyph("clock", 15))
        self.queue_box.row.addWidget(self.queued_label, 1)
        self.queue_box.row.addWidget(self.change)
        row(self.queue_box)
        self.notice_label = Words("", 12, tone="quiet")
        row(self.notice_label)

        self.ideas = QWidget()
        self._idea_column = QVBoxLayout(self.ideas)
        self._idea_column.setContentsMargins(0, 0, 0, 0)
        self._idea_column.setSpacing(0)
        self._ideas_shown: list[tuple[str, str]] = []
        row(self.ideas, left=PAD - 10, right=PAD - 10)

        self.mode_button = QuietButton("", self._show_modes, "choose", tone="ink", icon_last=True)
        self.mode_button.setToolTip("How much Skyfall does by itself")
        self.talk_hint = KeyHint()
        row(self.mode_button, None, self.talk_hint, left=PAD - QuietButton.OUTSET)

        self.deny = WordButton("Don’t allow", lambda: self.on_approval(False))
        self.allow = WordButton("Allow", lambda: self.on_approval(True), solid=True)
        row((self.deny, 1), (self.allow, 1))
        self.carry_on = WordButton("Carry on", self._carry_on, "play", solid=True)
        self.stop_paused = WordButton("Stop", lambda: self.on_stop(), "stop")
        self.try_again = WordButton("Try again", lambda: self.on_retry(), "retry", solid=True)
        self.open_log = WordButton("Open the log", lambda: self.on_open_log(), "log")
        row(self.carry_on, self.stop_paused, self.try_again, self.open_log, None)

        self.mode_menu = QMenu(self)
        group = QActionGroup(self.mode_menu)
        self._mode_items = {}
        for key, (name, about) in MODES.items():
            item = self.mode_menu.addAction(f"{name}\t{about}", lambda key=key: self.on_mode(key))
            item.setCheckable(True)
            group.addAction(item)
            self._mode_items[key] = item

    def _refresh(self) -> None:
        """Make the window match what it should show."""
        if self._busy:
            return
        self._busy = True
        phase, tone = self.phase, TONES.get(self.phase)
        working, paused, asking = phase == "working", phase == "paused", phase in ("approval", "guide")
        ended, hearing = phase in ("done", "stopped"), phase in ("listening", "transcribing")
        typing = phase in ("ready", "paused", "done", "stopped") or phase == "starting" and not self.queued
        guide, empty = phase == "guide", not self.field.toPlainText().strip()

        self.heading.setText({
            "ready": "Listening for you" if self.hands_free else "Skyfall", "listening": "Listening", "transcribing": "Writing it down",
            "working": "Stopping" if self.stopping else "Working", "paused": "Paused", "approval": "Needs your OK", "guide": "Your turn",
        }.get(phase, self.title))  # fmt: skip
        self.heading.restyle(13, MEDIUM if phase == "ready" else BOLD, tone or ("quiet" if phase == "ready" else "ink"))
        self.mark.tone = tone or "ink"

        self._show(self.stop_task, asking)
        self._show(self.copy, ended and self.answer)
        self._show(self.pause, working and not self.stopping)
        self._show(self.stop, working and not self.stopping)
        away = not (working or paused or asking or hearing)
        self._show(self.menu_button, away)
        self._show(self.shrink, away or working or paused)
        self._show(self.close_button, away)

        self._show(self.task_label, self.task and (working or paused or ended))
        self.task_label.setText(self.task)
        self.task_label.restyle(12 if ended else 15, REGULAR if ended else MEDIUM, "quiet" if ended else "ink")
        self.task_label.set_lines(6 if self.show_all_steps and working else 2)
        self._show(self.words, self.detail and (phase == "starting" or ended))
        self.words.setText(self.detail)
        self.words.restyle(14 if ended else 12, REGULAR, "ink" if ended else "quiet")
        self._show(self.report, self.detail and phase in ("setup", "failed"))
        self._show(self.question_text, asking)
        self._show(self.reason_label, asking and self.reason)
        self.reason_label.setText(self.reason)

        self._show(self.transcript_label, hearing)
        waiting_for_words = " " if phase == "transcribing" else "Say what you want done"
        self.transcript_label.setText(self.transcript or waiting_for_words)
        self.transcript_label.set_tone("ink" if self.transcript else "quiet")
        self._show(self.wave, hearing)
        self._show(self.wave_hint, hearing)
        self.wave.faint = phase == "transcribing"
        self.wave_hint.setText("One moment" if phase == "transcribing" else "Pause to send" if self.hands_free else "Let go to send")
        self._show(self.answer_text, ended and self.answer)

        finished = self.steps[:-1] if self.acting else self.steps
        self._show(self.step_list, self.show_all_steps and (finished and working or self.steps and ended))
        if not self.step_list.isHidden():
            self.step_list.show_steps(self.steps if ended else finished)
        self._show(self.last_step, working and finished and not self.show_all_steps)
        if finished:
            self.last_step.set("check", finished[-1][0], "quiet", False)
        self._show(self.now_step, working)
        if self.acting and self.steps:
            text, kind = self.steps[-1]
            self.now_step.set(kind, text, "ink", True)
        else:
            self.now_step.set("look", "Choosing the next step" if self.steps else "Looking at your screen", "ink", False)
        self._show_progress()
        self._show(self.steps_toggle, working or ended and self.summary)
        self.steps_toggle.setEnabled(bool(self.steps))
        self._show(self.stop_hint, working and self.stop_keys and not self.stopping)
        self.stop_hint.show_parts(self.stop_keys, "to stop")
        self._show(self.again, ended and self.task)
        self._show(self.clear_button, ended)

        self._show(self.bar, typing)
        self.field.setPlaceholderText({
            "ready": "What should I do?", "starting": "Type a task now, it starts when ready", "paused": "Do something differently?",
        }.get(phase, "Ask a follow-up, or something new"))  # fmt: skip
        self.field.history = self.recents
        self._show(self.listen, not empty or self.can_listen)
        if empty:
            self.listen.set("mic_on" if self.hands_free else "mic", "Stop listening hands-free" if self.hands_free else "Listen hands-free", False)
        else:
            self.listen.set("send", "Send", True)
        self._show(self.queue_box, phase == "starting" and self.queued)
        self.queued_label.setText(self.queued)
        self._show(self.notice_label, self.notice and (phase == "ready" or ended))
        self.notice_label.setText(self.notice)

        self._show(self.ideas, phase == "ready" and empty and self.field.hasFocus())
        if not self.ideas.isHidden():
            self._fill_ideas()
        self._show(self.mode_button, phase == "ready")
        self.mode_button.setText(MODES[self.mode][0])
        self.mode_button.setAccessibleName(f"Mode: {MODES[self.mode][0]}")
        self.mode_button.updateGeometry()
        self._mode_items[self.mode].setChecked(True)
        can_hold = self.can_listen and self.talk_keys and not self.hands_free
        self._show(self.talk_hint, phase == "ready" and (can_hold or self.hands_free))
        self.talk_hint.show_parts(*(("Hold", self.talk_keys, "to talk") if can_hold else ("Just say it",)))

        self._show(self.deny, asking)
        self._show(self.allow, asking)
        self.deny.setText("Skip" if guide else "Don’t allow")
        self.allow.setText("I did it" if guide else "Allow")
        self._show(self.carry_on, paused)
        self.carry_on.set_solid(empty)
        self._show(self.stop_paused, paused)
        self._show(self.try_again, phase in ("setup", "failed") and self.can_retry)
        self._show(self.open_log, phase == "failed")

        self._busy = False
        self.fit()
        self.update()

    @staticmethod
    def _show(part: QWidget, on) -> None:
        if part.isHidden() == bool(on):
            part.setVisible(bool(on))

    def _show_progress(self) -> None:
        """How many steps, and how long it has taken. What the user said in between is in the list too, but is not a step."""
        done = sum(kind != "said" for _, kind in self.steps)
        text = f"Step {max(done, 1)}  ·  {self.elapsed}" if self.phase == "working" else self.summary
        self.steps_toggle.icon_name = "down" if self.show_all_steps else "right"
        self.steps_toggle.setToolTip(self.speed if self.phase != "working" and self.speed else "Hide the steps" if self.show_all_steps else "Show every step")
        if text != self.steps_toggle.text():
            self.steps_toggle.setText(text)
            self.steps_toggle.updateGeometry()

    @property
    def elapsed(self) -> str:
        """How long the task has taken so far."""
        return duration(time.monotonic() - self._started_at)

    def _fill_ideas(self) -> None:
        """What was asked before, or what one could ask."""
        wanted = [("clock", task) for task in self.recents[:3]] or list(SUGGESTIONS)
        if wanted == self._ideas_shown:
            return
        self._ideas_shown = wanted
        swap_rows(self._idea_column, [IdeaRow(icon, text, lambda text=text: self.field.replace(text)) for icon, text in wanted])

    # -- looks

    def _apply_theme(self) -> None:
        self.setStyleSheet(look().sheet())
        self._menu.setStyleSheet(look().sheet())
        palette = self.field.palette()
        palette.setColor(palette.ColorRole.PlaceholderText, look()["quiet"])
        self.field.setPalette(palette)
        for part in (self.report, self.question_text, self.answer_text):
            part.redraw()
        for part in self.findChildren(QWidget):
            part.update()
        self._refresh()

    def _radius(self) -> int:
        if not self._transparent:
            return 0
        openness = min(max((self._size.width() - ORB) / (WIDTH - ORB), 0), 1)
        return round(ORB / 2 + (RADIUS - ORB / 2) * openness)

    def _box(self) -> QRectF:
        """The panel inside its window."""
        return QRectF(self._card(self._size).translated(-self._window_box.topLeft()))

    def paintEvent(self, event) -> None:
        box, radius = self._box(), self._radius()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._transparent and not box.adjusted(radius, 1, -radius, -1).contains(QRectF(event.rect())):
            self._draw_shadow(p, box, radius)
        p.setPen(Qt.PenStyle.NoPen)
        inside = box.adjusted(0.5, 0.5, -0.5, -0.5)
        paper = look()["paper"]
        p.setBrush(paper)
        if tone := TONES.get(self.phase):
            # The state's colour falls on the panel from where the mark is.
            wash = QRadialGradient(box.topLeft(), 260)
            for at in (0, 0.25, 0.5, 0.75, 1):  # fading fast at first, then slowly
                wash.setColorAt(at, _blend(paper, look()[f"{tone}_light"], 0.26 * (1 - at) ** 1.5))
            p.setBrush(wash)
        p.drawRoundedRect(inside, radius, radius)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(look()["edge"], 1))
        p.drawRoundedRect(inside, radius, radius)

    def _draw_shadow(self, p: QPainter, box: QRectF, radius: int) -> None:
        ratio, dark, corner = self.devicePixelRatioF(), look().dark, SHADOW + radius + 4
        out = box.adjusted(-SHADOW, -SHADOW, SHADOW, SHADOW)
        if out.width() < 2 * corner + 2 or out.height() < 2 * corner + 2:
            p.drawPixmap(out.topLeft(), _shadow(round(box.width()), round(box.height()), radius, ratio, dark))
            return
        # One small shadow, with its corners kept and its sides stretched, fits a panel of any size.
        side = 2 * corner + 2
        pixmap = _shadow(side - 2 * SHADOW, side - 2 * SHADOW, radius, ratio, dark)
        xs = ((out.left(), corner, 0), (out.left() + corner, out.width() - 2 * corner, corner), (out.right() - corner, corner, side - corner))
        ys = ((out.top(), corner, 0), (out.top() + corner, out.height() - 2 * corner, corner), (out.bottom() - corner, corner, side - corner))
        for i, (x, w, sx) in enumerate(xs):
            for j, (y, h, sy) in enumerate(ys):
                if i == j == 1:
                    continue  # under the panel
                source = QRectF(sx * ratio, sy * ratio, (2 if i == 1 else corner) * ratio, (2 if j == 1 else corner) * ratio)
                p.drawPixmap(QRectF(x, y, w, h), pixmap, source)

    # -- movement

    def _animate(self) -> bool:
        return self.isVisible() and not style.reduce_motion()

    def _tick(self) -> None:
        seconds = self._since.restart() / 1000
        if self.phase == "listening":
            self.meter.hear(self.loudness(), min(seconds, 0.1))
        if style.reduce_motion():
            self.motion.stop()
        else:
            self.motion.advance(seconds, self.meter.smooth)
        self.mark.update()
        if not self.wave.isHidden():
            self.wave.update()
        if self.phase == "working" and not self.acting and not style.reduce_motion():
            # The words breathe while there is nothing new to say, so it never looks stuck.
            self.now_step.words.fade(0.78 + 0.22 * math.cos(time.monotonic() * 2.6))
        if self.motion.resting and self.phase != "listening":
            self._frames.stop()

    def _set_moving(self) -> None:
        """Draw frames only while something moves and can be seen."""
        if self.isVisible() and (not self.motion.resting or self.phase == "listening"):
            if not self._frames.isActive():
                self._since.start()
                self._frames.start()
        else:
            self._frames.stop()
        self._seconds.start() if self.isVisible() and self.phase == "working" else self._seconds.stop()

    # -- size and place

    def fit(self) -> None:
        """Grow or shrink to what there is to show."""
        if self._busy:
            return
        if not self.tucked:
            inner = WIDTH - 2 * PAD
            for part in (self.report, self.question_text, self.answer_text, self.step_list):
                if not part.isHidden():
                    part.refit(inner)
            column = self._column.layout()
            _forget_sizes(column)
            tall = column.totalHeightForWidth(WIDTH) if column.hasHeightForWidth() else column.totalSizeHint().height()
            self._column.setGeometry(0, 0, WIDTH, tall)
            column.activate()
        goal = QSizeF(ORB, ORB) if self.tucked else QSizeF(WIDTH, self._column.height())
        if goal == self._goal and self._window_box.isValid():
            return
        self._goal = goal
        self._grow.stop()
        if self._animate() and self._transparent:
            # The window takes its largest size at once and the panel is drawn growing inside it, which is smooth on every system.
            self._set_window(self._card(self._size).united(self._card(goal)))
            self._grow.setStartValue(self._size)
            self._grow.setEndValue(goal)
            self._grow.start()
        else:
            self._grown()

    def _grown_to(self, size: QSizeF) -> None:
        self._size = QSizeF(size)
        self._arrange()

    def _grown(self) -> None:
        self._size = QSizeF(self._goal)
        self._set_window(self._card(self._size))
        self._arrange()

    def _set_window(self, card: QRect) -> None:
        self._window_box = card.adjusted(-self._margin, -self._margin, self._margin, self._margin)
        self._dragging = False  # this move is ours
        self.setGeometry(self._window_box)

    def _arrange(self) -> None:
        self._stage.setGeometry(self._box().toRect())
        # The mark goes along to the middle of the small button.
        closed = 1 - min(max((self._size.width() - ORB) / (WIDTH - ORB), 0), 1)
        side = round(24 + 6 * closed)
        self.mark.setGeometry(round(PAD + (13 - PAD) * closed), round(PAD + 1 + (12 - PAD) * closed), side, side)
        self.update()

    def _card(self, size: QSizeF) -> QRect:
        """The panel on the desktop, at a size."""
        corner, right, bottom = self._place
        w, h = round(size.width()), round(size.height())
        x, y = corner.x() - (w if right else 0), corner.y() - (h if bottom else 0)
        area = self._screen_at(corner, right, bottom).availableGeometry()
        # Never off the edge, however tall an answer is.
        x = max(min(x, area.right() + 1 - w - 8), area.left() + 8)
        y = max(min(y, area.bottom() + 1 - h - 8), area.top() + 8)
        return QRect(x, y, w, h)

    @staticmethod
    def _screen_at(corner: QPoint, right: bool, bottom: bool):
        inside = corner + QPoint(-4 if right else 4, -4 if bottom else 4)
        return QGuiApplication.screenAt(inside) or QGuiApplication.primaryScreen()

    def _restore_place(self) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        self._place = (QPoint(area.right() + 1 - 16, area.top() + 12), True, False)
        try:
            x, y, right, bottom = (int(n) for n in str(self._settings.value("panelPlace")).split())
        except (AttributeError, ValueError):
            return
        # A screen that has since been unplugged does not count.
        if QGuiApplication.screenAt(QPoint(x - 4 if right else x + 4, y - 4 if bottom else y + 4)):
            self._place = (QPoint(x, y), bool(right), bool(bottom))

    def _remember_place(self) -> None:
        if not self._dragging:
            return
        card = self._box().toRect().translated(self.pos())
        area = (QGuiApplication.screenAt(card.center()) or QGuiApplication.primaryScreen()).availableGeometry()
        right, bottom = card.center().x() > area.center().x(), card.center().y() > area.center().y() + area.height() * 0.12
        self._place = (QPoint(card.right() + 1 if right else card.left(), card.bottom() + 1 if bottom else card.top()), right, bottom)
        if self._settings:
            self._settings.setValue("panelPlace", f"{self._place[0].x()} {self._place[0].y()} {int(right)} {int(bottom)}")
        self._grown()  # back inside the screen, if part of it was dragged off
        self._dragging = True  # the user may only have stopped for a moment

    def tuck(self, away: bool) -> None:
        """Put the panel away as a small round button, or bring it back."""
        if away == self.tucked:
            return
        self.tucked = away
        self._column.setVisible(not away)
        self.setCursor(Qt.CursorShape.PointingHandCursor if away else Qt.CursorShape.ArrowCursor)
        self.setToolTip("Open Skyfall" if away else "")
        self.setAccessibleName("Open Skyfall" if away else "Skyfall")
        if not away:
            self._fade_in()
        self.fit()

    def _fade_in(self) -> None:
        self._appear.stop()
        if self._animate():
            self._effect.setEnabled(True)
            self._appear.start()
        else:
            self._effect.setEnabled(False)

    # -- the pointer. Any empty part of the window moves it. The system does the moving, so it also works where apps may not.

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_at = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event) -> None:
        if self._pressed_at is None:
            return
        if (event.globalPosition().toPoint() - self._pressed_at).manhattanLength() > 4 and self.windowHandle():
            self._pressed_at, self._dragging = None, True
            self.windowHandle().startSystemMove()

    def mouseReleaseEvent(self, event) -> None:
        clicked, self._pressed_at = self._pressed_at is not None, None
        if clicked and self.tucked:
            self.tuck(False)

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._dragging:
            self._moved.start()

    def keyPressEvent(self, event) -> None:
        if self.tucked and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.tuck(False)
        elif event.key() == Qt.Key.Key_Escape:
            self._escape()
        else:
            super().keyPressEvent(event)

    # -- showing and keyboard focus

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._set_moving()
        self.on_shown()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._frames.stop()
        self._seconds.stop()

    def hide_for_user(self) -> None:
        """The user closed the window. It stays away until something needs them."""
        self._hidden_by_user = True
        self.hide()

    def reveal(self) -> None:
        self._hidden_by_user = False
        self.tuck(False)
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

    # -- what it shows

    def _enter(self, phase: str) -> None:
        changed, self.phase, self._before_listening = phase != self.phase, phase, None
        self.motion.set(("acting" if self.acting else "thinking") if phase == "working" else ACTIVITIES.get(phase, "still"))
        if changed:
            if phase == "done":
                self.motion.flourish()
            self._fade_in()
        self._refresh()
        self._set_moving()
        if phase in TYPING:
            self._take_focus(True)
        if changed and phase in ANNOUNCED:
            words = ANNOUNCED[phase] + {"approval": f". {self.question}", "guide": f". {self.question}", "failed": f". {self.title}", "setup": f". {self.title}"}.get(phase, "")
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self, words))

    def show_starting(self, title: str = "Getting ready", detail: str = "") -> None:
        self.title, self.detail = title, detail
        self._enter("starting")

    def show_ready(self, notice: str = "") -> None:
        """Ready for a task. `notice`: one line under the field, about something that just changed."""
        self._enter("ready")
        self.note(notice)

    def note(self, text: str) -> None:
        """Say something in passing, without replacing an answer the user may still be reading."""
        self.notice = text
        self._quiet_down.stop()
        if text:  # long enough to read: about fifteen letters a second, and a moment to notice it
            self._quiet_down.start(4000 + 1000 * len(text) // 15)
        self._refresh()

    def show_problem(self, title: str, detail: str, setup: bool = False, can_retry: bool = True) -> None:
        """Something is wrong. `setup`: something the user has to do or install first."""
        self.title, self.detail, self.can_retry = title, detail, can_retry
        self.report.show_text(detail)
        self._enter("setup" if setup else "failed")
        self.reveal()

    def begin_task(self, text: str) -> None:
        self.task, self.steps, self.acting, self.stopping, self.show_all_steps = text, [], False, False, False
        self.answer = self.detail = self.notice = self.summary = self.speed = self.queued = ""
        self._started_at = time.monotonic()
        self._remember(text)
        self._enter("working")

    def add_step(self, text: str, kind: str = "") -> None:
        # The engine quotes what it types the way Python does.
        shown = re.sub(r"\b(type) (['\"])(.*)\2", r"\1 “\3”", text, flags=re.IGNORECASE)
        again, self.acting = self.acting, True
        self.steps.append((shown[:1].upper() + shown[1:], kind))
        if self.phase == "working":
            self.motion.set("acting")
            if again:
                self.motion.nudge()
        self._refresh()
        self._set_moving()

    def show_thinking(self) -> None:
        if self.acting:
            self.acting = False
            self._refresh()
        if self.phase == "working":
            self.motion.set("thinking")
            self._set_moving()

    def show_working(self) -> None:
        self._enter("working")

    def show_paused(self) -> None:
        self._enter("paused")

    def show_stopping(self) -> None:
        self.stopping = True
        self._enter("working")

    def ask(self, question: str, reason: str, guide: bool = False) -> None:
        # All of the question shows, however long: nobody should have to agree to something they cannot read.
        self.question, self.reason = question, reason
        self.question_text.show_text(question)
        self._enter("guide" if guide else "approval")
        self.reveal()  # it needs the user, even if they closed the window

    def begin_listening(self) -> None:
        """The user is speaking. What was showing comes back if it turns out to be nothing."""
        before = self._before_listening or (None if self.phase in ("listening", "transcribing") else self.phase)
        self.transcript = ""
        self.meter.clear()
        self.loudness()  # whatever was heard before this does not count
        self._enter("listening")
        self._before_listening = before

    def hearing(self, words: str) -> None:
        if self.phase == "listening":
            self.transcript = words
            self._refresh()

    def begin_transcribing(self) -> None:
        before = self._before_listening
        self._enter("transcribing")
        self._before_listening = before

    def end_listening(self) -> None:
        """Nothing was said, or it was not for Skyfall: back to what was showing."""
        if self.phase in ("listening", "transcribing"):
            self._enter(self._before_listening or "ready")

    def finish(self, title: str, answer: str = "", detail: str = "", summary: str = "", speed: str = "", stopped: bool = False) -> None:
        self.title, self.answer, self.detail, self.summary, self.speed = title, answer, detail, summary, speed
        self.acting = self.stopping = self.show_all_steps = False
        self.answer_text.show_text(answer, rich=True)
        self._enter("stopped" if stopped else "done")

    def set_listening(self, on: bool, available: bool = True) -> None:
        self.hands_free, self.can_listen = on, available
        self._refresh()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._refresh()

    def set_keys(self, stop: tuple[str, ...], talk: tuple[str, ...]) -> None:
        self.stop_keys, self.talk_keys = stop, talk
        self.stop.setToolTip(f"Stop ({' '.join(stop)})" if stop else "Stop")
        self._refresh()

    # -- earlier tasks

    def _remember(self, task: str) -> None:
        self.recents = [task, *(t for t in self.recents if t.casefold() != task.casefold())][:KEEP_RECENTS]
        if self._settings:
            self._settings.setValue("recentTasks", self.recents)

    def forget_recents(self) -> None:
        self.recents = []
        if self._settings:
            self._settings.remove("recentTasks")
        self._refresh()

    # -- what the buttons do

    def _submit(self) -> None:
        if text := self.field.toPlainText().strip():
            self.field.clear()
            self.on_submit(text)

    def _field_button(self) -> None:
        self._submit() if self.field.toPlainText().strip() else self.on_toggle_listening()

    def _field_changed(self) -> None:
        self._refresh()

    def _carry_on(self) -> None:
        self._submit() if self.field.toPlainText().strip() else self.on_resume()

    def _change_queued(self) -> None:
        text, self.queued = self.queued, ""
        self._refresh()
        self.field.replace(text)
        self.field.setFocus()

    def _dismiss(self) -> None:
        self.show_ready()

    def _escape(self) -> None:
        self.on_escape()
        if self.phase in ("done", "stopped"):
            self._dismiss()
        elif self.phase == "ready":
            self.field.clearFocus()

    def _toggle_steps(self) -> None:
        self.show_all_steps = not self.show_all_steps
        self._refresh()

    def _show_modes(self) -> None:
        self.mode_menu.popup(self.mode_button.mapToGlobal(QPoint(0, self.mode_button.height() + 4)))

    def _copy_answer(self) -> None:
        QGuiApplication.clipboard().setText(self.answer)
        self._uncopy.start()
        self.copy.set("check", "Copied")

    def _copy_shown(self) -> None:
        self.copy.set("copy", "Copy the answer")


def prepare_environment(environ: dict[str, str]) -> None:
    """Before Qt starts. On Wayland, only an X11 window may stay on top and choose its place."""
    if sys.platform.startswith("linux") and environ.get("WAYLAND_DISPLAY") and environ.get("DISPLAY"):
        environ.setdefault("QT_QPA_PLATFORM", "xcb")
