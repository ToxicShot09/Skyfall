"""Prompt and output conventions for H Company's Holo3.1 models.

Source: https://hub.hcompany.ai/models-api/element-localization and
https://hub.hcompany.ai/models-api/build-an-agent/core-concepts

Holo returns integer coordinates in [0, 1000], normalised to the image it was
sent, origin top-left. Scale against the same image that was sent.
"""

from __future__ import annotations

import json
import re

# JSON schema Holo was trained to see in the localization prompt. This is the
# output of `VisualLocalizerOutput.model_json_schema()` from H Company's docs,
# written out so the engine does not need pydantic.
LOCALIZER_SCHEMA = {
    "properties": {
        "x": {
            "description": "X coordinate as integer in [0, 1000]",
            "maximum": 1000,
            "minimum": 0,
            "title": "X",
            "type": "integer",
        },
        "y": {
            "description": "Y coordinate as integer in [0, 1000]",
            "maximum": 1000,
            "minimum": 0,
            "title": "Y",
            "type": "integer",
        },
    },
    "required": ["x", "y"],
    "title": "VisualLocalizerOutput",
    "type": "object",
}


def localization_prompt(element: str) -> str:
    """The single-call grounding prompt. Use with thinking off, temperature 0."""
    return (
        "Localize an element on the GUI image according to the provided target "
        "and output a click position.\n"
        f" * You must output a valid JSON following the format: {LOCALIZER_SCHEMA}\n"
        f" Your target is:\n{element}"
    )


_POINT_RE = re.compile(r'"x"\s*:\s*(-?\d+)\s*,\s*"y"\s*:\s*(-?\d+)')


def parse_point(text: str) -> tuple[int, int] | None:
    """Extract (x, y) in [0, 1000] from model output, or None if absent.

    Tolerates text around the JSON object, since local decoding is not
    schema-constrained.
    """
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            x, y = int(obj["x"]), int(obj["y"])
            if 0 <= x <= 1000 and 0 <= y <= 1000:
                return x, y
            return None
        except (ValueError, KeyError, TypeError):
            pass
    m = _POINT_RE.search(text)
    if m:
        x, y = int(m.group(1)), int(m.group(2))
        if 0 <= x <= 1000 and 0 <= y <= 1000:
            return x, y
    return None


def to_pixels(point: tuple[int, int], width: int, height: int) -> tuple[int, int]:
    """Scale a [0, 1000] point to pixel coordinates of a width x height image."""
    x, y = point
    return int(x / 1000 * width), int(y / 1000 * height)


# --- Agent loop (function calling) -----------------------------------------
#
# Holo3.1 takes OpenAI-style tool schemas through its chat template and replies
# in the template's native form:
#
#   <tool_call>
#   <function=click>
#   <parameter=x>
#   512
#   </parameter>
#   </function>
#   </tool_call>
#
# `click`, `write` and `answer` are the tool names in H Company's docs. The
# rest are Skyfall's desktop additions, declared the same way.

from skyfall_engine import annotate, platforms  # noqa: E402
from skyfall_engine.actions import Action, ActionError  # noqa: E402


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


_X = {"type": "integer", "description": "X coordinate as integer in [0, 1000]"}
_Y = {"type": "integer", "description": "Y coordinate as integer in [0, 1000]"}
_ELEMENT = {"type": "string", "description": "Detailed description of the target UI element"}

_NOTE = {
    "type": "string",
    "description": "What the screen you are about to scroll away from says that matters for the task, "
    "in one or two sentences, using only facts visible on it. Write 'nothing' if it has none.",
}

def build_tools(os: platforms.OSProfile) -> list[dict]:
    """The tool definitions, worded for one operating system."""
    return [
        _tool("click", "Click at (x, y) coordinates", {"element": _ELEMENT, "x": _X, "y": _Y}, ["element", "x", "y"]),
        _tool("double_click", "Double-click at (x, y) coordinates", {"element": _ELEMENT, "x": _X, "y": _Y}, ["element", "x", "y"]),
        _tool("right_click", "Right-click at (x, y) coordinates to open a context menu", {"element": _ELEMENT, "x": _X, "y": _Y}, ["element", "x", "y"]),
        _tool(
            "write",
            "Type text into the field that already has keyboard focus, shown by a cursor or highlight. If no field is focused, use click_and_write",
            {
                "content": {"type": "string", "description": "Content to write"},
                "press_enter": {"type": "boolean", "description": "Whether to press Enter after typing"},
            },
            ["content"],
        ),
        _tool(
            "key",
            f"Press a key or a keyboard shortcut on {os.system}",
            {"keys": {"type": "string", "description": f"Key or combination joined by '+', e.g. {os.key_examples}"}},
            ["keys"],
        ),
        _tool(
            "scroll",
            "Scroll at (x, y) coordinates",
            {
                "note": _NOTE,
                "x": _X,
                "y": _Y,
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                "amount": {"type": "integer", "description": "Number of scroll steps, 1 to 10"},
            },
            ["note", "x", "y", "direction"],
        ),
        _tool(
            "drag",
            "Press at (x, y), drag to (x2, y2) and release",
            {
                "element": _ELEMENT,
                "x": _X,
                "y": _Y,
                "x2": {"type": "integer", "description": "End X coordinate as integer in [0, 1000]"},
                "y2": {"type": "integer", "description": "End Y coordinate as integer in [0, 1000]"},
            },
            ["x", "y", "x2", "y2"],
        ),
        _tool(
            "click_and_write",
            "Click a text field at (x, y) and then type into it, in one step. A one-line field's earlier text is replaced",
            {
                "element": _ELEMENT,
                "x": _X,
                "y": _Y,
                "content": {"type": "string", "description": "Content to write"},
                "press_enter": {"type": "boolean", "description": "Whether to press Enter after typing"},
            },
            ["element", "x", "y", "content"],
        ),
        _tool(
            "point",
            "Show the user where something is by drawing a highlight on it, without clicking it",
            {
                "element": _ELEMENT,
                "x": _X,
                "y": _Y,
                "label": {"type": "string", "description": "A few words shown next to the highlight"},
            },
            ["element", "x", "y"],
        ),
        _tool(
            "note",
            "Write a short note on the screen beside one particular thing, to explain it to the user; x and y are where that thing is. Notes stay up, so call it once for each thing",
            {
                "element": _ELEMENT,
                "x": _X,
                "y": _Y,
                "text": {"type": "string", "description": "The note, one or two short sentences"},
            },
            ["element", "x", "y", "text"],
        ),
        _tool("open_app", f"Open a {os.system} application, or switch to it if it is already running", {"name": {"type": "string", "description": f"Application name, e.g. {os.app_examples}"}}, ["name"]),
        _tool("open_url", "Open a web address in the default browser", {"url": {"type": "string", "description": "Full address starting with https://"}}, ["url"]),
        _tool("answer", "Provide a final answer", {"content": {"type": "string", "description": "The answer content"}}, ["content"]),
    ]


def build_system_prompt(os: platforms.OSProfile) -> str:
    return (
        f"You are Skyfall, an assistant that operates the user's {os.computer} for them. "
        "You see the screen as screenshots and act through the provided functions, one function call per step. "
        f"The computer runs {os.system}: {os.shortcut_rule}. "
        "The screenshot is taken after the screen has finished updating, so do not wait for things to load. "
        f"To launch or switch to an app, call open_app instead of using {os.launcher}. To visit a website, call open_url. "
        "To type into a field that is not focused, call click_and_write. "
        "When the user asks where something is or how to find it, call point to highlight it instead of clicking it. "
        "When the user asks you to label or annotate things on the screen, or to explain them with notes, call note once for each thing, giving the x and y of that thing itself, then answer. To summarise or describe the screen, just answer in words. "
        "Before each function call, state your reasoning in one short sentence of at most 15 words. "
        "A page often continues below the screen: to report on a whole page, scroll to its end first. "
        "You only see the latest screenshot: the note in each scroll call is all you keep from earlier screens. "
        "When the task is complete, or cannot be completed, call answer with a short report. "
        "In a report on something you read, use only your notes and the current screen, and say where it came from."
    )


TOOLS = build_tools(platforms.CURRENT)
SYSTEM_PROMPT = build_system_prompt(platforms.CURRENT)

# Offered only when the host lists the controls on screen (see elements.py).
_NUMBER = {"type": "integer", "description": "The control's number in the list for this screen"}
ELEMENT_TOOLS = [
    _tool("press", "Press a control from the numbered list: a button, link, tab, checkbox or menu item", {"number": _NUMBER}, ["number"]),
    _tool(
        "type_in",
        "Type into a text field from the numbered list. A one-line field's earlier text is replaced",
        {
            "number": _NUMBER,
            "content": {"type": "string", "description": "Content to write"},
            "press_enter": {"type": "boolean", "description": "Whether to press Enter after typing"},
        },
        ["number", "content"],
    ),
]
ELEMENT_PROMPT = (
    " Each screenshot comes with a numbered list of the controls on it. When the control you want is in the list, "
    "use press or type_in with its number instead of coordinates: it cannot miss. "
    "The numbers change with every screenshot. For anything not in the list, use coordinates as usual."
)

# What a reply starts with when it goes straight to a tool call.
CALL_OPEN = "<tool_call>\n<function="

_CALL_RE = re.compile(r"<function=([\w-]+)>(.*?)(?:</function>|\Z)", re.S)
_PARAM_RE = re.compile(r"<parameter=([\w-]+)>\n?(.*?)\n?</parameter>", re.S)


def strip_thinking(text: str) -> str:
    """Drop the reasoning block. The template opens <think> itself, so only the close tag may appear."""
    return text.split("</think>")[-1].strip()


_OPEN_CONTENT_RE = re.compile(r"<parameter=content>\n?(.*)\Z", re.S)


def _args(name: str, body: str) -> dict[str, str]:
    args = {k: v.strip() for k, v in _PARAM_RE.findall(body)}
    if name == "answer" and "content" not in args:
        # A long answer can be cut off by the length limit; keep what was written.
        # Only for answers: a cut-off coordinate must never be acted on.
        m = _OPEN_CONTENT_RE.search(body)
        # The model also sometimes writes the answer with no parameter tag at all.
        text = m.group(1) if m else re.sub(r"</?parameter[^>]*>", "", body)
        if text.strip():
            args["content"] = text.strip()
    return args


def parse_tool_call(text: str) -> tuple[str, dict[str, str]]:
    """Return (function name, raw string arguments) for the first tool call in `text`."""
    m = _CALL_RE.search(strip_thinking(text))
    if not m:
        raise ActionError(f"no tool call in model output: {text[-200:]!r}")
    return m.group(1), _args(m.group(1), m.group(2))


_NUM = r"-?\d+(?:\.\d+)?"
_LONE_RE = re.compile(rf"^\s*[\[(]?\s*({_NUM})\s*,?\s*[\])]?\s*$")
_PAIR_RE = re.compile(rf"^\D*({_NUM})\D+({_NUM})\D*$")


def _coord(args: dict[str, str], key: str) -> float:
    raw = args.get(key)
    # The model sometimes puts the whole point in the x field: "[100, 960]".
    # Or in the y field with no x at all.
    partner = args.get(("y" if key.startswith("x") else "x") + key[1:], "")
    pair = _PAIR_RE.match(raw if raw is not None else partner)
    if pair:
        raw = pair.group(1 if key.startswith("x") else 2)
    if raw is None:
        raise ActionError(f"missing coordinate {key!r}")
    # A lone number in brackets, "[192]", is still just that number, and so is half of a
    # point split across both fields: x "[1080" and y "125]".
    if lone := _LONE_RE.match(raw):
        raw = lone.group(1)
    try:
        v = float(raw)
    except ValueError:
        raise ActionError(f"coordinate {key!r} is not a number: {raw!r}") from None
    if not 0 <= v <= 1000:
        raise ActionError(f"coordinate {key!r} out of range: {v}")
    return v / 1000


def to_action(name: str, args: dict[str, str]) -> Action:
    """Convert a parsed Holo tool call into a Skyfall Action."""
    element = args.get("element") or None
    match name:
        case "click" | "double_click" | "right_click":
            return Action(
                "click",
                x=_coord(args, "x"),
                y=_coord(args, "y"),
                count=2 if name == "double_click" else 1,
                button="right" if name == "right_click" else "left",
                element=element,
            )
        case "click_and_write":
            if "content" not in args:
                raise ActionError("click_and_write needs content")
            return Action(
                "click",
                x=_coord(args, "x"),
                y=_coord(args, "y"),
                text=args["content"],
                press_enter=args.get("press_enter", "").lower() == "true",
                element=element,
            )
        case "open_app":
            name = args.get("name", "").strip()
            if not name or "/" in name or len(name) > 80:
                raise ActionError(f"open_app needs a plain application name, got {name!r}")
            return Action("open_app", text=name)
        case "open_url":
            url = args.get("url", "").strip()
            if not url.lower().startswith(("https://", "http://")) or any(c.isspace() for c in url):
                raise ActionError(f"open_url needs an http(s) address, got {url!r}")
            return Action("open_url", text=url)
        case "write":
            if "content" not in args:
                raise ActionError("write needs content")
            return Action("write", text=args["content"], press_enter=args.get("press_enter", "").lower() == "true")
        case "key":
            keys = args.get("keys", "").strip().lower().replace(" ", "")
            if not keys:
                raise ActionError("key needs keys")
            return Action("key", keys=platforms.action_keys(keys))
        case "scroll":
            direction = args.get("direction", "").lower()
            if direction not in ("up", "down", "left", "right"):
                raise ActionError(f"bad scroll direction: {direction!r}")
            try:
                amount = max(1, min(10, int(float(args.get("amount", "3")))))
            except ValueError:
                amount = 3
            return Action("scroll", x=_coord(args, "x"), y=_coord(args, "y"), direction=direction, amount=amount)
        case "drag":
            return Action("drag", x=_coord(args, "x"), y=_coord(args, "y"), x2=_coord(args, "x2"), y2=_coord(args, "y2"), element=element)
        case "wait":
            try:
                seconds = max(0.0, min(5.0, float(args.get("seconds", "1"))))
            except ValueError:
                seconds = 1.0
            return Action("wait", seconds=seconds)
        case "point":
            return Action("point", x=_coord(args, "x"), y=_coord(args, "y"), element=element, text=(args.get("label") or "")[:80] or None)
        case "press" | "type_in":
            try:
                number = int(float(str(args.get("number", "")).strip().lstrip("#")))
            except ValueError:
                raise ActionError(f"{name} needs a number from the list, got {args.get('number')!r}") from None
            if name == "type_in" and "content" not in args:
                raise ActionError("type_in needs content")
            # Where the control is gets filled in by the policy, which holds this screen's list.
            return Action(
                "click",
                text=args.get("content") if name == "type_in" else None,
                press_enter=name == "type_in" and args.get("press_enter", "").lower() == "true",
                extra={"number": number},
            )
        case "note":
            text = " ".join((args.get("text") or args.get("label") or "").split())
            if not text:
                raise ActionError("note needs text")
            return Action("note", x=_coord(args, "x"), y=_coord(args, "y"), element=element, text=text[: annotate.MAX_CHARS])
        case "answer":
            return Action("answer", text=args.get("content", ""))
    raise ActionError(f"unknown function: {name!r}")


def parse_action(text: str) -> Action:
    return to_action(*parse_tool_call(text))


MAX_BATCH = 4
_POINTER = ("click", "drag", "scroll")
_SWITCHES_APP = ("open_app", "open_url")


def parse_tool_calls(text: str) -> list[tuple[str, dict[str, str]]]:
    """Every tool call in `text`, in order. Raises if there is none."""
    calls = [(m.group(1), _args(m.group(1), m.group(2))) for m in _CALL_RE.finditer(strip_thinking(text))]
    if not calls:
        raise ActionError(f"no tool call in model output: {text[-200:]!r}")
    return calls


def parse_batch(text: str) -> list[tuple[str, dict[str, str], Action]]:
    """The calls from one reply that are safe to run back to back without a fresh look at the screen.

    The first call must be valid. After it, the batch is cut at the first call that
    - uses coordinates (it was aimed at a screen that earlier calls have since changed),
    - is `answer` (the model has not yet seen whether its actions worked), or
    - cannot be parsed.
    """
    calls = parse_tool_calls(text)
    name, args = calls[0]
    batch = [(name, args, to_action(name, args))]
    if batch[0][2].kind == "answer":
        return batch
    for name, args in calls[1:MAX_BATCH]:
        try:
            action = to_action(name, args)
        except ActionError:
            break
        if action.kind in _POINTER or action.kind == "answer":
            break
        if batch[-1][2].kind in _SWITCHES_APP:
            break  # a new app or page is loading; look before acting in it
        batch.append((name, args, action))
    return batch
