"""Carries out the engine's actions with real mouse and keyboard input."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from skyfall_desktop import keys
from skyfall_desktop.platform.base import ActionFailed, Desktop

TYPE_CHUNK = 20  # characters between two checks for "stop"


class Actuator:
    def __init__(
        self,
        desktop: Desktop,
        is_aborted: Callable[[], bool] = lambda: False,
        # Gets Skyfall's own window out from under a point for the length of a `with` block.
        make_way: Callable[[float, float], contextlib.AbstractContextManager] = lambda x, y: contextlib.nullcontext(),
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.desktop, self.is_aborted, self.make_way, self._sleep = desktop, is_aborted, make_way, sleep
        self._lock = threading.Lock()
        self._last_input = float("-inf")
        self._last_escape = float("-inf")

    def just_acted(self, within: float = 0.25) -> bool:
        """True right after Skyfall's own input, which some systems report back as if the user did it."""
        with self._lock:
            return time.monotonic() - self._last_input < within

    def just_pressed_escape(self, within: float = 0.4) -> bool:
        with self._lock:
            return time.monotonic() - self._last_escape < within

    def _did_input(self, escape: bool = False) -> None:
        with self._lock:
            self._last_input = time.monotonic()
            if escape:
                self._last_escape = self._last_input

    def perform(self, a: dict) -> str:
        """Do one action and say what was done. Raises ActionFailed."""
        match a.get("kind"):
            case "click":
                x, y = self._point(a, "x", "y")
                with self.make_way(x, y):
                    self.click(x, y, "right" if a.get("button") == "right" else "left", int(a.get("count", 1)))
                    if not a.get("text"):
                        return "Clicked."
                    self._sleep(0.18)  # let the field take focus
                if self.is_aborted():
                    return "Clicked. Typing was stopped by the user."
                self.type(a["text"], a.get("press_enter", False))
                return "Clicked and typed."
            case "write":
                if "text" not in a:
                    raise ActionFailed("The action is missing “text”.")
                self.type(a["text"], a.get("press_enter", False))
                return "Typed."
            case "key":
                self.press(a.get("keys") or "")
                return f"Pressed {a['keys']}."
            case "scroll":
                x, y = self._point(a, "x", "y")
                with self.make_way(x, y):
                    self.scroll(x, y, a.get("direction", "down"), int(a.get("amount", 3)))
                return "Scrolled."
            case "drag":
                start, end = self._point(a, "x", "y"), self._point(a, "x2", "y2")
                with self.make_way(*start), self.make_way(*end):
                    self.drag(start, end)
                return "Dragged."
            case "open_app":
                name = a.get("text") or ""
                if not name or "/" in name or "\\" in name:
                    raise ActionFailed("The action is missing an application name.")
                self.desktop.open_app(name)
                return f"Opened {name}."
            case "open_url":
                url = a.get("text") or ""
                if urlsplit(url).scheme.lower() not in ("http", "https"):
                    raise ActionFailed("The action is missing an http(s) address.")
                self.desktop.open_url(url)
                return f"Opened {url}."
            case "wait":
                self._sleep(min(max(float(a.get("seconds", 1)), 0), 5))
                return "Waited."
            case kind:
                raise ActionFailed(f"The action is missing a known kind (got {kind}).")

    @staticmethod
    def _point(a: dict, kx: str, ky: str) -> tuple[float, float]:
        for k in (kx, ky):
            if not isinstance(a.get(k), (int, float)):
                raise ActionFailed(f"The action is missing “{k}”.")
        return min(max(float(a[kx]), 0.0), 1.0), min(max(float(a[ky]), 0.0), 1.0)

    def _move(self, x: float, y: float) -> None:
        self._did_input()
        self.desktop.move(x, y)

    def _button(self, name: str, down: bool) -> None:
        self._did_input()
        self.desktop.button(name, down)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self._move(x, y)
        self._sleep(0.02)
        for _ in range(max(1, min(count, 3))):
            self._button(button, True)
            self._sleep(0.015)
            self._button(button, False)
            self._sleep(0.04)

    def drag(self, start: tuple[float, float], end: tuple[float, float], steps: int = 12) -> None:
        self._move(*start)
        self._sleep(0.03)
        self._button("left", True)
        try:
            self._sleep(0.06)
            for i in range(1, steps + 1):
                if self.is_aborted():
                    break
                t = i / steps
                self._move(start[0] + (end[0] - start[0]) * t, start[1] + (end[1] - start[1]) * t)
                self._sleep(0.012)
        finally:
            self._button("left", False)  # never leave the button held down

    def scroll(self, x: float, y: float, direction: str, amount: int) -> None:
        self._move(x, y)
        self._sleep(0.02)
        n = max(1, min(amount, 10))
        right, down = {"up": (0, -n), "down": (0, n), "left": (-n, 0), "right": (n, 0)}.get(direction, (0, n))
        self._did_input()
        self.desktop.scroll(right, down)

    def press(self, combo: str) -> None:
        try:
            mods, key = keys.parse(combo)
        except keys.UnknownKey as e:
            raise ActionFailed(str(e)) from None
        self._did_input(escape=key == "escape")
        self.desktop.press(mods, key)

    def type(self, text: str, press_enter: bool = False) -> None:
        # Line breaks and tabs go as real key presses; apps often ignore them inside typed text.
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        run = ""
        for ch in text + "\0":
            if ch not in "\n\t\0":
                run += ch
                continue
            for i in range(0, len(run), TYPE_CHUNK):
                if self.is_aborted():
                    return
                self._did_input()
                self.desktop.type_text(run[i : i + TYPE_CHUNK])
                self._sleep(0.008)
            run = ""
            if ch != "\0":
                self.press("return" if ch == "\n" else "tab")
        if press_enter and not self.is_aborted():
            self.press("return")
