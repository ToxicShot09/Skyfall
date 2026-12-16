"""Deterministic first-tier safety check.

Decides whether an action runs straight away or waits for the user to approve
it in the HUD. It is deliberately simple and conservative: it looks at what the
model says it is targeting and at the keys it wants to press. It can only add
an approval step, never remove one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from skyfall_engine import platforms
from skyfall_engine.actions import Action

# Words on a click target that suggest an irreversible or outward-facing step.
_RISKY_TARGET = re.compile(
    r"\b(send|submit|post|publish|share|reply|forward|delete|remove|erase|trash|empty|discard|"
    r"buy|purchase|pay|checkout|check out|order|subscrib\w*|confirm|transfer|donate|"
    r"sign out|log out|logout|uninstall|format|reset|unsubscrib\w*|install|allow|grant|authorize|authorise|password)\b",
    re.I,
)

# Typed text that looks like a shell command with teeth.
_RISKY_TEXT = re.compile(r"\b(sudo|rm\s+-|mkfs|diskutil\s+erase|dd\s+if=|chmod\s+-R|curl[^|\n]*\|\s*(sh|bash|zsh))\b", re.I)

# The same for PowerShell, the Windows command prompt and Linux.
_RISKY_PC_TEXT = re.compile(
    r"\b(?:(?:del|erase|rd|rmdir)\s+/[a-z]|Remove-Item|format\s+[a-z]:|diskpart|reg\s+delete|bcdedit|vssadmin|"
    r"Stop-Computer|Restart-Computer|shutdown\s+[/-]\w|systemctl\s+(?:poweroff|reboot|halt)|doas|pkexec|"
    r"(?:iwr|irm|curl|wget|Invoke-WebRequest|Invoke-RestMethod)\b[^|\n]*\|\s*(?:iex|Invoke-Expression|sh|bash|zsh))(?!\w)",
    re.I,
)

# In these, a plain key press does something it does not do elsewhere.
_FILE_MANAGERS = ("explorer", "nautilus", "files", "dolphin", "nemo", "thunar", "caja", "pcmanfm")
_TERMINALS = ("terminal", "console", "konsole", "powershell", "command processor", "xterm", "ptyxis", "kitty", "alacritty", "wezterm", "ghostty")

# Apps Skyfall does not act in at all.
DENIED_APPS = (
    "1password",
    "keychain access",
    "passwords",
    "bitwarden",
    "lastpass",
    "dashlane",
    "wallet",
    "keepass",
    "enpass",
    "nordpass",
    "proton pass",
    "roboform",
    "seahorse",
    "credential manager",
)


@dataclass(frozen=True)
class Verdict:
    decision: str  # "allow" | "ask" | "deny"
    reason: str = ""


def _risky_text(text: str | None) -> str | None:
    """The part of `text` that looks like a dangerous shell command, if any."""
    m = _RISKY_TEXT.search(text or "") or _RISKY_PC_TEXT.search(text or "")
    return m.group(0) if m else None


def _risky_key(keys: str, app: str, os: platforms.OSProfile) -> str | None:
    """Why this shortcut needs approval in this app, or None."""
    combo = platforms.canonical_keys(keys, os)
    for risky, reason in os.risky_keys.items():
        if platforms.canonical_keys(risky, os) == combo:
            return reason
    if os.name != "macos":  # on a Mac these take cmd, which is covered above
        if combo == "delete" and any(a in app for a in _FILE_MANAGERS):
            return "deletes the selected files"
        if combo in ("ctrl+c", "ctrl+d") and any(a in app for a in _TERMINALS):
            return "can stop what is running in the terminal"
    return None


def review(action: Action, frontmost_app: str | None = None, os: platforms.OSProfile | None = None) -> Verdict:
    """Classify one action. `frontmost_app` is the name of the app that will receive it."""
    os = os or platforms.CURRENT
    if frontmost_app and action.kind != "answer":
        app = frontmost_app.lower()
        if any(d in app for d in DENIED_APPS):
            return Verdict("deny", f"Skyfall does not act inside {frontmost_app}")

    match action.kind:
        case "open_app":
            # The frontmost-app check above covers acting inside a denied app; this stops opening one.
            if any(d in (action.text or "").lower() for d in DENIED_APPS):
                return Verdict("deny", f"Skyfall does not open {action.text}")
        case "click" | "drag":
            if action.element and (m := _RISKY_TARGET.search(action.element)):
                return Verdict("ask", f"target mentions “{m.group(0).lower()}”")
            if found := _risky_text(action.text):
                return Verdict("ask", f"typed text contains “{found}”")
            if action.text and action.press_enter:
                # Typing into a field and pressing Enter can send a message or submit a form.
                return Verdict("ask", "it types into a field and presses Enter, which may send or submit")
        case "key":
            reason = _risky_key(action.keys or "", (frontmost_app or "").lower(), os)
            if reason:
                return Verdict("ask", f"{action.keys} {reason}")
        case "write":
            if found := _risky_text(action.text):
                return Verdict("ask", f"typed text contains “{found}”")
    return Verdict("allow")
