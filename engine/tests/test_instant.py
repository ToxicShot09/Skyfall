from skyfall_engine import instant
from skyfall_engine.actions import Action


def one(text, **kw):
    got = instant.match(text, **kw)
    assert got is not None and len(got) == 1, (text, got)
    return got[0]


def test_common_commands(mac):
    assert one("Scroll down.") == Action("scroll", x=0.5, y=0.5, direction="down", amount=3)
    assert one("scroll up a bit").amount == 1
    assert one("scroll down 6").amount == 6
    assert one("Please scroll down a lot").amount == 8
    assert one("next tab").keys == "ctrl+tab"
    assert one("Zoom in").keys == "cmd+plus"
    assert one("go back").keys == "cmd+["
    assert one("press cmd+t").keys == "cmd+t"
    assert one("Press command shift T").keys == "cmd+shift+t"
    assert one("press return").keys == "return"
    assert one("hit the escape key").keys == "escape"
    assert one("type hello world").text == "hello world"
    assert one('type "see you at 5, ok"').text == "see you at 5, ok"
    assert one("Open Safari.") == Action("open_app", text="Safari")
    assert one("open system settings").text == "System settings"
    assert one("switch to Slack").text == "Slack"


def test_anything_that_needs_thought_goes_to_the_model():
    for text in (
        "scroll down to the comments",
        "open the first link",
        "open a new document in Pages",
        "open github.com",
        "go to YouTube",
        "press the Send button",
        "press the blue button",
        "type my address into the form",
        "find the cheapest flight",
        "open Safari and search for cats",
        "",
        "again",  # nothing to repeat
    ):
        assert instant.match(text) is None, text


def test_again_and_a_little_more():
    scroll = [Action("scroll", x=0.5, y=0.5, direction="down", amount=6)]
    assert instant.match("again", last=(100.0, scroll), now=110.0) == scroll
    assert instant.match("a little more", last=(100.0, scroll), now=110.0)[0].amount == 3
    assert instant.match("again", last=(100.0, scroll), now=200.0) is None  # too long ago
