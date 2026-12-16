import os
import sys

from skyfall_desktop.platform.base import Desktop


def is_wayland() -> bool:
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def current() -> Desktop:
    """The desktop this is running on."""
    if sys.platform == "win32":
        from skyfall_desktop.platform.windows import WindowsDesktop

        return WindowsDesktop()
    if sys.platform.startswith("linux"):
        if is_wayland():
            from skyfall_desktop.platform.wayland import WaylandDesktop

            return WaylandDesktop()
        from skyfall_desktop.platform.x11 import X11Desktop

        return X11Desktop()
    raise SystemExit("This is Skyfall's host for Windows and Linux. On a Mac, build the app with scripts/make_app.sh.")
