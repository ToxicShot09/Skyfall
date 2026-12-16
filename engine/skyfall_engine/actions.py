"""The one action type every model adapter produces and the host executes.

Coordinates are fractions of the frame the model saw (0.0 to 1.0, origin
top-left). The host maps them to screen points, so no pixel unit leaks across
the engine/host boundary.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

Kind = Literal["click", "write", "key", "scroll", "drag", "wait", "answer", "open_app", "open_url", "point", "note"]


@dataclass(frozen=True)
class Action:
    kind: Kind
    # click / scroll / drag start
    x: float | None = None
    y: float | None = None
    # drag end
    x2: float | None = None
    y2: float | None = None
    button: Literal["left", "right"] = "left"
    count: int = 1  # 2 = double click
    # write / answer; the app name or address for open_app / open_url;
    # for click, optional text to type straight after the click
    text: str | None = None
    press_enter: bool = False
    # key: a combo such as "cmd+space" or a single key such as "return"
    keys: str | None = None
    # scroll
    direction: Literal["up", "down", "left", "right"] | None = None
    amount: int = 3
    # wait
    seconds: float = 0.0
    # what the model said it was targeting; shown in the HUD and used by the safety gate
    element: str | None = None
    extra: dict = field(default_factory=dict)

    def to_wire(self) -> dict:
        """JSON-ready dict with unset fields dropped."""
        defaults = Action(kind=self.kind)
        return {
            k: v
            for k, v in asdict(self).items()
            if k == "kind" or v != getattr(defaults, k)
        }

    def describe(self) -> str:
        """Short human-readable line for the HUD and logs."""
        target = f" {self.element}" if self.element else ""
        match self.kind:
            case "click":
                verb = {1: "Click", 2: "Double-click"}.get(self.count, "Click")
                if self.button == "right":
                    verb = "Right-click"
                typed = f" and type {self.text!r}" if self.text else ""
                return f"{verb}{target}{typed}" + (" then Enter" if self.text and self.press_enter else "")
            case "point":
                return f"Point at{target or ' this'}" + (f": {self.text}" if self.text else "")
            case "note":
                return f"Note on{target or ' the screen'}: {self.text}"
            case "open_app":
                return f"Open {self.text}"
            case "open_url":
                return f"Open {self.text}"
            case "write":
                return f"Type {self.text!r}" + (" then Enter" if self.press_enter else "")
            case "key":
                return f"Press {self.keys}"
            case "scroll":
                return f"Scroll {self.direction}"
            case "drag":
                return f"Drag{target}"
            case "wait":
                return f"Wait {self.seconds:g}s"
            case "answer":
                return f"Done: {self.text}"
        return self.kind


class ActionError(ValueError):
    """The model's output could not be turned into a valid Action."""
