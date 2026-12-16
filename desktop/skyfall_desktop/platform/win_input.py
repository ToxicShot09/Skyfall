"""The records Windows' SendInput takes. Pure data, so they can be checked on any system."""

from __future__ import annotations

import ctypes
import struct

# Fixed-width types rather than ctypes.wintypes, whose sizes are only right on Windows.
_U16, _U32, _I32, _PTR = ctypes.c_uint16, ctypes.c_uint32, ctypes.c_int32, ctypes.c_size_t

KEYUP, EXTENDED, UNICODE = 0x0002, 0x0001, 0x0004
MOVE, ABSOLUTE, WHEEL, HWHEEL = 0x0001, 0x8000, 0x0800, 0x1000
_BUTTONS = {("left", True): 0x0002, ("left", False): 0x0004, ("right", True): 0x0008, ("right", False): 0x0010}
NOTCH = 120


class KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", _U16), ("scan", _U16), ("flags", _U32), ("time", _U32), ("extra", _PTR)]


class MouseInput(ctypes.Structure):
    _fields_ = [("dx", _I32), ("dy", _I32), ("data", _U32), ("flags", _U32), ("time", _U32), ("extra", _PTR)]


class _Either(ctypes.Union):
    _fields_ = [("mouse", MouseInput), ("keyboard", KeyboardInput)]


class Input(ctypes.Structure):
    _anonymous_ = ("either",)
    _fields_ = [("type", _U32), ("either", _Either)]


def _mouse(**fields) -> Input:
    return Input(type=0, mouse=MouseInput(**fields))


def key(vk: int, down: bool, scan: int = 0, extended: bool = False) -> Input:
    flags = (0 if down else KEYUP) | (EXTENDED if extended else 0)
    return Input(type=1, keyboard=KeyboardInput(vk=vk, scan=scan, flags=flags))


def text(chars: str) -> list[Input]:
    """Type characters by value, whatever the keyboard layout or Caps Lock. One pair per UTF-16 unit."""
    data = chars.encode("utf-16-le")
    out = []
    for unit in struct.unpack(f"<{len(data) // 2}H", data):
        for flags in (UNICODE, UNICODE | KEYUP):
            out.append(Input(type=1, keyboard=KeyboardInput(vk=0, scan=unit, flags=flags)))
    return out


def move(px: int, py: int, width: int, height: int) -> Input:
    """Put the pointer on one exact pixel of the main screen.

    Windows takes a 0..65535 position and converts it back, rounding down. Adding one after
    our own rounding lands it inside the intended pixel.
    """
    return _mouse(dx=px * 65536 // width + 1, dy=py * 65536 // height + 1, flags=MOVE | ABSOLUTE)


def button(name: str, down: bool) -> Input:
    return _mouse(flags=_BUTTONS[name, down])


def wheel(right: int, down: int) -> list[Input]:
    out = []
    if down:
        out.append(_mouse(data=(-down * NOTCH) & 0xFFFFFFFF, flags=WHEEL))  # positive is up
    if right:
        out.append(_mouse(data=(right * NOTCH) & 0xFFFFFFFF, flags=HWHEEL))
    return out


def nothing() -> Input:
    """A mouse event that does nothing. Windows only lets the program that made the last input change windows."""
    return _mouse(flags=MOVE)
