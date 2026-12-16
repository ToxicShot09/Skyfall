"""The floating window and the marks."""

import math

import pytest
from fakes import visible_words
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QWidget

from skyfall_desktop import glyphs, style
from skyfall_desktop.controls import Words, answer_html
from skyfall_desktop.hud import HUD, SUGGESTIONS, duration, prepare_environment
from skyfall_desktop.mark import MarkMotion, VoiceMeter
from skyfall_desktop.overlay import Overlay
from skyfall_desktop.style import ORB, SHADOW, WIDTH

LONG = "Click the button that sends the quarterly forecast to everyone in the company. " * 6


@pytest.fixture
def make_hud(qt, tmp_path):
    windows = []

    def make(transparent=True):
        window = HUD(QMenu(), transparent, QSettings(str(tmp_path / "panel.ini"), QSettings.Format.IniFormat))
        window.set_keys(("Esc", "Esc"), ("right Ctrl",))
        window.show()
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.close()


@pytest.fixture
def hud(make_hud):
    window = make_hud()
    window.show_ready()
    return window


def test_the_field_grows_with_its_text_and_enter_sends(hud):
    taken = []
    hud.on_submit = taken.append
    one_line, window = hud.field.height(), hud.height()
    hud.field.setPlainText("word " * 40)
    assert hud.field.height() > one_line and hud.height() > window and hud.width() == WIDTH + 2 * SHADOW
    hud.field.setPlainText("word " * 400)
    assert hud.field.height() < 8 * one_line
    hud.field.setPlainText("")
    QTest.keyClicks(hud.field, "first")
    QTest.keyClick(hud.field, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClicks(hud.field, "second")
    QTest.keyClick(hud.field, Qt.Key.Key_Return)
    assert taken == ["first\nsecond"] and hud.field.toPlainText() == "" and hud.field.height() == one_line


def test_the_up_arrow_brings_back_earlier_tasks(hud):
    for task in ("one", "two", "One"):  # the same task counts once
        hud.begin_task(task)
    hud.show_ready()
    assert hud.recents == ["One", "two"]

    def after(*keys):
        for key in keys:
            QTest.keyClick(hud.field, key)
        return hud.field.toPlainText()

    up, down = Qt.Key.Key_Up, Qt.Key.Key_Down
    assert [after(up), after(up), after(up), after(down), after(down)] == ["One", "two", "two", "One", ""]
    hud.field.setPlainText("my own words")
    assert after(up) == "my own words"  # there the arrow moves the cursor
    assert after(Qt.Key.Key_Escape) == ""


def test_what_one_could_ask_shows_while_the_field_is_empty(hud, qt):
    hud.focus_input()
    qt.processEvents()
    if not hud.field.hasFocus():
        pytest.skip("this desktop did not give the window the keyboard")
    assert SUGGESTIONS[0][1] in visible_words(hud)
    hud.field.setPlainText("something")
    assert not hud.ideas.isVisible() and hud.listen.accessibleName() == "Send"
    hud.field.clear()
    hud.begin_task("count the files")
    hud.show_ready()
    hud.field.setFocus()
    assert "count the files" in visible_words(hud) and SUGGESTIONS[0][1] not in visible_words(hud)


def test_it_gives_up_the_keyboard_during_a_task(hud):
    def takes_keys():
        return not hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus

    assert takes_keys()
    hud.release_focus()
    hud.begin_task("count the files")
    assert not takes_keys() and hud.isVisible()
    hud.add_step("Press enter", "key")
    hud.ask("Click “Send”", "Asking because it may be hard to undo.")
    assert not takes_keys()
    hud.finish("Done", "Three.")
    assert takes_keys() and hud.isVisible()
    hud.hide_for_user()
    hud.release_focus()
    assert not hud.isVisible()


def states(hud):
    """Every state the panel can be in, one after the other."""
    hud.set_listening(False, True)
    yield "starting", hud.show_starting("Getting ready", "Loading the model into memory. " * 4)
    hud.queued = LONG
    yield "queued", hud.show_starting("Getting ready", "Loading")
    hud.queued = ""
    yield "ready", hud.show_ready("A line about something that just changed, and that is long enough to wrap onto two.")
    yield "listening", (hud.begin_listening(), hud.hearing(LONG))
    yield "transcribing", hud.begin_transcribing()
    yield "working", hud.begin_task(LONG)
    for n in range(12):
        hud.add_step(f"{n}: {LONG}", "click")
    yield "a step", None
    yield "thinking", hud.show_thinking()
    yield "all steps", hud.steps_toggle.click()
    yield "paused", hud.show_paused()
    yield "approval", hud.ask(LONG, "Asking because " + "of a long reason " * 12)
    yield "guide", hud.ask("Click “File”", "Do this step yourself.", guide=True)
    yield "done", hud.finish("Done", "**All of it.**\n\n" + LONG * 6, summary="12 steps  ·  1 min 2 s")
    yield "stopped", hud.finish("Stopped", detail="You said stop.", summary="1 step  ·  3 s", stopped=True)
    yield "setup", hud.show_problem("xdotool is not installed", "Install it:\nsudo apt install xdotool", setup=True)
    yield "failed", hud.show_problem("The engine stopped", LONG)


@pytest.mark.parametrize("transparent", [True, False])
def test_everything_fits_in_every_state(make_hud, qt, transparent):
    hud = make_hud(transparent)
    for name, _ in states(hud):
        qt.processEvents()
        card = hud._stage.rect()
        seen = [w for w in hud._column.findChildren(QWidget) if w.isVisible() and not hud.step_list.isAncestorOf(w)]
        assert seen and hud._stage.size().width() == WIDTH, name
        for widget in seen:
            box = widget.rect().translated(widget.mapTo(hud._stage, QPoint()))
            assert card.contains(box), (name, widget, box)
            if isinstance(widget, Words):
                assert widget.height() >= widget.heightForWidth(widget.width()), (name, widget.text())
        # Nothing on top of anything else, from the header down.
        rows = [hud._column.layout().itemAt(n) for n in range(hud._column.layout().count())]
        boxes = [row.geometry() for row in rows if not row.isEmpty()]
        assert all(a.bottom() < b.top() for a, b in zip(boxes, boxes[1:], strict=False)), name
        assert hud.height() == hud._column.height() + (2 * SHADOW if transparent else 0), name


def test_the_whole_question_can_be_read(hud):
    hud.ask(LONG, "Asking because it may be hard to undo.")
    assert hud.question_text.toPlainText() == LONG.strip() or hud.question_text.toPlainText() == LONG
    assert hud.question_text.height() >= hud.question_text.document().size().height() or hud.question_text.verticalScrollBar().maximum() > 0


def test_the_first_answer_is_as_tall_as_its_words(hud, qt):
    answer = "The cheapest is IndiGo 6E 1403 at 14,250 rupees. It leaves Mumbai at 02:15 and lands in Dubai at 04:05, with hand luggage only."
    heights = []
    for _ in range(2):
        hud.begin_task("find a flight")
        hud.finish("Done", answer)
        qt.processEvents()
        heights.append(hud.answer_text.height())
        assert heights[-1] >= hud.answer_text.document().size().height()
    assert heights[0] == heights[1]


def test_long_answers_scroll_and_can_be_copied(hud, qt):
    hud.finish("Done", "line\n" * 200)
    qt.processEvents()
    assert hud.answer_text.height() <= 340 and hud.answer_text.verticalScrollBar().maximum() > 0
    hud.copy.click()
    assert QGuiApplication.clipboard().text().startswith("line") and hud.copy.accessibleName() == "Copied"


def test_a_noise_brings_back_what_was_showing(hud):
    hud.finish("Done", "Three files.")
    hud.begin_listening()
    assert "Three files." not in visible_words(hud)
    hud.begin_transcribing()
    hud.end_listening()
    assert "Three files." in visible_words(hud)


def test_steps_are_counted_and_worded(hud):
    hud.begin_task("write it down")
    hud.add_step("click the field and type 'it\'s late' then Enter", "click")
    hud.add_step("do it faster", "said")
    assert hud.steps[0][0] == "Click the field and type “it's late” then Enter"
    assert "Step 1 " in visible_words(hud)  # what the user said is not a step
    assert duration(9.9) == "9 s" and duration(75) == "1 min 15 s"


def test_the_small_button(hud, qt):
    hud.begin_task("count the files")
    top_right = hud.geometry().topRight()
    QTest.mouseClick(hud.shrink, Qt.MouseButton.LeftButton)
    assert (hud.width(), hud.height()) == (ORB + 2 * SHADOW, ORB + 2 * SHADOW) and hud.geometry().topRight() == top_right
    QTest.mouseClick(hud, Qt.MouseButton.LeftButton, pos=hud.rect().center())
    assert not hud.tucked and hud.width() == WIDTH + 2 * SHADOW and hud.geometry().topRight() == top_right
    hud.tuck(True)
    hud.ask("Click “Send”", "")
    assert not hud.tucked  # an approval needs the user


def test_it_stays_where_the_user_put_it(make_hud):
    hud = make_hud()
    area = QGuiApplication.primaryScreen().availableGeometry()
    hud._dragging = True
    hud.move(area.left() + 40, area.bottom() - hud.height() - 40)
    hud._remember_place()
    bottom = hud.geometry().bottom()
    hud.finish("Done", "line\n" * 12)
    assert hud.geometry().left() == area.left() + 40 and hud.geometry().bottom() == bottom  # it grows upwards from there
    hud._dragging = True
    hud.move(area.left() - 300, hud.y())  # mostly off the screen
    hud._remember_place()
    assert hud.geometry().left() == area.left() + 8 - SHADOW
    hud.move(area.left() + 40, hud.y())
    hud._remember_place()
    again = make_hud()
    assert again.geometry().left() == area.left() + 40 and again.geometry().bottom() == bottom
    hud._settings.setValue("panelPlace", "99999 99999 1 0")  # on a screen that is gone
    assert QGuiApplication.primaryScreen().geometry().contains(make_hud().geometry().center())


def test_it_moves_to_its_new_size_and_then_rests(hud, until, monkeypatch):
    monkeypatch.setattr(style, "reduce_motion", lambda: False)
    before = hud._size.height()
    hud.finish("Done", "line\n" * 10)
    assert hud._size.height() == before and hud._goal.height() > before
    until(lambda: hud._size == hud._goal and hud.motion.resting)
    until(lambda: not hud._frames.isActive() and not hud._effect.isEnabled())  # nothing is drawn while nothing happens
    assert hud.height() == hud._goal.height() + 2 * SHADOW


def test_it_is_drawn_in_light_and_dark(hud, qt):
    looks = []
    for scheme in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
        QGuiApplication.styleHints().setColorScheme(scheme)
        qt.processEvents()
        if QGuiApplication.styleHints().colorScheme() != scheme:
            pytest.skip("this platform has one look only")
        picture = hud.grab().toImage()
        looks.append(picture.pixelColor(picture.width() // 2, picture.height() - round((SHADOW + 6) * picture.devicePixelRatio())).lightness())
    QGuiApplication.styleHints().unsetColorScheme()
    assert looks[0] > 200 and looks[1] < 60


def test_every_icon_can_be_drawn(qt):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter

    for name in glyphs._DRAWINGS:
        image = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        glyphs.draw(p, name, QRectF(0, 0, 32, 32), QColor("black"))
        p.end()
        assert any(image.pixelColor(x, y).alpha() for x in range(32) for y in range(32)), name


def test_the_mark_comes_back_to_the_logo():
    motion = MarkMotion()
    for activity in ("starting", "listening", "thinking", "acting", "waiting"):
        motion.set(activity)
        for _ in range(40):
            motion.advance(0.033, 0.5)
        assert not motion.resting and 0 < motion.twist < 90
    motion.set("still")
    motion.flourish()
    for _ in range(200):
        motion.advance(0.033, 0)
    assert motion.resting and (motion.twist, motion.turn, motion.scale) == (20, 0, 1)


def test_the_voice_meter_follows_loudness():
    meter = VoiceMeter()
    meter.hear(0.2, 0.05)
    loud = meter.history[-1]
    meter.hear(0.0, 0.05)
    assert loud > 0.9 and meter.history[-2:] == [loud, 0] and len(meter.history) == VoiceMeter.BARS
    assert 0 < meter.smooth < 1 and math.isfinite(meter.smooth)


def test_answers_cannot_bring_their_own_markup():
    page = answer_html("**Done** <img src=x>\n2 * 3 ** 2 and `<b>`")
    assert "<b>Done</b> &lt;img src=x&gt;<br>2 * 3 ** 2 and <code>&lt;b&gt;</code>" in page
    assert "<img" not in page


def test_answers_keep_their_lists_and_show_where_links_go(hud):
    hud.finish("Done", "# Flights\n\n1. *Air India*\n2) Emirates\n- none\n\n[your bank](http://example.com/x)\n\n```\na < b\n```")
    text = hud.answer_text.toPlainText()
    for part in ("Flights", "1.", "Air India", "2)", "Emirates", "•", "your bank (http://example.com/x)", "a < b"):
        assert part in text
    assert not any(mark in text for mark in ("#", "*", "`", "["))
    assert "<a " not in hud.answer_text.toHtml()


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
