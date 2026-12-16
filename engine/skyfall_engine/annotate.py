"""Where to put a note on the screen.

The model says what to write and what it is about. Finding a clear patch of screen for the
note is a layout problem a small model does badly, so it is done here, from the screenshot:
the place nearest the thing that covers the least content and no other note.

Everything is in fractions of the screen (0 to 1, origin top-left), like actions.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

Box = tuple[float, float, float, float]  # x, y, width, height

NOTE_WIDTH = 0.19  # of the screen's width: about 270 points on a 13-inch display
CHARS_PER_LINE = 36  # what fits in that width at the note's font size
MAX_LINES = 7
MAX_CHARS = CHARS_PER_LINE * MAX_LINES
_LINE, _PADDING = 0.021, 0.024  # of the screen's height
_MARGIN = 0.012  # kept clear at the screen's edges
_KEEP_CLEAR = 0.035  # around the thing itself, so the note never covers what it explains
_GRID = 1280  # wider screenshots are shrunk to this before they are examined; fine detail must survive
_STEP = 1 / 64
_INK = 12  # how much two neighbouring pixels must differ (of 255) to count as content
_DISTANCE_COST = 0.55  # how much being far from the thing weighs against covering content


def note_size(text: str) -> tuple[float, float]:
    """The room a note needs. The app measures the real text; this is close enough to place it."""
    lines = max(1, min(MAX_LINES, math.ceil(len(text) / CHARS_PER_LINE)))
    return NOTE_WIDTH, lines * _LINE + _PADDING


def _ink(frame: Image.Image) -> np.ndarray:
    """Summed-area table of where the screenshot has content: text, icons, edges."""
    grey_image = frame.convert("L")
    if frame.width > _GRID:
        grey_image = grey_image.resize((_GRID, max(1, round(_GRID * frame.height / frame.width))))
    grey = np.asarray(grey_image, dtype=np.int16)
    height, width = grey.shape
    ink = np.zeros(grey.shape, dtype=np.float64)
    ink[:, 1:] += np.abs(np.diff(grey, axis=1)) > _INK
    ink[1:, :] += np.abs(np.diff(grey, axis=0)) > _INK
    table = np.zeros((height + 1, width + 1))
    table[1:, 1:] = np.minimum(ink, 1).cumsum(0).cumsum(1)
    return table


def _covered(table: np.ndarray, box: Box) -> float:
    """The share of a box that has content under it."""
    rows, cols = table.shape[0] - 1, table.shape[1] - 1
    x0, x1 = int(box[0] * cols), max(int(box[0] * cols) + 1, math.ceil((box[0] + box[2]) * cols))
    y0, y1 = int(box[1] * rows), max(int(box[1] * rows) + 1, math.ceil((box[1] + box[3]) * rows))
    x1, y1 = min(x1, cols), min(y1, rows)
    total = table[y1, x1] - table[y0, x1] - table[y1, x0] + table[y0, x0]
    return float(total) / max(1, (x1 - x0) * (y1 - y0))


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _gap(box: Box, point: tuple[float, float], aspect: float) -> float:
    """Distance from a point to the nearest part of a box, in screen widths."""
    dx = max(box[0] - point[0], 0, point[0] - (box[0] + box[2]))
    dy = max(box[1] - point[1], 0, point[1] - (box[1] + box[3])) / aspect
    return math.hypot(dx, dy)


def place(frame: Image.Image, anchor: tuple[float, float], text: str, taken: list[Box] | tuple[Box, ...] = ()) -> Box:
    """The box for a note about the thing at `anchor`, avoiding the boxes in `taken`."""
    width, height = note_size(text)
    table = _ink(frame)
    aspect = frame.width / frame.height
    keep = _KEEP_CLEAR
    around = (anchor[0] - keep, anchor[1] - keep * aspect, 2 * keep, 2 * keep * aspect)
    best, best_cost = None, math.inf
    y = _MARGIN
    while y + height <= 1 - _MARGIN:
        x = _MARGIN
        while x + width <= 1 - _MARGIN:
            box = (x, y, width, height)
            if not _overlap(box, around) and not any(_overlap(box, other) for other in taken):
                cost = _covered(table, box) + _DISTANCE_COST * _gap(box, anchor, aspect)
                if cost < best_cost:
                    best, best_cost = box, cost
            x += _STEP
        y += _STEP * aspect
    if best is None:  # the screen is full of notes: put it beside the thing regardless
        x = min(max(anchor[0] + keep, _MARGIN), 1 - _MARGIN - width)
        y = min(max(anchor[1] + keep * aspect, _MARGIN), 1 - _MARGIN - height)
        best = (x, y, width, height)
    return tuple(round(v, 4) for v in best)
