"""What differs between macOS, Windows and Linux, as far as the engine is concerned.

The host does the clicking and typing. The engine only needs to know how to talk about the
computer (the prompt), which shortcuts do what (instant commands), and which of them are
risky (the safety check). The engine runs on the machine it controls, so `CURRENT` is simply
the system it was started on.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class OSProfile:
    name: str  # macos | windows | linux
    # -- wording in the prompt and the tool descriptions
    system: str
    computer: str
    shortcut_rule: str
    launcher: str  # what the model should not use to open apps
    key_examples: str
    app_examples: str
    # -- keys
    modifiers: dict[str, str]  # every spoken or written name -> the name used in actions
    commands: dict[str, str]  # instant command -> shortcut
    risky_keys: dict[str, str]  # shortcut -> what it does
    # -- the scripted run used by `--model mock`
    launcher_keys: str
    sample_app: str


_MAC_COMMANDS = {
    "next tab": "ctrl+tab",
    "previous tab": "ctrl+shift+tab",
    "last tab": "ctrl+shift+tab",
    "new tab": "cmd+t",
    "open a new tab": "cmd+t",
    "open new tab": "cmd+t",
    "reopen tab": "cmd+shift+t",
    "new window": "cmd+n",
    "zoom in": "cmd+plus",
    "zoom out": "cmd+minus",
    "go back": "cmd+[",
    "back": "cmd+[",
    "go forward": "cmd+]",
    "forward": "cmd+]",
    "refresh": "cmd+r",
    "reload": "cmd+r",
    "reload the page": "cmd+r",
    "refresh the page": "cmd+r",
    "copy": "cmd+c",
    "copy that": "cmd+c",
    "paste": "cmd+v",
    "paste that": "cmd+v",
    "cut": "cmd+x",
    "undo": "cmd+z",
    "undo that": "cmd+z",
    "redo": "cmd+shift+z",
    "select all": "cmd+a",
    "save": "cmd+s",
    "find": "cmd+f",
    "scroll to the top": "cmd+up",
    "scroll to top": "cmd+up",
    "go to the top": "cmd+up",
    "scroll to the bottom": "cmd+down",
    "scroll to bottom": "cmd+down",
    "go to the bottom": "cmd+down",
    "page down": "pagedown",
    "page up": "pageup",
    "switch app": "cmd+tab",
    "switch apps": "cmd+tab",
}

# Where Windows and Linux differ from "the same letter with ctrl instead of cmd".
_PC_DIFFERENT = {
    "cmd+[": "alt+left",
    "cmd+]": "alt+right",
    "cmd+r": "f5",
    "cmd+up": "ctrl+home",
    "cmd+down": "ctrl+end",
    "cmd+tab": "alt+tab",
}


def _pc_commands(**overrides: str) -> dict[str, str]:
    commands = {said: _PC_DIFFERENT.get(keys, keys.replace("cmd", "ctrl")) for said, keys in _MAC_COMMANDS.items()}
    return commands | overrides


_MAC_RISKY_KEYS = {
    "cmd+delete": "moves the selection to the Trash",
    "cmd+backspace": "moves the selection to the Trash",
    "cmd+shift+delete": "empties the Trash",
    "cmd+shift+backspace": "empties the Trash",
    "cmd+option+shift+delete": "empties the Trash without asking",
    "cmd+q": "quits the app",
    "cmd+option+esc": "opens Force Quit",
    "cmd+option+escape": "opens Force Quit",
    "cmd+shift+q": "logs out",
    "cmd+ctrl+q": "locks the screen",
    "cmd+shift+d": "sends the message in Mail",
    "cmd+return": "sends or submits in many apps",
    "cmd+enter": "sends or submits in many apps",
}

_PC_RISKY_KEYS = {
    "alt+f4": "closes the window",
    "ctrl+q": "quits the app",
    "ctrl+shift+q": "quits the app",
    "shift+delete": "deletes the selection permanently",
    "ctrl+shift+delete": "clears browsing data",
    "ctrl+return": "sends or submits in many apps",
    "win+l": "locks the screen",
}

# There is no cmd or option key on a PC keyboard. People (and the model) still say "command C"
# out of habit, and mean ctrl.
_PC_MODIFIERS = {
    "cmd": "ctrl", "command": "ctrl", "ctrl": "ctrl", "control": "ctrl",
    "opt": "alt", "option": "alt", "alt": "alt",
    "shift": "shift",
    "win": "win", "windows": "win", "super": "win", "meta": "win",
}

MACOS = OSProfile(
    name="macos",
    system="macOS",
    computer="Mac",
    shortcut_rule="use cmd for shortcuts",
    launcher="Spotlight or the Dock",
    key_examples="'cmd+space', 'return', 'cmd+shift+n', 'escape'",
    app_examples="'Notes', 'Safari', 'Slack'",
    modifiers={
        "command": "cmd", "cmd": "cmd", "control": "ctrl", "ctrl": "ctrl", "option": "opt", "alt": "opt",
        "opt": "opt", "shift": "shift",
    },
    commands=_MAC_COMMANDS,
    risky_keys=_MAC_RISKY_KEYS,
    launcher_keys="cmd+space",
    sample_app="Notes",
)

WINDOWS = OSProfile(
    name="windows",
    system="Windows",
    computer="Windows PC",
    shortcut_rule="use ctrl for shortcuts and win for the Windows key",
    launcher="the Start menu or the taskbar",
    key_examples="'ctrl+c', 'return', 'ctrl+shift+n', 'win+e', 'escape'",
    app_examples="'Notepad', 'Microsoft Edge', 'Slack'",
    modifiers=_PC_MODIFIERS,
    commands=_pc_commands(redo="ctrl+y"),
    risky_keys=_PC_RISKY_KEYS | {"alt+s": "sends the message in Outlook"},
    launcher_keys="win",
    sample_app="Notepad",
)

LINUX = OSProfile(
    name="linux",
    system="Linux",
    computer="Linux computer",
    shortcut_rule="use ctrl for shortcuts and win for the Super key",
    launcher="the app launcher or the dock",
    key_examples="'ctrl+c', 'return', 'ctrl+shift+n', 'alt+tab', 'escape'",
    app_examples="'Files', 'Firefox', 'Text Editor'",
    modifiers=_PC_MODIFIERS,
    commands=_pc_commands(),
    risky_keys=_PC_RISKY_KEYS | {
        "ctrl+alt+l": "locks the screen",
        "ctrl+alt+delete": "logs out or restarts",
        "ctrl+alt+backspace": "ends the session",
    },
    launcher_keys="win",
    sample_app="Text Editor",
)

PROFILES = {p.name: p for p in (MACOS, WINDOWS, LINUX)}


def detect(platform: str = sys.platform) -> OSProfile:
    if platform == "darwin":
        return MACOS
    return WINDOWS if platform in ("win32", "cygwin") else LINUX


CURRENT = detect()

_KEY_NAMES = {"enter": "return", "esc": "escape", "del": "delete"}


def action_keys(keys: str, os: OSProfile | None = None) -> str:
    """The combination as it goes to the host. On Windows and Linux "cmd+c" becomes "ctrl+c".

    On macOS it is passed on as written: the Mac host already knows every alias.
    """
    os = os or CURRENT
    if os.name == "macos":
        return keys
    parts = keys.replace("++", "+plus").split("+")
    return "+".join(os.modifiers.get(p, p) for p in parts if p)


def canonical_keys(keys: str, os: OSProfile | None = None) -> str:
    """One spelling per combination, so a lookup does not depend on modifier order or aliases."""
    os = os or CURRENT
    # The Mac host also takes these as names for cmd.
    aliases = os.modifiers | ({"meta": "cmd", "super": "cmd", "win": "cmd"} if os.name == "macos" else {})
    parts = [p for p in keys.lower().replace(" ", "").split("+") if p]
    names = [aliases.get(p) or _KEY_NAMES.get(p, p) for p in parts]
    order = [m for m in ("cmd", "win", "ctrl", "opt", "alt", "shift") if m in names]
    return "+".join(order + [n for n in names if n not in order])
