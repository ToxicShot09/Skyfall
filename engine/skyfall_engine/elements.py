"""The controls on screen, as the system's accessibility service lists them.

A small model reads a button's name far more reliably than it places a click on it. When
the host can list the controls (their kind, name and place), each gets a number for one
step, the list goes to the model beside the screenshot, and the model may answer "press 12"
instead of a pair of coordinates. The number is turned back into the control's own centre
here, so everything after that (the safety check, the click) is the same as for any click.

Places are fractions of the screen (0 to 1, origin top-left), like actions.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_ELEMENTS = 50  # each costs the model about 15 tokens to read, every step
MAX_LABEL = 40


@dataclass(frozen=True)
class Element:
    role: str  # "button", "text field", "link", ...
    label: str
    x: float
    y: float
    w: float
    h: float
    state: str = ""  # "on", "off" or "selected", for controls that have one

    @property
    def centre(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    @property
    def name(self) -> str:
        named = f'{self.role} "{self.label}"' if self.label else self.role
        return f"{named} ({self.state})" if self.state else named


def from_wire(items) -> list[Element]:
    """Elements from a host's message. Anything malformed or off screen is dropped, not trusted."""
    found: list[Element] = []
    seen: set[tuple] = set()
    for item in items if isinstance(items, list) else []:
        try:
            role = " ".join(str(item["role"]).split())[:24]
            label = " ".join(str(item.get("label") or "").split())[:MAX_LABEL]
            x, y, w, h = (float(item[k]) for k in ("x", "y", "w", "h"))
            state = str(item.get("state") or "")
            state = state if state in ("on", "off", "selected") else ""
        except (KeyError, TypeError, ValueError):
            continue
        cx, cy = x + w / 2, y + h / 2
        if not role or not (w > 0 and h > 0 and 0 <= cx <= 1 and 0 <= cy <= 1):
            continue
        key = (role, label, round(cx, 2), round(cy, 2))
        if key in seen:
            continue  # the same control reported twice, as nested accessibility nodes often are
        seen.add(key)
        found.append(Element(role, label, x, y, w, h, state))
    # Reading order, so that the numbers run the way the eye does.
    found.sort(key=lambda e: (round(e.centre[1] * 40), e.centre[0]))
    return found[:MAX_ELEMENTS]


def listing(elements: list[Element]) -> str:
    """The list as the model reads it. The place (0 to 1000, like its own coordinates) tells
    apart controls that share a name, such as a Delete button on every row."""
    if not elements:
        return ""
    lines = [f"#{i} {e.name} at ({round(e.centre[0] * 1000)}, {round(e.centre[1] * 1000)})" for i, e in enumerate(elements, 1)]
    return "Controls on this screen, by number:\n" + "\n".join(lines) + "\n"


def pick(elements: list[Element], number: int) -> Element | None:
    return elements[number - 1] if 1 <= number <= len(elements) else None
