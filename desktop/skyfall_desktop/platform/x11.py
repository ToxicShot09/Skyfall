"""Linux with X11 (also called Xorg)."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable

from PIL import Image

from skyfall_desktop import keys
from skyfall_desktop.apps import match_app
from skyfall_desktop.platform import linux_common
from skyfall_desktop.platform.base import ActionFailed, Desktop, KeyEvents, SetupNeeded, Target
from skyfall_desktop.platform.hotkeys import PynputKeys, talk_keys

_BUTTONS = {"left": 1, "middle": 2, "right": 3}
KEYMAP_SETTLE_S = 0.15  # apps read the keyboard again after it changes, each in its own time


def _keysym(char: str) -> int:
    """The X server's number for a letter."""
    code = ord(char)
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x01000000 | code


class X11Desktop(Desktop):
    talk_keys = talk_keys()

    def __init__(self):
        self._local = threading.local()  # connections to the X server are used by one thread each
        self._speech = linux_common.Speech()
        self._keys: PynputKeys | None = None
        self._lent: dict[int, int] = {}  # spare key -> the letter it was given, oldest first
        self._accessibility = None
        self._accessibility_tried = False
        # X11 does not mark input made by a program. The app fills this in from its Actuator.
        self.is_own_input: Callable[[bool], bool] = lambda key_is_escape: False

    def start(self) -> None:
        if not shutil.which("xdotool"):
            raise SetupNeeded("xdotool is not installed", linux_common.missing_packages({"xdotool": "xdotool"}))
        try:
            display = self._x()
        except Exception as e:
            raise SetupNeeded("Could not reach the X server", str(e)) from None
        self.composited = bool(display.get_selection_owner(display.intern_atom("_NET_WM_CM_S0")))

    def close(self) -> None:
        if self._keys:
            self._keys.stop()
        self._take_keys_back()
        self._speech.stop()

    # -- talking to the X server

    def _x(self):
        if not hasattr(self._local, "display"):
            from Xlib import display

            self._local.display = display.Display()
        return self._local.display

    def _property(self, window, name: str):
        """A window property's value, or None. Windows can vanish at any moment."""
        from Xlib import X, error

        try:
            found = window.get_full_property(self._x().intern_atom(name), X.AnyPropertyType)
        except (error.XError, error.ConnectionClosedError):
            return None
        return found.value if found else None

    def _window(self, window_id: int):
        return self._x().create_resource_object("window", window_id)

    def _root(self):
        return self._x().screen().root

    def _area(self) -> tuple[int, int, int, int]:
        """Left, top, width and height of the main monitor, in pixels."""
        monitor = self._mss().primary_monitor
        return monitor["left"], monitor["top"], monitor["width"], monitor["height"]

    def _mss(self):
        import mss

        size = self._root().get_geometry()
        size = (size.width, size.height)
        if getattr(self._local, "mss_size", None) != size:  # first use, or the monitors changed
            self._local.mss, self._local.mss_size = mss.MSS(), size
        return self._local.mss

    def _pixel(self, x: float, y: float) -> tuple[int, int]:
        left, top, w, h = self._area()
        return left + min(int(x * w), w - 1), top + min(int(y * h), h - 1)

    def grab(self) -> Image.Image:
        camera = self._mss()
        shot = camera.grab(camera.primary_monitor)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    # -- input

    @staticmethod
    def _xdotool(*args: str, stdin: str | None = None) -> None:
        try:
            # With no text to type, its input must not be Skyfall's own.
            source = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
            done = subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=15, **source)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ActionFailed(f"xdotool did not work: {e}") from None
        if done.returncode != 0:
            raise ActionFailed(f"xdotool did not work: {done.stderr.strip()[:200]}")

    def move(self, x: float, y: float) -> None:
        px, py = self._pixel(x, y)
        self._xdotool("mousemove", str(px), str(py))

    def button(self, name: str, down: bool) -> None:
        self._xdotool("mousedown" if down else "mouseup", str(_BUTTONS[name]))

    def scroll(self, right: int, down: int) -> None:
        for notches, forward, back in ((down, 5, 4), (right, 7, 6)):
            if notches:
                self._xdotool("click", "--repeat", str(abs(notches)), "--delay", "15", str(forward if notches > 0 else back))

    def type_text(self, text: str) -> None:
        self._lend_keys(text)
        # Through standard input, so the text does not show in the list of running programs.
        self._xdotool("type", "--delay", "8", "--file", "-", stdin=text)

    def _lend_keys(self, text: str) -> None:
        """Give the letters of `text` that this keyboard does not have a spare key each, and leave them there.

        xdotool does the same for one letter at a time, but takes the key back at once. An app that looks
        the key up a moment later finds nothing, and the letter is lost.
        """
        x = self._x()
        first = x.display.info.min_keycode
        rows = x.get_keyboard_mapping(first, x.display.info.max_keycode - first + 1)
        present = {symbol for row in rows for symbol in row}
        missing = [symbol for symbol in dict.fromkeys(map(_keysym, text)) if symbol not in present]
        if not missing:
            return
        # The last free key stays free: xdotool needs one for whatever does not fit here.
        free = [first + n for n, row in enumerate(rows) if not any(row)][:-1]
        wanted = set(map(_keysym, text))
        free += [key for key, symbol in self._lent.items() if symbol not in wanted and key not in free]
        for symbol, key in zip(missing, free, strict=False):
            x.change_keyboard_mapping(key, [(symbol, symbol)])
            self._lent.pop(key, None)
            self._lent[key] = symbol
        x.sync()
        time.sleep(KEYMAP_SETTLE_S)

    def _take_keys_back(self) -> None:
        lent, self._lent = self._lent, {}
        if not lent:
            return
        try:
            x = self._x()
            for key, symbol in lent.items():
                if symbol in x.get_keyboard_mapping(key, 1)[0]:  # still ours
                    x.change_keyboard_mapping(key, [(0, 0)])
            x.sync()
        except Exception as e:  # the session is ending
            print(f"spare keys not taken back: {type(e).__name__}: {e}", flush=True)

    def press(self, mods: list[str], key: str) -> None:
        self._xdotool("key", "+".join([*(keys.MODIFIERS[m].x_name for m in mods), keys.lookup(key).x_name]))

    def pointer(self) -> tuple[float, float] | None:
        at = self._root().query_pointer()
        left, top, w, h = self._area()
        x, y = (at.root_x - left) / w, (at.root_y - top) / h
        return (x, y) if 0 <= x < 1 and 0 <= y < 1 else None

    # -- looking around

    def _app_name(self, window) -> str | None:
        raw = self._property(window, "WM_CLASS")
        if not raw:
            return None
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        return next((part for part in reversed(text.split("\0")) if part), None)

    def frontmost_app(self) -> str | None:
        active = self._property(self._root(), "_NET_ACTIVE_WINDOW")
        if not active or not active[0]:
            return None
        window = self._window(active[0])
        return None if self._pid(window) == os.getpid() else self._app_name(window)

    def _pid(self, window) -> int | None:
        pid = self._property(window, "_NET_WM_PID")
        return pid[0] if pid else None

    def _window_at(self, px: int, py: int):
        """The app window that shows at a pixel, looking from the top one down."""
        from Xlib import X, error

        for window_id in reversed(self._property(self._root(), "_NET_CLIENT_LIST_STACKING") or []):
            window = self._window(window_id)
            try:
                if window.get_attributes().map_state != X.IsViewable or self._pid(window) == os.getpid():
                    continue
                size, corner = window.get_geometry(), self._root().translate_coords(window, 0, 0)
            except error.XError:
                continue
            if corner.x <= px < corner.x + size.width and corner.y <= py < corner.y + size.height:
                return window
        return None

    def inspect(self, x: float, y: float) -> Target | None:
        if not self._accessibility_tried:
            self._accessibility_tried = True
            try:
                from skyfall_desktop.platform.atspi import Accessibility

                self._accessibility = Accessibility()
            except Exception as e:  # not installed, or turned off
                print(f"no accessibility service: {type(e).__name__}: {e}", flush=True)
        px, py = self._pixel(x, y)
        window = self._window_at(px, py) if self._accessibility else None
        pid = self._pid(window) if window is not None else None
        return self._accessibility.target_at(pid, px, py, *self._area()) if pid else None

    # -- apps

    def open_app(self, name: str) -> None:
        names = {w: self._app_name(self._window(w)) or "" for w in self._property(self._root(), "_NET_CLIENT_LIST") or []}
        window_id = match_app(name, {w: n for w, n in names.items() if n})
        if window_id is not None and self._pid(self._window(window_id)) != os.getpid():
            self._xdotool("windowactivate", str(window_id))
            return
        linux_common.open_app(name)

    def open_url(self, url: str) -> None:
        linux_common.open_url(url)

    # -- the rest

    def listen_to_keys(self, events: KeyEvents) -> None:
        self._keys = PynputKeys(events, is_mine=lambda key_is_escape: self.is_own_input(key_is_escape))
        self._keys.start()

    def speak(self, text: str) -> None:
        self._speech.speak(text)

    def stop_speaking(self) -> None:
        self._speech.stop()

    def is_speaking(self) -> bool:
        return self._speech.is_speaking()
