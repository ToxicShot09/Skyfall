"""The floating window and the marks."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

from skyfall_desktop.hud import HUD, WIDTH, answer_html, prepare_environment
from skyfall_desktop.overlay import Overlay


@pytest.fixture
def hud(qt):
    window = HUD(QMenu())
    window.show()
    yield window
    window.close()


def test_the_field_grows_with_its_text_and_enter_sends(hud):
    taken = []
    hud.on_submit = lambda text: bool(taken.append(text)) or True
    one_line, window = hud.field.height(), hud.height()
    hud.field.setPlainText("word " * 40)
    assert hud.field.height() > one_line and hud.height() > window and hud.width() == WIDTH
    hud.field.setPlainText("word " * 400)
    assert hud.field.height() < 8 * one_line
    hud.field.setPlainText("")
    QTest.keyClicks(hud.field, "first")
    QTest.keyClick(hud.field, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClicks(hud.field, "second")
    QTest.keyClick(hud.field, Qt.Key.Key_Return)
    assert taken == ["first\nsecond"] and hud.field.toPlainText() == "" and hud.field.height() == one_line


def test_it_gives_up_the_keyboard_during_a_task(hud):
    def takes_keys():
        return not hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus

    assert takes_keys()
    hud.set_mode("running")
    hud.release_focus()
    assert not takes_keys() and hud.isVisible()
    hud.set_mode("idle")
    assert takes_keys() and hud.isVisible()
    hud.hide_for_user()
    hud.release_focus()
    assert not hud.isVisible()


def test_everything_fits_inside_the_window(hud):
    hud.set_listening(False, True)
    hud.set_mode("approval")
    hud.set_status("Allow this? " + "A long description of a button " * 4, "Asking because " + "of a long reason " * 12)
    for widget in (hud.status, hud.detail, hud.deny, hud.allow, hud.stop):
        corner = widget.mapTo(hud, QPoint(widget.width(), widget.height()))
        assert corner.x() <= hud.width() and corner.y() <= hud.height()
        assert widget.height() >= widget.minimumSizeHint().height() - 1


def test_long_answers_scroll(hud):
    hud.show_answer("line\n" * 200, "Done", "1 step")
    assert hud.answer.height() <= 340 and hud.answer.verticalScrollBar().maximum() > 0
    hud.copy.click()
    assert QGuiApplication.clipboard().text().startswith("line") and hud.copy.text() == "Copied"


def test_answers_cannot_bring_their_own_markup():
    assert answer_html("**Done** <img src=x>\n2 * 3 ** 2") == "<b>Done</b> &lt;img src=x&gt;<br>2 * 3 ** 2"


def test_wayland_windows_go_through_x11_only_when_it_is_there(monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
    prepare_environment(env)
    assert env["QT_QPA_PLATFORM"] == "xcb"
    for other in ({"WAYLAND_DISPLAY": "wayland-0"}, {"DISPLAY": ":0"}):
        prepare_environment(other)
        assert "QT_QPA_PLATFORM" not in other


@pytest.mark.parametrize("composited", [True, False])
@pytest.mark.parametrize("at", [(0.5, 0.5), (0.0, 0.0), (1.0, 1.0)])
def test_marks_are_where_the_action_is(qt, composited, at):
    overlay = Overlay(composited)
    screen = QGuiApplication.primaryScreen().geometry()
    overlay.mark(at, "Click “OK”", None)
    spot = overlay.pos() + overlay._centre.toPoint()
    assert abs(spot.x() - at[0] * screen.width()) <= 1 and abs(spot.y() - at[1] * screen.height()) <= 1
    label = overlay._label.translated(overlay.pos())
    assert label.left() >= 0 and label.right() <= screen.width() and label.top() >= 0 and label.bottom() <= screen.height()
    assert overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert overlay.mask().isEmpty() is composited
    overlay.clear()
    assert not overlay.isVisible()


def test_marks_go_away_by_themselves(qt, until):
    overlay = Overlay()
    overlay.mark((0.2, 0.2), "", 0.05, outline=(0.1, 0.1, 0.2, 0.2), arrow_from=(0.9, 0.9))
    assert overlay.isVisible() and overlay._arrow is not None
    until(lambda: not overlay.isVisible())
