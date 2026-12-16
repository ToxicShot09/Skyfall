"""Keys the user presses in any app, on Windows and on X11, through pynput."""

from __future__ import annotations

import os
import time

from skyfall_desktop.platform.base import KeyEvents

DOUBLE_PRESS_S = 0.5
MOVE_WINDOW_S, MOVE_PIXELS = 0.3, 60  # a deliberate movement, not a bumped desk
TALK_KEYS = ("ctrl_r", "alt_r", "menu", "f8", "f9", "f10")


def talk_key() -> str:
    """pynput's name for the talk key. Many newer laptops have no right Ctrl, so it can be changed."""
    chosen = os.environ.get("SKYFALL_TALK_KEY", "").lower()
    return chosen if chosen in TALK_KEYS else "ctrl_r"


def talk_keys() -> tuple[str, ...]:
    """The talk key as it is named to the user."""
    return ({"ctrl_r": "right Ctrl", "alt_r": "right Alt", "menu": "Menu"}.get(talk_key(), talk_key().upper()),)


class KeyWatcher:
    """Turns raw key events into the app's signals.

    `mine` marks Skyfall's own input. It never presses the talk key, so that one always counts.
    """

    def __init__(self, events: KeyEvents, escape, talk, opens=(None, ()), clock=time.monotonic):
        """`opens`: the key that opens Skyfall, and the sets of keys of which one each must be held with it."""
        self._events, self._escape, self._talk, self._clock = events, escape, talk, clock
        self._open_key, self._open_with = opens
        self._held: set = set()
        self._last_escape = float("-inf")
        self._move_started, self._moved, self._last_xy = float("-inf"), 0.0, None

    def pressed(self, key, mine: bool) -> None:
        if mine and key != self._talk:
            return
        repeat = key in self._held  # a key that is held down keeps reporting presses
        self._held.add(key)
        if repeat:
            return
        if key == self._escape:
            self._events.escape()
            now = self._clock()
            if now - self._last_escape < DOUBLE_PRESS_S:
                self._events.stop()
            self._last_escape = now
        elif key == self._talk:
            self._events.talk(True)
        elif key == self._open_key and all(self._held & either for either in self._open_with):
            self._events.open()
        elif self._events.took_over:
            self._events.took_over()

    def released(self, key, mine: bool) -> None:
        if mine and key != self._talk:
            return
        self._held.discard(key)
        if key == self._talk:
            self._events.talk(False)

    def clicked(self, mine: bool) -> None:
        if not mine and self._events.took_over:
            self._events.took_over()

    def moved(self, x: float, y: float, mine: bool) -> None:
        last, self._last_xy = self._last_xy, (x, y)
        if mine or last is None or not self._events.took_over:
            return
        now = self._clock()
        if now - self._move_started > MOVE_WINDOW_S:
            self._move_started, self._moved = now, 0.0
        self._moved += abs(x - last[0]) + abs(y - last[1])
        if self._moved >= MOVE_PIXELS:
            self._moved = 0.0
            self._events.took_over()


class PynputKeys:
    def __init__(self, events: KeyEvents, is_mine=lambda key_is_escape: False):
        """`is_mine` fills in where the system does not mark input made by a program (X11)."""
        from pynput import keyboard, mouse

        key = keyboard.Key
        opens = (key.space, ({key.ctrl, key.ctrl_l}, {key.alt, key.alt_l}))
        watch = KeyWatcher(events, escape=key.esc, talk=getattr(key, talk_key()), opens=opens)

        def mine(injected: bool, k=None) -> bool:
            return injected or is_mine(k == key.esc)

        self._listeners = [
            keyboard.Listener(
                on_press=lambda k, injected: watch.pressed(k, mine(injected, k)),
                on_release=lambda k, injected: watch.released(k, injected),
            )
        ]
        if events.took_over:
            self._listeners.append(
                mouse.Listener(
                    on_move=lambda x, y, injected: watch.moved(x, y, mine(injected)),
                    on_click=lambda x, y, b, pressed, injected: watch.clicked(mine(injected)) if pressed else None,
                    on_scroll=lambda x, y, dx, dy, injected: watch.clicked(mine(injected)),
                )
            )

    def start(self) -> None:
        for listener in self._listeners:
            listener.start()

    def stop(self) -> None:
        for listener in self._listeners:
            listener.stop()
