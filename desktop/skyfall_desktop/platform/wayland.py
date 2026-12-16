"""Linux with Wayland, through the desktop portal. GNOME and KDE Plasma offer everything this needs."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PIL import Image

from skyfall_desktop import keys
from skyfall_desktop.platform import linux_common
from skyfall_desktop.platform.base import Desktop, KeyEvents, SetupNeeded
from skyfall_desktop.platform.dbus import FAILURES, Bus, Portal, PortalDenied
from skyfall_desktop.platform.portal import RemoteSession, Shortcuts, Video, gstreamer_command, register_app
from skyfall_desktop.screen import FRAME_WIDTH

_PACKAGES = {"gstreamer1.0-tools": "the GStreamer command line tools", "gstreamer1.0-pipewire": "GStreamer's PipeWire plugin", "gstreamer1.0-plugins-base": "GStreamer's base plugins"}


def _state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "skyfall"


def gstreamer_properties() -> str:
    """What GStreamer says about its PipeWire source. Raises SetupNeeded if either is missing."""
    try:
        done = subprocess.run(["gst-inspect-1.0", "pipewiresrc"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        done = None
    if done is None or done.returncode != 0 or not shutil.which("gst-launch-1.0"):
        raise SetupNeeded("GStreamer is missing", linux_common.missing_packages(_PACKAGES))
    return done.stdout


class WaylandDesktop(Desktop):
    # Known only once the shortcuts are set up. Until then, and on desktops without them, the window's button.
    stop_hint = "Click Stop to stop."
    talk_hint = None

    def __init__(self):
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        self.composited = any(d in desktop for d in ("gnome", "kde", "unity", "cinnamon"))
        self._portal: Portal | None = None
        self._session: RemoteSession | None = None
        self._video: Video | None = None
        self._events: KeyEvents | None = None
        self._accessibility = None
        self._speech = linux_common.Speech()
        self._closing = False

    def start(self) -> None:
        properties = gstreamer_properties()
        try:
            self._portal = Portal(Bus())
            self._portal.get("RemoteDesktop", "version")
        except (*FAILURES, KeyError, RuntimeError):
            raise SetupNeeded(
                "This Wayland desktop does not let apps control it",
                "Its desktop portal has no RemoteDesktop support. GNOME and KDE Plasma have it. Or log in with an X11 session.",
            ) from None
        register_app(self._portal)
        self._session = RemoteSession(self._portal, _state_dir() / "portal-token")
        try:
            self._session.open(self._closed)
        except PortalDenied as e:
            raise SetupNeeded("Skyfall needs permission to see and control the screen", f"Open Skyfall again, choose a screen and allow remote interaction. ({e})") from None
        except FAILURES as e:
            raise SetupNeeded("The desktop portal did not answer", str(e)) from None
        w, h = self._session.size
        size = (FRAME_WIDTH, round(FRAME_WIDTH * h / w))
        fd = self._session.video()
        try:
            self._video = Video(gstreamer_command(fd, self._session.node, self._session.serial, size, properties), size, pass_fds=(fd,))
        finally:
            os.close(fd)  # GStreamer has its own copy now
        try:
            from skyfall_desktop.platform.atspi import Accessibility

            self._accessibility = Accessibility()
        except Exception as e:  # not installed, or turned off
            print(f"no accessibility service: {type(e).__name__}: {e}", flush=True)

    def _closed(self) -> None:
        if self._events and not self._closing:
            self._events.lost_access("Screen sharing was ended. Quit Skyfall and open it again to carry on.")

    def close(self) -> None:
        self._closing = True
        self._speech.stop()
        if self._video:
            self._video.close()
        if self._session:
            self._session.close()

    def grab(self) -> Image.Image:
        return Image.frombytes("RGB", self._video.size, self._video.latest(), "raw", "RGBX")

    # -- input

    def move(self, x: float, y: float) -> None:
        self._session.move(x, y)

    def button(self, name: str, down: bool) -> None:
        self._session.button(name, down)

    def scroll(self, right: int, down: int) -> None:
        self._session.scroll(right, down)

    def type_text(self, text: str) -> None:
        for ch in text:
            keysym = keys.char_keysym(ch)
            self._session.key(keysym, True)
            self._session.key(keysym, False)
            time.sleep(0.003)

    def press(self, mods: list[str], key: str) -> None:
        held = [keys.MODIFIERS[m].keysym for m in mods]
        down: list[int] = []
        try:
            for keysym in [*held, keys.lookup(key).keysym]:
                down.append(keysym)
                self._session.key(keysym, True)
        finally:
            for keysym in reversed(down):  # never leave a key held down
                self._session.key(keysym, False)

    # -- looking around. Wayland does not tell where windows are, so there is no `inspect` or `pointer`.

    def frontmost_app(self) -> str | None:
        return self._accessibility.active_app() if self._accessibility else None

    # -- apps

    def open_app(self, name: str) -> None:
        linux_common.open_app(name)

    def open_url(self, url: str) -> None:
        linux_common.open_url(url)

    # -- the rest

    def listen_to_keys(self, events: KeyEvents) -> None:
        self._events = events
        threading.Thread(target=self._bind_shortcuts, name="shortcuts", daemon=True).start()

    def _bind_shortcuts(self) -> None:
        def changed(name: str, down: bool) -> None:
            if name == "talk":
                self._events.talk(down)
            elif name == "stop" and down:
                self._events.escape()
                self._events.stop()

        try:
            bound = Shortcuts(self._portal).bind(changed)
        except (*FAILURES, PortalDenied, KeyError) as e:
            print(f"no global shortcuts on this desktop: {e}", flush=True)
            return
        if "stop" in bound:
            self.stop_hint = f"Press {bound['stop'] or 'your stop shortcut'} to stop."
        if "talk" in bound:
            self.talk_hint = f"hold {bound['talk'] or 'your talk shortcut'}"
        self._events.hints_changed()

    def speak(self, text: str) -> None:
        self._speech.speak(text)

    def stop_speaking(self) -> None:
        self._speech.stop()

    def is_speaking(self) -> bool:
        return self._speech.is_speaking()
