"""Instant commands: simple requests that need no model.

"scroll down", "next tab", "press cmd+t", "type hello", "open Safari" and a few
more are matched here and turned straight into actions, so they run in
milliseconds. They go through the same safety gate as everything else. Anything
that does not match exactly is left to the model, and so is anything that
matched but failed (for example "open YouTube", which is not an app).
"""

from __future__ import annotations

import re
import time
from dataclasses import replace

from skyfall_engine import platforms
from skyfall_engine.actions import Action

REPEAT_WINDOW_S = 30

_NAMED_KEYS = {
    "return", "enter", "escape", "esc", "tab", "space", "delete", "backspace", "up", "down", "left", "right",
    "home", "end", "pageup", "pagedown", "plus", "minus",
} | {f"f{i}" for i in range(1, 13)}
_AMOUNTS = {
    "a bit": 1, "a little": 1, "a little bit": 1, "slightly": 1, "a lot": 8, "more": 5, "much more": 8,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_AGAIN = {"again", "do that again", "do it again", "once more", "one more time", "repeat", "repeat that", "same again"}
_A_LITTLE_MORE = {"a little more", "a bit more", "little more", "bit more", "slightly more"}
# Words that mean the request is more than "open this app", so the model should handle it.
_NOT_AN_APP = re.compile(r"\b(and|then|to|in|on|for|with|a|an|my|new|file|folder|website|site|page|link|tab|it|this|that)\b", re.I)


def _clean(text: str) -> str:
    text = re.sub(r"^\s*(?:hey skyfall|skyfall|please|can you|could you|now)[, ]+", "", text.strip(), flags=re.I)
    text = re.sub(r"[, ]+please\s*$", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" .!?")


def _combo(spoken: str, os: platforms.OSProfile) -> str | None:
    """'command shift t' or 'cmd+shift+t' -> 'cmd+shift+t', if every part is a real key."""
    parts = [p for p in re.split(r"[+\s]+|\bplus\b(?=\s+\w)", spoken.lower()) if p]
    if not 1 <= len(parts) <= 4:
        return None
    out = []
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part in os.modifiers and not last:
            out.append(os.modifiers[part])
        elif last and os.modifiers.get(part) == "win":
            out.append("win")  # the Windows or Super key does something on its own
        elif last and (part in _NAMED_KEYS or re.fullmatch(r"[a-z0-9\[\]/\;',.=`-]", part)):
            out.append(part)
        else:
            return None
    return "+".join(out)


def match(
    text: str, last: tuple[float, list[Action]] | None = None, now: float | None = None, os: platforms.OSProfile | None = None
) -> list[Action] | None:
    """Actions for `text` if it is an instant command, else None.

    `last` is (when, actions) of the previous instant command, for "again".
    `os` decides which shortcut "new tab" and the like stand for; the default is this computer's.
    """
    os = os or platforms.CURRENT
    said = _clean(text)
    low = said.lower()
    if not low:
        return None

    if low in _AGAIN or low in _A_LITTLE_MORE:
        when, actions = last or (0.0, [])
        if not actions or (now if now is not None else time.monotonic()) - when > REPEAT_WINDOW_S:
            return None
        if low in _A_LITTLE_MORE:
            return [replace(a, amount=max(1, a.amount // 2)) if a.kind == "scroll" else a for a in actions]
        return list(actions)

    if low in os.commands:
        return [Action("key", keys=os.commands[low])]

    if m := re.fullmatch(r"scroll (up|down|left|right)(?: (?:by )?(.+?))?(?: (?:lines?|times?|steps?|notch(?:es)?))?", low):
        amount = 3
        if m.group(2):
            how = m.group(2).strip()
            if how.isdigit():
                amount = int(how)
            elif how in _AMOUNTS:
                amount = _AMOUNTS[how]
            else:
                return None  # "scroll down to the comments" is a task for the model
        return [Action("scroll", x=0.5, y=0.5, direction=m.group(1), amount=max(1, min(amount, 10)))]

    if m := re.fullmatch(r"(?:press|hit) (?:the )?(.+?)(?: keys?)?", low):
        combo = _combo(m.group(1), os)
        return [Action("key", keys=combo)] if combo else None

    if m := re.fullmatch(r"type (.+)", said, flags=re.I | re.S):
        typed = m.group(1).strip()
        if len(typed) >= 2 and typed[0] == typed[-1] and typed[0] in "\"'“”":
            typed = typed[1:-1]
        typed = typed.strip("“”")
        # Unquoted text that reads like an instruction ("type my address into the form") goes to the model.
        if not typed or (m.group(1).strip()[0] not in "\"'“" and re.search(r"\b(into|in the|in this|on the|then|and press|and send)\b", typed, re.I)):
            return None
        return [Action("write", text=typed)]

    if m := re.fullmatch(r"(?:open|launch|start|switch to|go to) (?:the )?([\w .&+-]{1,40}?)(?: app| application)?", said, flags=re.I):
        name = m.group(1).strip()
        if low.startswith("go to") or _NOT_AN_APP.search(name) or "." in name:
            return None
        return [Action("open_app", text=name[:1].upper() + name[1:])]

    return None
