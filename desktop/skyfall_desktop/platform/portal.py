"""Seeing and controlling a Wayland desktop through the desktop portal.

Wayland lets no app look at the screen or send input on its own. The portal asks the user once,
in a system dialog, and hands over a session that can do both until the user ends it.
"""

from __future__ import annotations

import os
import select
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from jeepney import MatchRule

from skyfall_desktop.platform.base import ActionFailed, SetupNeeded
from skyfall_desktop.platform.dbus import FAILURES, PORTAL, PORTAL_PATH, Portal, PortalDenied

APP_ID = "dev.skyfall.app"
KEYBOARD, POINTER = 1, 2
MONITOR = 1
CURSOR_IN_PICTURE = 2
UNTIL_REVOKED = 2
_LEFT, _RIGHT, _MIDDLE = 272, 273, 274  # button numbers from the kernel
_VERTICAL, _HORIZONTAL = 0, 1


def register_app(portal: Portal) -> None:
    """Tell the portal who is asking, so its dialogs name Skyfall and it remembers the answer.

    Works once the setup script has installed the launcher file. Older portals do without.
    """
    try:
        portal.bus.call(PORTAL, PORTAL_PATH, "org.freedesktop.host.portal.Registry", "Register", "sa{sv}", APP_ID, {})
    except FAILURES as e:
        print(f"the portal does not know {APP_ID}: {e}", flush=True)


class RemoteSession:
    """A permission from the user to see one monitor and send input."""

    def __init__(self, portal: Portal, token_file: Path):
        self._portal, self._token_file = portal, token_file
        self._handle = ""
        self.node = 0
        self.serial: int | None = None
        self.size = (0, 0)  # in the desktop's own units, which pointer positions use

    def open(self, on_closed: Callable[[], None]) -> None:
        """Ask the user. Blocks until they answer the dialog."""
        p = self._portal
        session = p.ask("RemoteDesktop", "CreateSession", "a{sv}", options={"session_handle_token": ("s", p.token())})
        self._handle = session["session_handle"][1]
        rule = MatchRule(type="signal", interface="org.freedesktop.portal.Session", member="Closed", path=self._handle)
        p.bus.on_signal(rule, lambda body: on_closed())
        devices = {"types": ("u", KEYBOARD | POINTER), "persist_mode": ("u", UNTIL_REVOKED)}
        if token := self._saved_token():
            devices["restore_token"] = ("s", token)
        p.ask("RemoteDesktop", "SelectDevices", "oa{sv}", self._handle, options=devices)
        sources = {"types": ("u", MONITOR), "multiple": ("b", False)}
        if p.get("ScreenCast", "AvailableCursorModes") & CURSOR_IN_PICTURE:
            sources["cursor_mode"] = ("u", CURSOR_IN_PICTURE)
        p.ask("ScreenCast", "SelectSources", "oa{sv}", self._handle, options=sources)
        answer = p.ask("RemoteDesktop", "Start", "osa{sv}", self._handle, "", options={}, timeout=300)
        if "restore_token" in answer:
            self._save_token(answer["restore_token"][1])
        streams = answer.get("streams", ("", []))[1]
        if not streams or answer.get("devices", ("u", 0))[1] & (KEYBOARD | POINTER) != KEYBOARD | POINTER:
            raise PortalDenied("the screen, the keyboard or the mouse was left out")
        self.node, details = streams[0]
        self.size = tuple(details["size"][1]) if "size" in details else (0, 0)
        self.serial = details["pipewire-serial"][1] if "pipewire-serial" in details else None
        if min(self.size) <= 0:
            raise SetupNeeded("This desktop does not say how large the screen is", "Skyfall needs that to click in the right place. Log in with an X11 session instead.")

    def _saved_token(self) -> str | None:
        try:
            return self._token_file.read_text().strip() or None
        except OSError:
            return None

    def _save_token(self, token: str) -> None:
        """So the dialog is not shown at every launch. Only this user can read the file."""
        self._token_file.parent.mkdir(parents=True, exist_ok=True)
        with open(os.open(self._token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(token)

    def video(self) -> int:
        """A file descriptor for the PipeWire server that has the picture."""
        fd = self._portal.call("ScreenCast", "OpenPipeWireRemote", "oa{sv}", self._handle, {})[0]
        return fd.to_raw_fd()

    def close(self) -> None:
        if self._handle:
            try:
                self._portal.bus.call(PORTAL, self._handle, "org.freedesktop.portal.Session", "Close", timeout=2)
            except FAILURES:
                pass

    # -- input

    def _notify(self, what: str, signature: str, *args) -> None:
        try:
            self._portal.call("RemoteDesktop", f"Notify{what}", "oa{sv}" + signature, self._handle, {}, *args)
        except FAILURES as e:
            raise ActionFailed(f"The desktop did not accept the input: {e}") from None

    def move(self, x: float, y: float) -> None:
        w, h = self.size
        self._notify("PointerMotionAbsolute", "udd", self.node, min(x * w, w - 1.0), min(y * h, h - 1.0))

    def button(self, name: str, down: bool) -> None:
        self._notify("PointerButton", "iu", {"left": _LEFT, "right": _RIGHT, "middle": _MIDDLE}[name], int(down))

    def scroll(self, right: int, down: int) -> None:
        for axis, steps in ((_VERTICAL, down), (_HORIZONTAL, right)):
            if steps:
                self._notify("PointerAxisDiscrete", "ui", axis, steps)

    def key(self, keysym: int, down: bool) -> None:
        self._notify("KeyboardKeysym", "iu", keysym, int(down))


class Video:
    """The newest picture of the screen, read from GStreamer only when someone wants one.

    Nothing reads between pictures, so the pipeline stands still and costs next to nothing. A few
    old pictures wait in it: `latest` reads past them.
    """

    QUIET_S = 0.04  # no new picture for this long: the last one is the newest
    MOST = 8  # more than fit in the pipeline, for a screen that never stops moving

    def __init__(self, command: list[str], size: tuple[int, int], pass_fds: tuple[int, ...] = ()):
        self.size = size
        self._bytes = size[0] * size[1] * 4
        self._lock = threading.Lock()
        self._last: bytes | None = None
        self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, pass_fds=pass_fds, bufsize=0)

    def _read(self, wait: float) -> bytes | None:
        """One whole picture, or None if none has begun to arrive within `wait` seconds."""
        out = self._process.stdout.fileno()
        if not select.select([out], [], [], wait)[0]:
            return None
        picture, deadline = bytearray(), time.monotonic() + 5
        while len(picture) < self._bytes:
            if not select.select([out], [], [], max(0.0, deadline - time.monotonic()))[0]:
                raise ActionFailed("The picture of the screen stopped arriving.")
            part = os.read(out, min(self._bytes - len(picture), 1 << 20))
            if not part:
                raise ActionFailed("The recording of the screen ended. Quit Skyfall and open it again.")
            picture += part
        return bytes(picture)

    def latest(self, first_wait: float = 10) -> bytes:
        with self._lock:
            for _ in range(self.MOST):
                # The screen sends a picture only when something changes, so silence is normal.
                picture = self._read(self.QUIET_S if self._last is not None else first_wait)
                if picture is None:
                    break
                self._last = picture
            if self._last is None:
                raise ActionFailed("No picture of the screen arrived.")
            return self._last

    def close(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(2)
        except subprocess.TimeoutExpired:
            self._process.kill()


def gstreamer_command(fd: int, node: int, serial: int | None, size: tuple[int, int], properties: str) -> list[str]:
    """`properties` is what gst-inspect-1.0 prints about pipewiresrc; its settings changed over the years."""
    source = ["pipewiresrc", f"fd={fd}"]
    source.append(f"target-object={serial}" if serial is not None and "target-object" in properties else f"path={node}")
    if "always-copy" in properties:
        source.append("always-copy=true")  # the desktop reuses its buffers while ours wait
    if "do-timestamp" in properties:
        source.append("do-timestamp=true")
    return [
        "gst-launch-1.0", "-q", *source,
        "!", "queue", "leaky=downstream", "max-size-buffers=2", "max-size-bytes=0", "max-size-time=0",
        "!", "videoconvert",
        "!", "videoscale", "add-borders=false", "method=lanczos",
        "!", f"video/x-raw,format=RGBx,width={size[0]},height={size[1]}",
        "!", "fdsink", "fd=1", "sync=false",
    ]  # fmt: skip


class Shortcuts:
    """Shortcuts that work in every app. The user can change them in the desktop's settings."""

    WANTED = {
        "stop": ("Stop Skyfall", "CTRL+ALT+period"), "talk": ("Hold to talk to Skyfall", "CTRL+ALT+space"), "open": ("Open Skyfall", "CTRL+ALT+slash"),
    }  # fmt: skip

    def __init__(self, portal: Portal):
        self._portal = portal

    def bind(self, on_change: Callable[[str, bool], None]) -> dict[str, str]:
        """Ask for the shortcuts, and say which keys the user ended up with. Raises if this desktop has none."""
        p = self._portal
        session = p.ask("GlobalShortcuts", "CreateSession", "a{sv}", options={"session_handle_token": ("s", p.token())})["session_handle"][1]
        for member, down in (("Activated", True), ("Deactivated", False)):
            rule = MatchRule(type="signal", interface="org.freedesktop.portal.GlobalShortcuts", member=member, path=PORTAL_PATH)
            p.bus.on_signal(rule, lambda body, down=down: on_change(body[1], down) if body[0] == session else None)
        wanted = [(name, {"description": ("s", text), "preferred_trigger": ("s", trigger)}) for name, (text, trigger) in self.WANTED.items()]
        bound = p.ask("GlobalShortcuts", "BindShortcuts", "oa(sa{sv})sa{sv}", session, wanted, "", options={}, timeout=300)
        return {name: details.get("trigger_description", ("s", ""))[1] for name, details in bound.get("shortcuts", ("", []))[1]}
