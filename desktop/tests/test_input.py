"""Key names, the Windows input structures, and the actuator."""

import ctypes
import sys

import pytest
from fakes import FakeDesktop

from skyfall_desktop import keys
from skyfall_desktop.actuator import Actuator
from skyfall_desktop.platform import win_input
from skyfall_desktop.platform.base import ActionFailed


@pytest.mark.parametrize(
    ("combo", "expected"),
    [
        ("ctrl+shift+n", (["ctrl", "shift"], "n")),
        ("Enter", ([], "return")),
        ("super", ([], "win")),
        ("win+r", (["win"], "r")),
        ("ctrl++", (["ctrl"], "plus")),
        ("ctrl+-", (["ctrl"], "minus")),
        ("Alt + F4", (["alt"], "f4")),
        ("control+control+a", (["ctrl"], "a")),
        ("page_down", ([], "pagedown")),
    ],
)
def test_key_combinations(combo, expected):
    assert keys.parse(combo) == expected


@pytest.mark.parametrize("combo", ["", "ctrl+banana", "a+b"])
def test_unknown_keys_are_refused(combo):
    with pytest.raises(keys.UnknownKey):
        keys.parse(combo)


def test_every_shortcut_the_engine_uses_exists():
    from skyfall_engine import platforms

    for profile in (platforms.WINDOWS, platforms.LINUX):
        for combo in [*profile.commands.values(), *profile.risky_keys, profile.launcher_keys]:
            keys.parse(combo)


def test_key_codes():
    assert (keys.lookup("f5").vk, keys.lookup("f5").keysym) == (0x74, 0xFFC2)
    assert (keys.lookup("a").vk, keys.lookup("a").keysym) == (0x41, 0x61)
    assert keys.char_keysym("é") == 0xE9
    assert keys.char_keysym("€") == 0x010020AC
    assert keys.char_keysym("😀") == 0x0101F600


def test_windows_input_structure_has_the_size_windows_expects():
    assert ctypes.sizeof(win_input.Input) == 40  # on every 64-bit Windows


def test_windows_text_is_sent_as_utf16_units():
    events = win_input.text("é😀")
    assert [(e.keyboard.scan, bool(e.keyboard.flags & 2)) for e in events] == [
        (0xE9, False), (0xE9, True), (0xD83D, False), (0xD83D, True), (0xDE00, False), (0xDE00, True),
    ]  # fmt: skip
    assert all(e.keyboard.flags & 4 and e.keyboard.vk == 0 for e in events)


def test_windows_pointer_lands_on_the_pixel_that_was_meant():
    # Windows turns 0..65535 back into a pixel like this.
    for size in (1366, 1920, 2560, 3840):
        for pixel in (0, 1, 2, size // 3, size // 2, size - 2, size - 1):
            event = win_input.move(pixel, pixel, size, size)
            assert event.mouse.dx * size // 65536 == pixel


def test_windows_wheel_direction():
    down = win_input.wheel(0, 3)
    assert ctypes.c_int32(down[0].mouse.data).value < 0  # towards the user is negative
    right = win_input.wheel(2, 0)
    assert ctypes.c_int32(right[0].mouse.data).value > 0


def act(action, **options):
    desktop = FakeDesktop()
    message = Actuator(desktop, sleep=lambda s: None, **options).perform(action)
    return message, desktop.did


def test_click_then_type_then_enter():
    message, did = act({"kind": "click", "x": 0.25, "y": 0.5, "text": "hello", "press_enter": True})
    assert message == "Clicked and typed."
    assert did == [("move", 0.25, 0.5), ("button", "left", True), ("button", "left", False), ("type", "hello"), ("press", (), "return")]


def test_double_and_right_click():
    assert act({"kind": "click", "x": 0, "y": 0, "count": 2})[1].count(("button", "left", True)) == 2
    assert ("button", "right", True) in act({"kind": "click", "x": 0, "y": 0, "button": "right"})[1]


def test_line_breaks_and_tabs_are_pressed_not_typed():
    _, did = act({"kind": "write", "text": "a\r\nb\tc"})
    assert did == [("type", "a"), ("press", (), "return"), ("type", "b"), ("press", (), "tab"), ("type", "c")]


def test_typing_stops_when_told():
    desktop = FakeDesktop()
    actuator = Actuator(desktop, is_aborted=lambda: len(desktop.did) >= 2, sleep=lambda s: None)
    actuator.perform({"kind": "write", "text": "x" * 200, "press_enter": True})
    assert desktop.did == [("type", "x" * 20)] * 2


def test_a_stopped_drag_lets_go_of_the_button():
    desktop = FakeDesktop()
    Actuator(desktop, is_aborted=lambda: len(desktop.did) > 4, sleep=lambda s: None).perform({"kind": "drag", "x": 0, "y": 0, "x2": 1, "y2": 1})
    assert desktop.did[-1] == ("button", "left", False)
    assert len(desktop.did) < 10


def test_scroll_directions():
    assert act({"kind": "scroll", "x": 0.5, "y": 0.5, "direction": "down", "amount": 3})[1][-1] == ("scroll", 0, 3)
    assert act({"kind": "scroll", "x": 0.5, "y": 0.5, "direction": "left", "amount": 99})[1][-1] == ("scroll", -10, 0)


def test_points_outside_the_screen_are_brought_back():
    assert act({"kind": "click", "x": -3, "y": 1.7})[1][0] == ("move", 0.0, 1.0)


@pytest.mark.parametrize(
    "action",
    [
        {"kind": "click", "x": 0.5},
        {"kind": "key", "keys": "hyper+q"},
        {"kind": "open_url", "text": "file:///etc/passwd"},
        {"kind": "open_url", "text": "javascript:alert(1)"},
        {"kind": "open_app", "text": "../evil"},
        {"kind": "open_app", "text": "C:\\evil.exe"},
        {"kind": "dance"},
        {},
    ],
)
def test_bad_actions_are_refused(action):
    desktop = FakeDesktop()
    with pytest.raises(ActionFailed):
        Actuator(desktop, sleep=lambda s: None).perform(action)
    assert desktop.did == []


def test_skyfalls_own_escape_is_told_apart_from_the_users():
    actuator = Actuator(FakeDesktop(), sleep=lambda s: None)
    assert not actuator.just_pressed_escape()
    actuator.perform({"kind": "write", "text": "hi"})
    assert actuator.just_acted() and not actuator.just_pressed_escape()
    actuator.perform({"kind": "key", "keys": "esc"})
    assert actuator.just_pressed_escape()


@pytest.mark.skipif(sys.platform == "darwin", reason="pynput is not used on a Mac")
def test_talk_keys_exist_in_pynput():
    # On Linux pynput cannot be imported without a display to connect to.
    keyboard = pytest.importorskip("pynput.keyboard", exc_type=ImportError)

    from skyfall_desktop.platform.hotkeys import TALK_KEYS

    assert all(hasattr(keyboard.Key, k) for k in TALK_KEYS)
