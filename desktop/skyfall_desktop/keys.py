"""Key names, and what each is called on Windows and on Linux."""

from __future__ import annotations

from dataclasses import dataclass

from skyfall_engine.platforms import WINDOWS


class UnknownKey(ValueError):
    def __init__(self, key: str):
        super().__init__(f"Unknown key “{key}”.")


@dataclass(frozen=True)
class Key:
    x_name: str  # X11 keysym name, as xdotool takes it
    keysym: int  # the same as a number, as the Wayland portal takes it
    vk: int  # Windows virtual key code
    extended: bool = False  # Windows: the key is in the block between the letters and the number pad


MODIFIERS = {
    "ctrl": Key("ctrl", 0xFFE3, 0x11),
    "alt": Key("alt", 0xFFE9, 0x12),
    "shift": Key("shift", 0xFFE1, 0x10),
    "win": Key("super", 0xFFEB, 0x5B, True),
}

KEYS = {
    "return": Key("Return", 0xFF0D, 0x0D),
    "tab": Key("Tab", 0xFF09, 0x09),
    "space": Key("space", 0x20, 0x20),
    "backspace": Key("BackSpace", 0xFF08, 0x08),
    "escape": Key("Escape", 0xFF1B, 0x1B),
    "delete": Key("Delete", 0xFFFF, 0x2E, True),
    "insert": Key("Insert", 0xFF63, 0x2D, True),
    "home": Key("Home", 0xFF50, 0x24, True),
    "end": Key("End", 0xFF57, 0x23, True),
    "pageup": Key("Page_Up", 0xFF55, 0x21, True),
    "pagedown": Key("Page_Down", 0xFF56, 0x22, True),
    "left": Key("Left", 0xFF51, 0x25, True),
    "up": Key("Up", 0xFF52, 0x26, True),
    "right": Key("Right", 0xFF53, 0x27, True),
    "down": Key("Down", 0xFF54, 0x28, True),
    "menu": Key("Menu", 0xFF67, 0x5D, True),
    "printscreen": Key("Print", 0xFF61, 0x2C, True),
    "plus": Key("plus", 0x2B, 0xBB),
    "minus": Key("minus", 0x2D, 0xBD),
    "=": Key("equal", 0x3D, 0xBB),
    ",": Key("comma", 0x2C, 0xBC),
    ".": Key("period", 0x2E, 0xBE),
    "/": Key("slash", 0x2F, 0xBF),
    ";": Key("semicolon", 0x3B, 0xBA),
    "'": Key("apostrophe", 0x27, 0xDE),
    "[": Key("bracketleft", 0x5B, 0xDB),
    "]": Key("bracketright", 0x5D, 0xDD),
    "\\": Key("backslash", 0x5C, 0xDC),
    "`": Key("grave", 0x60, 0xC0),
}
KEYS |= {f"f{n}": Key(f"F{n}", 0xFFBD + n, 0x6F + n) for n in range(1, 13)}
KEYS |= {c: Key(c, ord(c), ord(c.upper())) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}

_ALIASES = {
    "enter": "return", "esc": "escape", "del": "delete", "forwarddelete": "delete", "-": "minus", "equal": "=",
    "comma": ",", "period": ".", "slash": "/", "page_up": "pageup", "page_down": "pagedown", "pgup": "pageup",
    "pgdn": "pagedown", "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "apps": "menu", "contextmenu": "menu", "print": "printscreen",
}


def parse(combo: str) -> tuple[list[str], str]:
    """'ctrl+shift+n' -> (['ctrl', 'shift'], 'n'). A modifier on its own ('win') is the key."""
    # "ctrl++" means ctrl and the plus key.
    parts = [p for p in combo.lower().replace(" ", "").replace("++", "+plus").split("+") if p]
    mods: list[str] = []
    key = None
    for part in parts:
        if part in WINDOWS.modifiers:  # the same aliases on Linux
            if WINDOWS.modifiers[part] not in mods:
                mods.append(WINDOWS.modifiers[part])
            continue
        if key is not None:
            raise UnknownKey(combo)
        key = _ALIASES.get(part, part)
    if key is None:
        if not mods:
            raise UnknownKey(combo)
        key = mods.pop()
        return mods, key
    if key not in KEYS:
        raise UnknownKey(key)
    return mods, key


def lookup(name: str) -> Key:
    return MODIFIERS.get(name) or KEYS[name]


def char_keysym(ch: str) -> int:
    """The X keysym of a character: Latin-1 as is, anything else by its Unicode number."""
    code = ord(ch)
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x01000000 | code
