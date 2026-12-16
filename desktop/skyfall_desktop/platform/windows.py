"""Windows 10 (2004 or later) and Windows 11."""

from __future__ import annotations

import contextlib
import ctypes
import functools
import json
import os
import subprocess
import threading
from ctypes import wintypes
from pathlib import Path

from PIL import Image

from skyfall_desktop import keys
from skyfall_desktop.apps import match_app
from skyfall_desktop.platform import win_input
from skyfall_desktop.platform.base import ActionFailed, Desktop, KeyEvents, Target
from skyfall_desktop.platform.hotkeys import PynputKeys, talk_keys

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
version = ctypes.WinDLL("version", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

# Handles are pointers; without these, ctypes cuts them to 32 bits.
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
    getattr(user32, name).argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
version.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]

_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]

WDA_EXCLUDEFROMCAPTURE = 0x11
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _title(hwnd) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buffer, 256)
    return buffer.value


def _program(pid: int) -> str | None:
    """Full path of a process's program file."""
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buffer, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return buffer.value if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else None
    finally:
        kernel32.CloseHandle(handle)


@functools.lru_cache(maxsize=256)
def _description(path: str) -> str:
    """The name a program gives itself ("Google Chrome"), or its file name."""
    fallback = Path(path).stem
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return fallback
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, data):
        return fallback
    value, length = ctypes.c_void_p(), wintypes.UINT()
    if not version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(value), ctypes.byref(length)) or length.value < 4:
        return fallback
    language, codepage = ctypes.cast(value, ctypes.POINTER(wintypes.WORD))[0:2]
    block = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\FileDescription"
    if not version.VerQueryValueW(data, block, ctypes.byref(value), ctypes.byref(length)) or not length.value:
        return fallback
    return ctypes.wstring_at(value.value).strip() or fallback


def _app_name(hwnd) -> str | None:
    path = _program(_pid(hwnd))
    if path is None:
        return _title(hwnd) or None
    # Store apps all run inside this one program; their window title is the app's name.
    if Path(path).name.lower() == "applicationframehost.exe":
        return _title(hwnd) or None
    return _description(path)


class WindowsDesktop(Desktop):
    talk_keys = talk_keys()

    def __init__(self):
        # Importing this prepares the importing thread for speech, which belongs to the window thread.
        # The accessibility code prepares its own thread differently, so this has to come first.
        import comtypes.client  # noqa: F401

        self._local = threading.local()  # screen grabbing and accessibility are tied to a thread
        self._apps: dict[str, str] = {}
        self._apps_ready = threading.Event()
        self._keys: PynputKeys | None = None
        self._voice = None

    def start(self) -> None:
        threading.Thread(target=self._list_apps, name="apps", daemon=True).start()

    def close(self) -> None:
        if self._keys:
            self._keys.stop()

    # -- screen

    def grab(self) -> Image.Image:
        import mss

        if getattr(self._local, "mss_size", None) != self._size():  # first use, or the resolution changed
            self._local.mss, self._local.mss_size = mss.MSS(), self._size()
        shot = self._local.mss.grab(self._local.mss.primary_monitor)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def hide_from_capture(self, window_id: int) -> bool:
        return bool(user32.SetWindowDisplayAffinity(window_id, WDA_EXCLUDEFROMCAPTURE))

    @staticmethod
    def _size() -> tuple[int, int]:
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    def _pixel(self, x: float, y: float) -> tuple[int, int]:
        w, h = self._size()
        return min(int(x * w), w - 1), min(int(y * h), h - 1)

    # -- input

    @staticmethod
    def _send(*events: win_input.Input) -> None:
        array = (win_input.Input * len(events))(*events)
        if user32.SendInput(len(events), array, ctypes.sizeof(win_input.Input)) != len(events):
            raise ActionFailed("Windows blocked the input. The app in front may be running as administrator.")

    def move(self, x: float, y: float) -> None:
        self._send(win_input.move(*self._pixel(x, y), *self._size()))

    def button(self, name: str, down: bool) -> None:
        self._send(win_input.button(name, down))

    def scroll(self, right: int, down: int) -> None:
        self._send(*win_input.wheel(right, down))

    def type_text(self, text: str) -> None:
        self._send(*win_input.text(text))

    def press(self, mods: list[str], key: str) -> None:
        k = keys.lookup(key)
        vk, mods = k.vk, list(mods)
        if len(key) == 1 and not key.isalnum() and key not in "=,.":
            # These sit on different keys in different countries, so ask the current layout.
            found = user32.VkKeyScanW(key)
            if found != -1 and not (found >> 8) & 0b110:  # needs nothing, or only Shift
                vk = found & 0xFF
                if (found >> 8) & 1 and "shift" not in mods:
                    mods.append("shift")
        held = [keys.MODIFIERS[m] for m in mods]
        events = [(m.vk, True, m.extended) for m in held] + [(vk, True, k.extended), (vk, False, k.extended)]
        events += [(m.vk, False, m.extended) for m in reversed(held)]
        self._send(*(win_input.key(v, down, user32.MapVirtualKeyW(v, 0), extended) for v, down, extended in events))

    def pointer(self) -> tuple[float, float] | None:
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
        w, h = self._size()
        return (point.x / w, point.y / h) if 0 <= point.x < w and 0 <= point.y < h else None

    # -- looking around

    def frontmost_app(self) -> str | None:
        hwnd = user32.GetForegroundWindow()
        return _app_name(hwnd) if hwnd and _pid(hwnd) != os.getpid() else None

    def inspect(self, x: float, y: float) -> Target | None:
        from skyfall_desktop.platform import win_accessibility

        if not hasattr(self._local, "uia"):
            self._local.uia = win_accessibility.UIAutomation()
        return self._local.uia.target_at(*self._pixel(x, y), *self._size())

    # -- apps

    def _list_apps(self) -> None:
        """Everything in the Start menu, as {AppID: name}. Takes about a second, so it runs once, in the background."""
        script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"
        try:
            out = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=60, creationflags=NO_WINDOW, check=True,
            ).stdout
            found = json.loads(out.decode("utf-8-sig"))
            self._apps = {a["AppID"]: a["Name"] for a in (found if isinstance(found, list) else [found])}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as e:
            print(f"could not list the Start menu: {type(e).__name__}: {e}", flush=True)
        finally:
            self._apps_ready.set()

    @staticmethod
    def _open_windows() -> dict[int, str]:
        """Windows a person would call open, front to back, as {handle: app name}."""
        found: dict[int, str] = {}

        def visit(hwnd, _):
            cloaked = wintypes.DWORD()
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)  # hidden store apps, other desktops
            tool = user32.GetWindowLongW(hwnd, -20) & 0x80
            if user32.IsWindowVisible(hwnd) and not cloaked.value and not tool and _title(hwnd) and _pid(hwnd) != os.getpid():
                found[hwnd] = _app_name(hwnd) or ""
            return True

        user32.EnumWindows(_EnumProc(visit), 0)
        return found

    def open_app(self, name: str) -> None:
        if hwnd := match_app(name, self._open_windows()):
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            self._send(win_input.nothing())
            if user32.SetForegroundWindow(hwnd):
                return
        self._apps_ready.wait(10)
        app_id = match_app(name, self._apps)
        if app_id is None:
            raise ActionFailed(f"No application named “{name}” was found.")
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])

    def open_url(self, url: str) -> None:
        os.startfile(url)

    # -- the rest

    def before_taking_the_keyboard(self) -> None:
        with contextlib.suppress(ActionFailed):  # then the user clicks the window instead
            self._send(win_input.nothing())

    def listen_to_keys(self, events: KeyEvents) -> None:
        self._keys = PynputKeys(events)
        self._keys.start()

    def _sapi(self):
        if self._voice is None:
            import comtypes.client

            self._voice = comtypes.client.CreateObject("SAPI.SpVoice")
        return self._voice

    def speak(self, text: str) -> None:
        self._sapi().Speak(text, 1 | 2 | 16)  # in the background, replacing earlier speech, as plain text

    def stop_speaking(self) -> None:
        if self._voice is not None:
            self._voice.Speak("", 1 | 2)

    def is_speaking(self) -> bool:
        return self._voice is not None and self._voice.Status.RunningState == 2
