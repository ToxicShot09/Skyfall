"""Linux accessibility (AT-SPI): which app is active, and what control is under a point."""

from __future__ import annotations

import os
import time

from skyfall_desktop.platform.base import Target
from skyfall_desktop.platform.dbus import FAILURES, Bus

_PREFIX = "org.a11y.atspi"
_REGISTRY, _ROOT, _NULL = "org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root", "/org/a11y/atspi/null"
_ACTIVE, _SHOWING = 1, 25  # bit numbers in an object's state
_SCREEN = 0  # coordinates count from the corner of the screen

# The names on the right are the ones the engine's safety check knows.
_ACTS = {
    "push button": "button", "button": "button", "toggle button": "button", "check box": "checkbox", "radio button": "button",
    "link": "link", "menu item": "menu item", "check menu item": "menu item", "radio menu item": "menu item",
    "page tab": "tab or option", "combo box": "menu item", "list item": "list item",
}  # fmt: skip
_TEXT = {"entry": "text field", "text": "text field", "spin button": "text field", "password text": "password field"}
_OTHER = {"label": "text", "static": "text", "paragraph": "text", "heading": "text", "image": "image", "icon": "image"}
_STOP_AT = {"frame", "window", "dialog", "document web", "application"}

Ref = tuple[str, str]  # an object's bus name and path


class Accessibility:
    # An app that has stopped responding must not hold up the task.
    BUDGET_S, CALL_S = 1.0, 0.25

    def __init__(self, bus: Bus | None = None):
        self._bus = bus or self._connect()
        self._pids: dict[str, int] = {}
        self._deadline = 0.0

    @staticmethod
    def _connect() -> Bus:
        session = Bus()
        where = ("org.a11y.Bus", "/org/a11y/bus")
        try:
            # Many apps describe their windows only once this is on.
            session.call(*where, "org.freedesktop.DBus.Properties", "Set", "ssv", "org.a11y.Status", "IsEnabled", ("b", True))
        except FAILURES:
            pass
        return Bus(session.call(*where, "org.a11y.Bus", "GetAddress")[0])

    def _call(self, ref: Ref, interface: str, method: str, signature: str | None = None, *args):
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("accessibility took too long")
        return self._bus.call(*ref, f"{_PREFIX}.{interface}", method, signature, *args, timeout=min(left, self.CALL_S))

    def _start(self) -> None:
        self._deadline = time.monotonic() + self.BUDGET_S

    def _children(self, ref: Ref) -> list[Ref]:
        return [tuple(r) for r in self._call(ref, "Accessible", "GetChildren")[0] if r[1] != _NULL]

    def _has_state(self, ref: Ref, bit: int) -> bool:
        states = self._call(ref, "Accessible", "GetState")[0]
        return len(states) > bit // 32 and bool(states[bit // 32] >> (bit % 32) & 1)

    def _name(self, ref: Ref) -> str:
        left = max(0.01, min(self._deadline - time.monotonic(), self.CALL_S))
        return self._bus.get(*ref, f"{_PREFIX}.Accessible", "Name", timeout=left) or ""

    def _pid(self, name: str) -> int:
        if name not in self._pids:
            self._pids[name] = self._bus.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixProcessID", "s", name, timeout=self.CALL_S)[0]
        return self._pids[name]

    def active_app(self) -> str | None:
        """The name of the app whose window has the keyboard, or None if no app says so."""
        self._start()
        try:
            for app in self._children((_REGISTRY, _ROOT)):
                try:
                    if self._pid(app[0]) == os.getpid():
                        continue
                    # GNOME's own shell counts as active whenever a menu or the overview is open.
                    if any(self._has_state(w, _ACTIVE) for w in self._children(app)) and (name := self._name(app)) != "gnome-shell":
                        return name or None
                except FAILURES:
                    if time.monotonic() >= self._deadline:
                        return None
        except FAILURES:
            pass
        return None

    def target_at(self, pid: int, px: int, py: int, left: int, top: int, width: int, height: int) -> Target | None:
        """The control at a pixel, in the windows of one process. The rest is the screen's own place and size."""
        self._start()
        try:
            for app in self._children((_REGISTRY, _ROOT)):
                if self._pid(app[0]) != pid:
                    continue
                for window in self._children(app):
                    if self._has_state(window, _SHOWING) and self._contains(window, px, py):
                        return self._describe(self._deepest(window, px, py), left, top, width, height)
        except FAILURES:
            pass
        return None

    def _extents(self, ref: Ref) -> tuple[int, int, int, int]:
        return tuple(self._call(ref, "Component", "GetExtents", "u", _SCREEN)[0])

    def _contains(self, ref: Ref, px: int, py: int) -> bool:
        x, y, w, h = self._extents(ref)
        return x <= px < x + w and y <= py < y + h

    def _deepest(self, ref: Ref, px: int, py: int) -> Ref:
        # Some toolkits answer with the innermost control straight away, others with the next one in.
        for _ in range(40):
            inner = tuple(self._call(ref, "Component", "GetAccessibleAtPoint", "iiu", px, py, _SCREEN)[0])
            if inner[1] == _NULL or inner == ref:
                break
            ref = inner
        return ref

    def _role(self, ref: Ref) -> str:
        return self._call(ref, "Accessible", "GetRoleName")[0]

    def _describe(self, hit: Ref, left: int, top: int, width: int, height: int) -> Target:
        chosen, role = hit, self._role(hit)
        # The hit is often a label or icon inside the real control: look a few levels up for it.
        element, its_role = hit, role
        for _ in range(3):
            if role in _ACTS or role in _TEXT or its_role in _STOP_AT:
                break
            element = tuple(self._bus.get(*element, f"{_PREFIX}.Accessible", "Parent", timeout=self.CALL_S))
            if element[1] == _NULL:
                break
            its_role = self._role(element)
            if its_role in _ACTS:
                chosen, role = element, its_role
        rect = None
        if role in _ACTS or role in _TEXT:  # a generic container would outline half the window
            x, y, w, h = self._extents(chosen)
            if w > 2 and h > 2:
                rect = ((x - left) / width, (y - top) / height, w / width, h / height)
        plain = _ACTS.get(role) or _TEXT.get(role) or _OTHER.get(role) or "area"
        return Target(plain, " ".join(self._name(chosen).split())[:80], rect)
