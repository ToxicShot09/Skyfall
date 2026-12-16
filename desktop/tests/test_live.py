"""Real clicks, keys and screenshots on this computer. Takes over the mouse and keyboard for a few seconds.

Only with SKYFALL_LIVE_TESTS=1, on Windows or Linux with X11.
"""

import contextlib
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import LIVE

if not LIVE:
    pytest.skip("set SKYFALL_LIVE_TESTS=1 to run", allow_module_level=True)

from skyfall_desktop.actuator import Actuator  # noqa: E402
from skyfall_desktop.platform import current  # noqa: E402
from skyfall_desktop.platform.base import KeyEvents  # noqa: E402

GREEN = (0, 160, 96)


class Victim:
    def __init__(self, file):
        self.file = file

    def state(self):
        with contextlib.suppress(OSError, ValueError):
            return json.loads(self.file.read_text())
        return {}

    def until(self, condition, seconds=8):
        deadline = time.monotonic() + seconds
        while not condition(state := self.state()):
            assert time.monotonic() < deadline, f"it did not happen: {state}"
            time.sleep(0.05)
        return state

    def settled(self, key, still_for=0.5):
        """A value once it has stopped changing."""
        value, since = self.state().get(key), time.monotonic()
        while time.monotonic() - since < still_for:
            time.sleep(0.05)
            if (now := self.state().get(key)) != value:
                value, since = now, time.monotonic()
        return value


@pytest.fixture(scope="module")
def desktop(qt):
    desktop = current()
    desktop.start()
    yield desktop
    desktop.close()


@pytest.fixture
def victim(tmp_path, desktop):
    file = tmp_path / "state.json"
    process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("victim.py")), str(file)])
    victim = Victim(file)
    try:
        victim.until(lambda s: s, 30)
        time.sleep(0.7)  # drawn and in front
        yield victim
    finally:
        process.terminate()
        process.wait(10)


def near(colour, other, by=12):
    return all(abs(a - b) <= by for a, b in zip(colour, other, strict=True))


def pixel(desktop, at):
    image = desktop.grab().convert("RGB")
    return image.getpixel((int(at[0] * image.width), int(at[1] * image.height)))


def test_sees_the_window_where_it_is(desktop, victim):
    assert near(pixel(desktop, victim.state()["corner"]), GREEN)


def test_clicks_and_types(desktop, victim):
    actuator, state = Actuator(desktop), victim.state()
    x, y = state["button"]
    actuator.perform({"kind": "click", "x": x, "y": y})
    victim.until(lambda s: s["clicks"] == 1)
    where = desktop.pointer()
    assert where and abs(where[0] - x) < 0.005 and abs(where[1] - y) < 0.005

    text = "Grüße: 100% @home / {a}[b] \\ – ok?"
    x, y = state["field"]
    actuator.perform({"kind": "click", "x": x, "y": y, "text": text})
    victim.until(lambda s: s["text"] == text)
    actuator.perform({"kind": "key", "keys": "ctrl+a"})
    victim.until(lambda s: s["selected"] == text)
    actuator.perform({"kind": "key", "keys": "backspace"})
    victim.until(lambda s: s["text"] == "")


def test_scrolls(desktop, victim):
    x, y = victim.state()["page"]
    actuator = Actuator(desktop)
    actuator.perform({"kind": "scroll", "x": x, "y": y, "direction": "down", "amount": 5})
    victim.until(lambda s: s["scrolled"] > 0)
    down = victim.settled("scrolled")  # the notches arrive one by one
    actuator.perform({"kind": "scroll", "x": x, "y": y, "direction": "up", "amount": 2})
    victim.until(lambda s: 0 < s["scrolled"] < down)


def test_knows_the_app_in_front(desktop, victim):
    x, y = victim.state()["field"]
    Actuator(desktop).perform({"kind": "click", "x": x, "y": y})
    victim.until(lambda s: s["active"])
    assert desktop.frontmost_app()


def test_names_the_button(desktop, victim):
    x, y = victim.state()["button"]
    for _ in range(10):  # an app starts describing itself only once someone asks
        if (target := desktop.inspect(x, y)) and target.role == "button":
            break
        time.sleep(0.3)
    if target is None and sys.platform != "win32":
        pytest.skip("no accessibility service here")
    assert (target.role, target.label) == ("button", "Press me")
    left, top, width, height = target.rect
    assert left < x < left + width and top < y < top + height


def test_hears_escape_twice_from_any_app(desktop, victim):
    if sys.platform == "win32":
        pytest.skip("Windows marks these as made by a program, and they are ignored")
    seen = []
    desktop.listen_to_keys(KeyEvents(stop=lambda: seen.append("stop"), escape=lambda: seen.append("escape"), talk=lambda down: seen.append(down)))
    time.sleep(1)
    for _ in range(2):
        desktop.press([], "escape")
        time.sleep(0.1)
    time.sleep(0.5)
    assert seen == ["escape", "escape", "stop"]


def test_own_windows_stay_out_of_pictures(desktop, victim, qt, until):
    from PySide6.QtWidgets import QMenu

    from skyfall_desktop.hud import HUD

    hud = HUD(QMenu(), transparent=desktop.composited)
    hud.show()
    end = time.monotonic() + 0.7
    until(lambda: time.monotonic() > end)
    screen, box = qt.primaryScreen().geometry(), hud.frameGeometry()
    at = ((box.left() + 24 - screen.left()) / screen.width(), (box.center().y() - screen.top()) / screen.height())
    with_it = pixel(desktop, at)
    hidden = desktop.hide_from_capture(int(hud.winId()))
    end = time.monotonic() + 0.5
    until(lambda: time.monotonic() > end)
    if hidden:
        assert pixel(desktop, at) != with_it
    assert hidden is (sys.platform == "win32")
    hud.close()
