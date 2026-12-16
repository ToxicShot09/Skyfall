"""What X11 and Wayland have in common: opening apps and addresses, and speech."""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import sys
from pathlib import Path

from skyfall_desktop.apps import match_app
from skyfall_desktop.platform.base import ActionFailed

# The environment before Skyfall changed anything for its own windows (see app.py).
_ORIGINAL_ENV = dict(os.environ)


def clean_env() -> dict[str, str]:
    """The user's own environment, for the apps Skyfall opens.

    Without Skyfall's Python first on the path: many desktop apps are Python scripts and would
    pick it up instead of the system's.
    """
    env = {k: v for k, v in _ORIGINAL_ENV.items() if not k.startswith("SKYFALL_") and k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")}
    ours = Path(sys.prefix, "bin")
    env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if p and Path(p) != ours)
    return env


def run_detached(*args: str) -> None:
    subprocess.Popen(args, env=clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _data_dirs() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    shared = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    flatpak = [str(Path.home() / ".local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop"]
    return [Path(d) for d in dict.fromkeys([home, *shared.split(":"), *flatpak]) if d]


def installed_apps(dirs: list[Path] | None = None) -> tuple[dict[Path, str], dict[Path, str]]:
    """Launcher files as {file: name} and {file: what kind of app it is ("Web Browser")}."""
    names: dict[Path, str] = {}
    kinds: dict[Path, str] = {}
    seen: set[str] = set()
    for folder in dirs if dirs is not None else _data_dirs():
        base = folder / "applications"
        for file in sorted(base.rglob("*.desktop")) if base.is_dir() else []:
            app_id = str(file.relative_to(base)).replace("/", "-")
            if app_id in seen:
                continue  # an earlier folder overrides a later one
            seen.add(app_id)
            parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",), comment_prefixes=("#",))
            parser.optionxform = str
            try:
                parser.read(file, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (configparser.Error, KeyError, OSError, UnicodeDecodeError):
                continue
            if entry.get("Type", "Application") != "Application" or "true" in (entry.get("NoDisplay", "").lower(), entry.get("Hidden", "").lower()):
                continue
            if entry.get("Name"):
                names[file] = entry["Name"]
                if entry.get("GenericName"):
                    kinds[file] = entry["GenericName"]
    return names, kinds


def open_app(name: str) -> None:
    names, kinds = installed_apps()
    file = match_app(name, names) or match_app(name, kinds)
    if file is None:
        raise ActionFailed(f"No application named “{name}” was found.")
    if shutil.which("gio"):
        command = ["gio", "launch", str(file)]
    elif shutil.which("gtk-launch"):
        command = ["gtk-launch", file.stem]
    else:
        raise ActionFailed("Neither “gio” nor “gtk-launch” is installed, so apps cannot be opened.")
    run_detached(*command)


def open_url(url: str) -> None:
    if not shutil.which("xdg-open"):
        raise ActionFailed("“xdg-open” is not installed, so addresses cannot be opened.")
    run_detached("xdg-open", url)


class Speech:
    """Reads text aloud with speech-dispatcher, which most desktops include."""

    def __init__(self):
        self._process: subprocess.Popen | None = None

    def speak(self, text: str) -> None:
        self.stop()
        if not shutil.which("spd-say"):
            print("spd-say is not installed, so answers are not spoken", flush=True)
            return
        # --wait keeps the process alive while it speaks, which is how is_speaking knows. Text goes
        # through standard input, so it does not show in the process list.
        self._process = subprocess.Popen(["spd-say", "--wait", "--pipe-mode"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
        self._process.stdin.write(text.replace("\n", " ") + "\n")
        self._process.stdin.close()

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()
            subprocess.run(["spd-say", "--cancel"], check=False, timeout=5)

    def is_speaking(self) -> bool:
        return self._process is not None and self._process.poll() is None


# {apt name: its name elsewhere}. scripts/setup_linux.sh has the same list.
_DNF = {"gstreamer1.0-tools": "gstreamer1", "gstreamer1.0-pipewire": "pipewire-gstreamer", "gstreamer1.0-plugins-base": "gstreamer1-plugins-base"}
_PACMAN = {"gstreamer1.0-tools": "gstreamer", "gstreamer1.0-pipewire": "gst-plugin-pipewire", "gstreamer1.0-plugins-base": "gst-plugins-base"}


def missing_packages(wanted: dict[str, str]) -> str:
    """How to install what is missing, on this distribution. `wanted`: {apt name: plain description}."""
    for manager, command, names in (("apt", "sudo apt install", {}), ("dnf", "sudo dnf install", _DNF), ("pacman", "sudo pacman -S", _PACMAN)):
        if shutil.which(manager):
            return f"Install it with: {command} {' '.join(names.get(p, p) for p in wanted)}"
    return "Install " + ", ".join(wanted.values()) + "."
