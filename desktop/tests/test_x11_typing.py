"""Letters that are not on the keyboard, typed on X11. The X server here is a stand-in, so this runs on every system."""

from types import SimpleNamespace

import pytest

from skyfall_desktop.platform import x11

FIRST = 8


class Keyboard:
    """What Skyfall uses of an X server's keyboard: a row of letters for each key."""

    def __init__(self, letters: str, spare: int):
        self.rows = [(ord(c.lower()), ord(c.upper())) for c in letters] + [(0, 0)] * spare
        self.display = SimpleNamespace(info=SimpleNamespace(min_keycode=FIRST, max_keycode=FIRST + len(self.rows) - 1))
        self.changes = 0

    def get_keyboard_mapping(self, first, count):
        return self.rows[first - FIRST : first - FIRST + count]

    def change_keyboard_mapping(self, first, rows):
        self.rows[first - FIRST : first - FIRST + len(rows)] = rows
        self.changes += 1

    def sync(self):
        pass

    def has(self, text):
        present = {symbol for row in self.rows for symbol in row}
        return all(x11._keysym(c) in present for c in text)


@pytest.fixture
def type_on(monkeypatch):
    monkeypatch.setattr(x11.time, "sleep", lambda s: None)

    def make(keyboard):
        desktop = x11.X11Desktop()
        desktop._x = lambda: keyboard
        desktop._xdotool = lambda *args, stdin=None: typed.append((stdin, keyboard.has(stdin)))
        typed = []
        return desktop, typed

    return make


def test_letters_the_keyboard_lacks_have_a_key_before_typing_starts(type_on):
    keyboard = Keyboard("abcgr ", spare=6)
    desktop, typed = type_on(keyboard)
    desktop.type_text("ßa–ßÉ")
    assert typed == [("ßa–ßÉ", True)]
    assert keyboard.changes == 3  # one for each different letter
    desktop.type_text("–ß")  # they are still there
    assert keyboard.changes == 3


def test_an_ordinary_text_changes_nothing(type_on):
    keyboard = Keyboard("abcgr ", spare=6)
    desktop, _ = type_on(keyboard)
    desktop.type_text("Grab a crab")
    assert keyboard.changes == 0


def test_one_key_stays_free_and_old_letters_make_room(type_on):
    keyboard = Keyboard("a", spare=3)
    desktop, typed = type_on(keyboard)
    desktop.type_text("ßé")
    desktop.type_text("–é")  # ß gives its key up, é keeps its own
    assert typed == [("ßé", True), ("–é", True)]
    assert not keyboard.has("ß")
    assert keyboard.rows.count((0, 0)) == 1
    desktop.type_text("1234")  # more than fit: the rest is left to xdotool
    assert keyboard.rows.count((0, 0)) == 1


def test_the_keyboard_is_put_back_at_the_end(type_on):
    keyboard = Keyboard("abc", spare=4)
    before = list(keyboard.rows)
    desktop, _ = type_on(keyboard)
    desktop.type_text("ßé")
    desktop._take_keys_back()
    assert keyboard.rows == before
