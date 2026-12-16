"""One real step with the real model. Downloads several GB the first time.

Only with SKYFALL_MODEL_TESTS=1. Uses this computer's default model, or SKYFALL_MODEL.
"""

import os
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

if os.environ.get("SKYFALL_MODEL_TESTS") != "1":
    pytest.skip("set SKYFALL_MODEL_TESTS=1 to run", allow_module_level=True)

from skyfall_engine.policy import default_model, make_policy  # noqa: E402

BUTTONS = {"Cancel": (760, 500, 880, 540), "Save": (900, 500, 1020, 540), "Help": (260, 500, 380, 540)}


def screenshot() -> Image.Image:
    image = Image.new("RGB", (1280, 800), "#d8dde3")
    draw = ImageDraw.Draw(image)
    draw.rectangle((240, 180, 1040, 560), fill="white", outline="#888888")
    draw.text((260, 200), "Save changes to the document?", fill="black", font=ImageFont.load_default(28))
    for name, box in BUTTONS.items():
        draw.rounded_rectangle(box, 6, fill="#f2f2f2", outline="#777777")
        draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), name, fill="black", font=ImageFont.load_default(18), anchor="mm")
    return image


@pytest.fixture(scope="module")
def policy():
    policy = make_policy(os.environ.get("SKYFALL_MODEL") or default_model())
    policy.load()
    yield policy
    if close := getattr(policy, "close", None):
        close()


@pytest.mark.parametrize("name", ["Save", "Help"])
def test_clicks_the_button_it_is_told_to(policy, name):
    policy.reset(f"Click the {name} button")
    start = time.monotonic()
    out = policy.step(screenshot())
    print(f"{name}: {time.monotonic() - start:.1f} s, {out.raw!r}")
    action = out.actions[0]
    left, top, right, bottom = BUTTONS[name]
    assert action.kind == "click"
    assert left <= action.x * 1280 <= right and top <= action.y * 800 <= bottom
