import pytest

from skyfall_engine import safety
from skyfall_engine.actions import Action


@pytest.mark.parametrize(
    "action",
    [
        Action("click", x=0.5, y=0.5, element="blue Send button"),
        Action("click", x=0.5, y=0.5, element="Move to Trash menu item"),
        Action("click", x=0.5, y=0.5, element="Place Order"),
        Action("key", keys="cmd+delete"),
        Action("key", keys="shift+cmd+delete"),  # modifier order must not matter
        Action("key", keys="command+q"),
        Action("write", text="sudo rm -rf /tmp/x", press_enter=True),
    ],
)
def test_risky_actions_ask(action, mac):
    assert safety.review(action).decision == "ask"


@pytest.mark.parametrize(
    "action",
    [
        Action("click", x=0.5, y=0.5, element="Notes icon in the Dock"),
        Action("click", x=0.5, y=0.5, element="Sender column header"),  # 'send' only as a whole word
        Action("key", keys="cmd+space"),
        Action("write", text="buy milk and eggs"),  # typed text is not a click target
        Action("scroll", x=0.5, y=0.5, direction="down"),
        Action("answer", text="deleted nothing"),
    ],
)
def test_ordinary_actions_allowed(action):
    assert safety.review(action).decision == "allow"


def test_password_manager_is_denied_but_answer_is_not():
    assert safety.review(Action("click", x=0.1, y=0.1), "1Password 8").decision == "deny"
    assert safety.review(Action("answer", text="x"), "1Password 8").decision == "allow"


def test_compound_actions():
    assert safety.review(Action("open_app", text="1Password")).decision == "deny"
    assert safety.review(Action("open_app", text="Notes")).decision == "allow"
    assert safety.review(Action("open_url", text="https://wikipedia.org")).decision == "allow"
    # click-and-type is fine; adding Enter may send, so it asks
    assert safety.review(Action("click", x=0.5, y=0.5, element="Message field", text="hi")).decision == "allow"
    assert safety.review(Action("click", x=0.5, y=0.5, element="Message field", text="hi", press_enter=True)).decision == "ask"


def test_subscription_buttons_ask_whatever_the_word_form():
    from skyfall_engine.actions import Action
    from skyfall_engine.safety import review

    for label in ("Subscribed button", "Unsubscribing link", "Subscribe"):
        assert review(Action("click", x=0.5, y=0.5, element=label)).decision == "ask"
