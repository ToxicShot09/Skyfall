"""Stand-ins for the operating system."""

from __future__ import annotations

from PIL import Image

from skyfall_desktop.platform.base import Desktop, KeyEvents, SetupNeeded


class FakeDesktop(Desktop):
    def __init__(self, problems=(), hides_windows=True):
        self.did: list[tuple] = []
        self.problems, self.hides_windows = list(problems), hides_windows
        self.events: KeyEvents | None = None
        self.image = Image.new("RGB", (1920, 1080), "#336699")
        self.front, self.target = "Notepad", None
        self.grabs = 0
        self.on_grab = lambda: None
        self.said: list[str] = []
        self.closed = False

    def start(self):
        if self.problems:
            raise SetupNeeded(*self.problems.pop(0))

    def close(self):
        self.closed = True

    def grab(self):
        self.grabs += 1
        self.on_grab()
        return self.image

    def hide_from_capture(self, window_id):
        return self.hides_windows

    def frontmost_app(self):
        return self.front

    def inspect(self, x, y):
        self.did.append(("inspect", round(x, 3), round(y, 3)))
        return self.target

    def pointer(self):
        return (0.1, 0.1)

    def listen_to_keys(self, events):
        self.events = events

    def speak(self, text):
        self.said.append(text)

    def move(self, x, y):
        self.did.append(("move", round(x, 3), round(y, 3)))

    def button(self, name, down):
        self.did.append(("button", name, down))

    def scroll(self, right, down):
        self.did.append(("scroll", right, down))

    def type_text(self, text):
        self.did.append(("type", text))

    def press(self, mods, key):
        self.did.append(("press", tuple(mods), key))

    def open_app(self, name):
        self.did.append(("open_app", name))

    def open_url(self, url):
        self.did.append(("open_url", url))


def visible_words(window) -> str:
    """All that can be read on a window, as a screen reader would go through it."""
    from PySide6.QtWidgets import QLabel, QPushButton, QTextEdit, QWidget

    parts = [w for w in window.findChildren(QWidget) if isinstance(w, (QLabel, QPushButton, QTextEdit)) and w.isVisible()]
    return " | ".join(filter(None, (w.toPlainText() if isinstance(w, QTextEdit) else w.text() or w.accessibleName() for w in parts)))


class FakeBus:
    """A D-Bus connection that packs every message for real, so a wrong signature fails the test."""

    unique_name = ":1.42"

    def __init__(self, answer):
        self._answer = answer  # (name, path, interface.method, arguments) -> (signature, values), or an exception
        self._filters = []
        self._serial = 0
        self.calls: list[tuple] = []

    def _through_the_wire(self, message):
        from jeepney import Parser

        self._serial += 1
        parser = Parser()
        parser.add_data(message.serialise(serial=self._serial))
        return parser.get_next_message()

    def send_and_get_reply(self, message, *, timeout=None):
        from jeepney import HeaderFields, new_method_return

        message = self._through_the_wire(message)
        fields = message.header.fields
        call = (fields[HeaderFields.destination], fields[HeaderFields.path], f"{fields[HeaderFields.interface]}.{fields[HeaderFields.member]}", message.body)
        if call[2] == "org.freedesktop.DBus.AddMatch":
            return self._through_the_wire(new_method_return(message))
        self.calls.append(call)
        answer = self._answer(*call)
        if isinstance(answer, Exception):
            raise answer
        signature, values = answer or ("", ())
        return self._through_the_wire(new_method_return(message, signature or None, values))

    def filter(self, rule, *, queue):
        from jeepney.io.common import FilterHandle, MessageFilters

        filters = MessageFilters()
        self._filters.append(filters)
        return FilterHandle(filters, rule, queue)

    def emit(self, path, interface, member, signature, values):
        from jeepney import DBusAddress, new_signal

        message = self._through_the_wire(new_signal(DBusAddress(path, interface=interface), member, signature, values))
        for filters in self._filters:
            for handle in filters.matches(message):
                handle.queue.put(message)
