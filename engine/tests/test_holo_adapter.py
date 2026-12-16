from skyfall_engine.adapters import holo


def test_parse_plain_json():
    assert holo.parse_point('{"x":519,"y":205}') == (519, 205)


def test_parse_with_surrounding_text_and_spacing():
    assert holo.parse_point('Sure.\n```json\n{ "x": 12, "y": 990 }\n```') == (12, 990)


def test_parse_truncated_object_falls_back_to_regex():
    assert holo.parse_point('{"x": 400, "y": 250') == (400, 250)


def test_parse_rejects_out_of_range_and_garbage():
    assert holo.parse_point('{"x": 1400, "y": 20}') is None
    assert holo.parse_point("I cannot find it") is None
    assert holo.parse_point("") is None


def test_to_pixels_matches_documented_example():
    # H Company docs: (932, 880) on a 1440 x 900 screenshot is pixel (1342, 792).
    assert holo.to_pixels((932, 880), 1440, 900) == (1342, 792)


def test_prompt_contains_schema_and_target():
    p = holo.localization_prompt("the Save button")
    assert p.endswith("Your target is:\nthe Save button")
    assert "'maximum': 1000" in p


# --- agent tool calls -------------------------------------------------------

import pytest  # noqa: E402

from skyfall_engine.actions import ActionError  # noqa: E402

CLICK = """Planning the next step.
</think>

<tool_call>
<function=click>
<parameter=element>
Notes icon in the Dock
</parameter>
<parameter=x>
512
</parameter>
<parameter=y>
960
</parameter>
</function>
</tool_call>"""


def test_parse_click_after_thinking():
    a = holo.parse_action(CLICK)
    assert (a.kind, a.x, a.y, a.count, a.button) == ("click", 0.512, 0.96, 1, "left")
    assert a.element == "Notes icon in the Dock"
    assert a.to_wire() == {"kind": "click", "x": 0.512, "y": 0.96, "element": "Notes icon in the Dock"}


def test_double_and_right_click():
    body = "<tool_call>\n<function={}>\n<parameter=x>\n1\n</parameter>\n<parameter=y>\n2\n</parameter>\n</function>\n</tool_call>"
    assert holo.parse_action(body.format("double_click")).count == 2
    assert holo.parse_action(body.format("right_click")).button == "right"


def test_write_multiline_and_enter():
    a = holo.parse_action(
        "<tool_call>\n<function=write>\n<parameter=content>\nmilk\neggs\n</parameter>\n"
        "<parameter=press_enter>\ntrue\n</parameter>\n</function>\n</tool_call>"
    )
    assert (a.kind, a.text, a.press_enter) == ("write", "milk\neggs", True)


def test_key_is_normalised(mac):
    a = holo.parse_action("<tool_call>\n<function=key>\n<parameter=keys>\nCmd + Space\n</parameter>\n</function>\n</tool_call>")
    assert a.keys == "cmd+space"


def test_truncated_call_still_parses():
    # Generation stopped at the token limit before the closing tags.
    a = holo.parse_action("<tool_call>\n<function=answer>\n<parameter=content>\nDone.\n</parameter>\n")
    assert (a.kind, a.text) == ("answer", "Done.")


def test_scroll_clamps_amount():
    a = holo.parse_action(
        "<tool_call>\n<function=scroll>\n<parameter=x>\n500\n</parameter>\n<parameter=y>\n500\n</parameter>\n"
        "<parameter=direction>\ndown\n</parameter>\n<parameter=amount>\n99\n</parameter>\n</function>\n</tool_call>"
    )
    assert (a.direction, a.amount) == ("down", 10)


@pytest.mark.parametrize(
    "text",
    [
        "I will click the button.",
        "<tool_call>\n<function=click>\n<parameter=x>\n1200\n</parameter>\n<parameter=y>\n5\n</parameter>\n</function>\n</tool_call>",
        "<tool_call>\n<function=click>\n<parameter=x>\n10\n</parameter>\n</function>\n</tool_call>",
        "<tool_call>\n<function=launch_missiles>\n</function>\n</tool_call>",
    ],
)
def test_bad_output_raises(text):
    with pytest.raises(ActionError):
        holo.parse_action(text)


def test_describe():
    assert holo.parse_action(CLICK).describe() == "Click Notes icon in the Dock"


def _c(fn, **params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function={fn}>\n{body}</function>\n</tool_call>"


def test_compound_tools_parse():
    a = holo.parse_action(_c("open_app", name="Notes"))
    assert (a.kind, a.text, a.describe()) == ("open_app", "Notes", "Open Notes")
    a = holo.parse_action(_c("open_url", url="https://wikipedia.org"))
    assert (a.kind, a.text) == ("open_url", "https://wikipedia.org")
    a = holo.parse_action(_c("click_and_write", element="Search field", x=500, y=40, content="cats", press_enter="true"))
    assert (a.kind, a.x, a.text, a.press_enter) == ("click", 0.5, "cats", True)
    assert a.describe() == "Click Search field and type 'cats' then Enter"


@pytest.mark.parametrize("call", [_c("open_app", name="../../bin/sh"), _c("open_url", url="file:///etc/passwd"), _c("open_url", url="javascript:alert(1)"), _c("open_app", name="")])
def test_compound_tools_reject_unsafe_arguments(call):
    with pytest.raises(ActionError):
        holo.parse_action(call)


def test_nothing_is_batched_after_opening_an_app():
    assert len(holo.parse_batch(_c("open_app", name="Notes") + _c("write", content="milk"))) == 1


def test_point_packed_into_one_coordinate_field():
    text = "<tool_call>\n<function=click>\n<parameter=x>\n[100, 960]\n</parameter>\n</function>\n</tool_call>"
    a = holo.parse_action(text)
    assert a.kind == "click" and abs(a.x - 0.1) < 1e-6 and abs(a.y - 0.96) < 1e-6


def test_cut_off_answer_keeps_its_text_but_cut_off_click_is_rejected():
    a = holo.parse_action("<tool_call>\n<function=answer>\n<parameter=content>\nAmoebic dysentery is an infection")
    assert a.kind == "answer" and a.text == "Amoebic dysentery is an infection"
    with pytest.raises(ActionError):
        holo.parse_action("<tool_call>\n<function=click>\n<parameter=x>\n100\n</parameter>\n<parameter=y>\n9")


def test_notes_move_out_of_calls_and_onto_the_newest_observation():
    from PIL import Image

    from skyfall_engine.policy import HoloPolicy

    pol = HoloPolicy()
    pol.reset("research x")
    frame = Image.new("RGB", (8, 8))
    pol._append_observation(frame)
    args = {"x": "500", "y": "500", "direction": "down", "note": "It is caused by\n a parasite."}
    assert pol._take_notes([("scroll", args, None)]) == ["It is caused by a parasite."]
    assert pol.saved_notes == ["It is caused by a parasite."]
    assert pol._take_notes([("scroll", {"note": "It is caused by a parasite."}, None)]) == []  # no duplicates
    pol._append_observation(frame)
    obs = [m for m in pol._messages if isinstance(m["content"], list)]
    assert "caused by a parasite" in obs[-1]["content"][0]["text"]
    assert "caused by a parasite" not in obs[0]["content"][0]["text"]
    a = holo.parse_action("<tool_call>\n<function=scroll>\n<parameter=x>\n500\n</parameter>\n<parameter=y>\n500\n</parameter>\n<parameter=direction>\ndown\n</parameter>\n<parameter=note>\nfact\n</parameter>\n</function>\n</tool_call>")
    assert a.kind == "scroll"


def test_answer_written_without_a_parameter_tag():
    a = holo.parse_action("<tool_call>\n<function=answer>\nIt is an infection.\n</parameter>\n</function>\n</tool_call>")
    assert a.kind == "answer" and a.text == "It is an infection."


def test_point_highlights_without_acting():
    a = holo.parse_action("<tool_call>\n<function=point>\n<parameter=element>\nShare button\n</parameter>\n<parameter=x>\n900\n</parameter>\n<parameter=y>\n80\n</parameter>\n<parameter=label>\nShare is here\n</parameter>\n</function>\n</tool_call>")
    assert (a.kind, a.text, a.element) == ("point", "Share is here", "Share button")
    assert a.to_wire()["kind"] == "point" and "Point at" in a.describe()


def test_lone_bracketed_coordinate():
    a = holo.parse_action("<tool_call>\n<function=click>\n<parameter=x>\n85\n</parameter>\n<parameter=y>\n[192]\n</parameter>\n</function>\n</tool_call>")
    assert a.kind == "click" and abs(a.y - 0.192) < 1e-6


def test_points_split_or_misplaced_across_the_coordinate_fields_are_still_read():
    from skyfall_engine.adapters.holo import to_action

    split = to_action("click", {"element": "Send", "x": "[1000", "y": "125]"})
    assert (split.x, split.y) == (1.0, 0.125)
    in_y = to_action("click", {"element": "Send", "y": "[500, 250]"})
    assert (in_y.x, in_y.y) == (0.5, 0.25)
    in_x = to_action("click", {"element": "Send", "x": "[500, 250]"})
    assert (in_x.x, in_x.y) == (0.5, 0.25)


def test_note_call_becomes_a_note_action_and_must_have_text():
    import pytest

    from skyfall_engine.actions import ActionError
    from skyfall_engine.adapters.holo import to_action

    note = to_action("note", {"element": "Dark mode switch", "x": "900", "y": "250", "text": "Turns  on\ndark mode."})
    assert (note.kind, note.x, note.y, note.text) == ("note", 0.9, 0.25, "Turns on dark mode.")
    assert note.describe() == "Note on Dark mode switch: Turns on dark mode."
    with pytest.raises(ActionError):
        to_action("note", {"element": "x", "x": "1", "y": "1", "text": "  "})


def test_controls_are_listed_by_number_and_a_number_becomes_a_click_on_that_control():
    import pytest

    from skyfall_engine import elements
    from skyfall_engine.actions import ActionError
    from skyfall_engine.adapters.holo import ELEMENT_TOOLS, TOOLS
    from skyfall_engine.policy import HoloPolicy

    wire = [
        {"role": "button", "label": "Save", "x": 0.8, "y": 0.5, "w": 0.1, "h": 0.04},
        {"role": "text field", "label": "Name", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.04},
        {"role": "button", "label": "Save", "x": 0.8, "y": 0.5, "w": 0.1, "h": 0.04},  # reported twice
        {"role": "button", "label": "Off screen", "x": 1.2, "y": 0.5, "w": 0.1, "h": 0.04},
        {"role": "button", "x": "wide"},  # malformed
        "nonsense",
    ]
    found = elements.from_wire(wire)
    assert [e.name for e in found] == ['text field "Name"', 'button "Save"']  # reading order, without the bad ones
    assert elements.listing(found) == 'Controls on this screen, by number:\n#1 text field "Name" at (250, 220)\n#2 button "Save" at (850, 520)\n'
    assert elements.from_wire(None) == [] and elements.listing([]) == ""
    toggle = elements.from_wire([{"role": "checkbox", "label": "Dark mode", "x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1, "state": "on"}])
    assert elements.listing(toggle).splitlines()[1] == '#1 checkbox "Dark mode" (on) at (550, 550)'
    assert len(elements.from_wire([{"role": "button", "label": str(i), "x": 0.5, "y": i / 200, "w": 0.01, "h": 0.004} for i in range(150)])) == elements.MAX_ELEMENTS

    on = HoloPolicy("x", use_elements=True)
    assert on.tools == TOOLS + ELEMENT_TOOLS and "numbered list" in on.system_prompt
    on.set_elements(found)
    call = lambda name, **args: [(name, args, holo.to_action(name, {k: str(v) for k, v in args.items()}))]  # noqa: E731
    press = on._resolve(call("press", number=2))[0][2]
    assert (press.kind, round(press.x, 3), round(press.y, 3), press.element, press.extra) == ("click", 0.85, 0.52, 'button "Save"', {})
    typed = on._resolve(call("type_in", number="#1", content="Robin", press_enter="true"))[0][2]
    assert (typed.text, typed.press_enter, round(typed.x, 3), typed.element) == ("Robin", True, 0.25, 'text field "Name"')
    with pytest.raises(ActionError, match="no control #9"):
        on._resolve(call("press", number=9))
    with pytest.raises(ActionError):
        holo.to_action("press", {"number": "the save button"})

    # Off by default: the same tools and prompt as before, and a list from the host is ignored.
    off = HoloPolicy("x")
    off.set_elements(found)
    assert off.tools == TOOLS and off.system_prompt == holo.SYSTEM_PROMPT and off._elements == []
