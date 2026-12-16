"""Screenshots for the model: wait until the screen is still, then take one at the model's size."""

from __future__ import annotations

import contextlib
import io
import os
import time
from collections.abc import Callable

from PIL import Image, ImageChops

from skyfall_desktop.platform.base import Desktop

# How wide the model's picture is, in pixels. Larger shows more detail and takes longer to read.
FRAME_WIDTH = int(os.environ.get("SKYFALL_FRAME_WIDTH") or 1280)

# Share of the screen that must change to count as "still moving". A blinking caret, a clock
# or a small spinner stays below it.
MOVING_FRACTION = 0.03
_THUMB = (160, 100)
_LEVELS = 10  # how different a pixel must be, out of 255, so compression noise and dithering do not count


def changed_fraction(a: Image.Image, b: Image.Image) -> float:
    """How much of the picture differs between two thumbnails."""
    histogram = ImageChops.difference(a, b).histogram()
    return sum(histogram[_LEVELS:]) / (a.width * a.height)


class Screen:
    def __init__(
        self,
        desktop: Desktop,
        width: int = FRAME_WIDTH,
        # Takes Skyfall's own windows out of the picture for the length of a `with` block.
        out_of_sight: Callable[[], contextlib.AbstractContextManager] = contextlib.nullcontext,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.desktop, self.width, self.out_of_sight, self._clock, self._sleep = desktop, width, out_of_sight, clock, sleep

    def wait_until_settled(self, min_wait: float = 0.08, quiet: float = 0.15, timeout: float = 0.8) -> None:
        """Return once the screen has been still for `quiet` seconds, or after `timeout`.

        `min_wait` covers the gap between an input and the first pixels changing.
        """
        start = self._clock()
        self._sleep(min_wait)
        previous, still_since = None, self._clock()
        while True:
            thumb = self.desktop.grab().convert("L").resize(_THUMB, Image.Resampling.BOX, reducing_gap=2.0)
            now = self._clock()
            if previous is not None and changed_fraction(previous, thumb) >= MOVING_FRACTION:
                still_since = now
            previous = thumb
            if now - still_since >= quiet or now - start >= timeout:
                return
            self._sleep(0.03)

    def frame(self) -> bytes:
        """The settled screen as a JPEG, `width` pixels wide, without Skyfall's own windows."""
        self.wait_until_settled()
        with self.out_of_sight():
            image = self.desktop.grab()
        image = image.convert("RGB")
        if image.width != self.width:
            image = image.resize((self.width, round(image.height * self.width / image.width)), Image.Resampling.LANCZOS, reducing_gap=3.0)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=85)
        return buffer.getvalue()
