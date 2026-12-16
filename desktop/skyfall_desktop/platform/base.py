"""What the app needs from an operating system. One subclass per system.

Positions are fractions of the main screen (0.0 to 1.0, origin top-left), the same unit the
engine uses, so display scaling never matters outside these classes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image


class ActionFailed(Exception):
    """An action could not be done. The message is shown to the model and to the user."""


class SetupNeeded(Exception):
    """Skyfall cannot run until the user does something."""

    def __init__(self, title: str, detail: str):
        super().__init__(f"{title}. {detail}")
        self.title, self.detail = title, detail


@dataclass(frozen=True)
class Target:
    """The control under a point, as the system's accessibility service describes it."""

    role: str  # button | link | checkbox | menu item | text field | password field | ...
    label: str = ""
    rect: tuple[float, float, float, float] | None = None  # left, top, width, height


@dataclass(frozen=True)
class KeyEvents:
    """What the app wants to hear about from the keyboard, whichever app is in front."""

    stop: Callable[[], None]  # Esc twice, or the system's own stop shortcut
    escape: Callable[[], None]  # a single Esc
    talk: Callable[[bool], None]  # the talk key went down (True) or up (False)
    took_over: Callable[[], None] | None = None  # any input by the user; None when not wanted
    lost_access: Callable[[str], None] = lambda reason: None  # the system withdrew permission
    keys_changed: Callable[[], None] = lambda: None  # `stop_keys`, `talk_keys` or `open_keys` has a new value
    open: Callable[[], None] = lambda: None  # the shortcut that opens Skyfall, or puts it away


class Desktop:
    # The keys that stop a task, that are held to talk, and that open Skyfall, as they are named to the user.
    # Empty where this system has none.
    stop_keys: tuple[str, ...] = ("Esc", "Esc")
    talk_keys: tuple[str, ...] = ("right Ctrl",)
    open_keys: tuple[str, ...] = ("Ctrl", "Alt", "Space")
    # True when another program draws windows see-through, which the on-screen marks rely on.
    composited = True

    def start(self) -> None:
        """Ask for permissions and check what is installed. Raises SetupNeeded. May block on a system dialog."""

    def close(self) -> None: ...

    def grab(self) -> Image.Image:
        """The main screen as it is now, at any size."""
        raise NotImplementedError

    def hide_from_capture(self, window_id: int) -> bool:
        """Leave a window out of everything `grab` sees. False if this system cannot."""
        return False

    # -- input
    def move(self, x: float, y: float) -> None:
        raise NotImplementedError

    def button(self, name: str, down: bool) -> None:
        raise NotImplementedError

    def scroll(self, right: int, down: int) -> None:
        """Turn the wheel by a number of notches. Negative is left or up."""
        raise NotImplementedError

    def type_text(self, text: str) -> None:
        """Type plain characters. Never called with line breaks or tabs."""
        raise NotImplementedError

    def press(self, mods: list[str], key: str) -> None:
        raise NotImplementedError

    def pointer(self) -> tuple[float, float] | None:
        """Where the mouse pointer is, if this system tells."""
        return None

    # -- looking around
    def frontmost_app(self) -> str | None:
        return None

    def inspect(self, x: float, y: float) -> Target | None:
        return None

    # -- apps
    def open_app(self, name: str) -> None:
        raise NotImplementedError

    def open_url(self, url: str) -> None:
        raise NotImplementedError

    # -- the rest
    def before_taking_the_keyboard(self) -> None:
        """Called just before Skyfall's window asks for the keyboard, for systems that refuse a program in the background."""

    def listen_to_keys(self, events: KeyEvents) -> None:
        raise NotImplementedError

    def speak(self, text: str) -> None: ...

    def stop_speaking(self) -> None: ...

    def is_speaking(self) -> bool:
        return False
