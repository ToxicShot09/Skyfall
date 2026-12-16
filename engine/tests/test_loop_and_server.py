"""Loop and server behaviour with a scripted policy and a fake host. No model weights needed."""

import asyncio
import io
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image
from websockets.asyncio.client import connect

from skyfall_engine import platforms, server
from skyfall_engine.actions import Action
from skyfall_engine.loop import Observation, run_task
from skyfall_engine.metrics import MetricsLog
from skyfall_engine.policy import MockPolicy

FRAME = Image.new("RGB", (64, 40), "white")


class FakeHost:
    def __init__(self, approve=True, app="Finder"):
        self.executed, self.asked, self._approve, self.app = [], [], approve, app

    async def observe(self):
        return Observation(FRAME, self.app)

    async def execute(self, action):
        self.executed.append(action)
        return "Done."

    async def settle(self):
        self.settles = getattr(self, "settles", 0) + 1

    async def approve(self, action, reason):
        self.asked.append((action, reason))
        return self._approve

    async def status(self, phase, text):
        pass


def run(script, host, abort=None, max_steps=25):
    async def go():
        ex = ThreadPoolExecutor(1)

        async def model_call(fn, *a):
            return await asyncio.get_running_loop().run_in_executor(ex, fn, *a)

        metrics = MetricsLog(None)
        res = await run_task("t", host, MockPolicy(script, delay_s=0), model_call, metrics, abort or asyncio.Event(), max_steps=max_steps)
        return res, metrics.records

    return asyncio.run(go())


def test_runs_script_to_answer_and_records_timings():
    host = FakeHost()
    res, records = run([Action("key", keys="cmd+space"), Action("write", text="Notes", press_enter=True), Action("answer", text="ok")], host)
    assert (res.outcome, res.answer, res.steps) == ("done", "ok", 4)  # the fourth step is the look-again check
    assert [a.kind for a in host.executed] == ["key", "write"]
    steps, end = records[:-1], records[-1]
    assert all({"frame", "first_token", "action_parsed"} <= r.keys() for r in steps)
    assert "executed" in steps[0] and "executed" not in steps[2]  # answer is not executed
    assert steps[0]["task"] == "t" and steps[0]["did"]
    assert (end["outcome"], end["answer"], end["steps"]) == ("done", "ok", 4)


def test_risky_click_waits_for_approval_and_is_skipped_when_declined():
    host = FakeHost(approve=False)
    res, _ = run([Action("click", x=0.5, y=0.5, element="Send button in Mail"), Action("answer", text="stopped")], host)
    assert len(host.asked) == 1 and "send" in host.asked[0][1]
    assert host.executed == [] and res.outcome == "done"


def test_risky_click_runs_when_approved():
    host = FakeHost(approve=True)
    run([Action("click", x=0.5, y=0.5, element="Delete button"), Action("answer", text="x")], host)
    assert len(host.executed) == 1


def test_denied_app_blocks_without_asking():
    host = FakeHost(app="1Password")
    run([Action("click", x=0.1, y=0.1, element="Vault"), Action("answer", text="x")], host)
    assert host.executed == [] and host.asked == []


def test_abort_before_first_step():
    abort = asyncio.Event()
    abort.set()
    host = FakeHost()
    res, _ = run([Action("key", keys="a")], host, abort)
    assert res.outcome == "aborted" and host.executed == []


def test_step_limit():
    res, _ = run([Action("key", keys="a")], FakeHost(), max_steps=4)
    assert (res.outcome, res.steps) == ("step_limit", 4)


# --- over the wire ----------------------------------------------------------

TOKEN = "t" * 32


def jpeg():
    buf = io.BytesIO()
    FRAME.save(buf, "JPEG")
    return buf.getvalue()


async def _session(port, token, script):
    """Act as the host: answer observe and action requests until `done`."""
    seen = []
    async with connect(f"ws://127.0.0.1:{port}") as ws:
        await ws.send(json.dumps({"type": "hello", "token": token}))
        async for raw in ws:
            msg = json.loads(raw)
            seen.append(msg)
            match msg["type"]:
                case "ready":
                    await ws.send(json.dumps({"type": "task", "text": "make a shopping list in Notes"}))
                case "observe":
                    await ws.send(json.dumps({"type": "frame", "id": msg["id"], "frontmost_app": "Finder"}))
                    await ws.send(jpeg())
                case "action":
                    await ws.send(json.dumps({"type": "result", "id": msg["id"], "ok": True, "message": "Done."}))
                case "settle":
                    await ws.send(json.dumps({"type": "settled", "id": msg["id"]}))
                case "done":
                    break
    return seen


def _with_server(coro_factory, port):
    async def go():
        srv = asyncio.create_task(server.serve_forever(port, TOKEN, "mock", None, {}))
        await asyncio.sleep(0.2)
        try:
            return await asyncio.wait_for(coro_factory(), 10)
        finally:
            srv.cancel()

    return asyncio.run(go())


def test_end_to_end_over_websocket():
    seen = _with_server(lambda: _session(18765, TOKEN, None), 18765)
    types = [m["type"] for m in seen]
    assert types[0] == "ready" and types[-1] == "done"
    actions = [m["action"] for m in seen if m["type"] == "action"]
    here = platforms.CURRENT  # the scripted run opens an app the way this system does
    assert actions == [{"kind": "key", "keys": here.launcher_keys}, {"kind": "write", "text": here.sample_app, "press_enter": True}]
    assert seen[-1]["outcome"] == "done" and seen[-1]["steps"] == 4


def test_wrong_token_is_rejected():
    async def bad():
        async with connect("ws://127.0.0.1:18766") as ws:
            await ws.send(json.dumps({"type": "hello", "token": "wrong"}))
            with pytest.raises(Exception):
                await asyncio.wait_for(ws.recv(), 3)
            return ws.close_code

    assert _with_server(bad, 18766) == 4003


def test_history_is_bounded_and_keeps_user_guidance():
    from skyfall_engine.policy import HoloPolicy

    pol = HoloPolicy(keep_steps=3)
    pol._messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}]
    pol._images = []
    for i in range(10):
        pol._append_observation(FRAME)
        pol._messages.append({"role": "assistant", "content": "", "tool_calls": []})
        pol.record_result("Done.")
        if i == 1:
            pol.add_guidance("use the blue one")
    pol._append_observation(FRAME)
    roles = [m["role"] for m in pol._messages]
    assert roles[:2] == ["system", "user"]
    assert roles.count("assistant") == 3
    assert any(m["content"] == "use the blue one" for m in pol._messages)
    assert len(pol._images) == 1 and roles[-1] == "user"


# --- several actions in one reply --------------------------------------------

from skyfall_engine.adapters import holo  # noqa: E402
from skyfall_engine.policy import StepOutput  # noqa: E402


def _call(name, **params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


def test_batch_keeps_keyboard_follow_ups():
    text = "Open Spotlight.\n" + _call("key", keys="cmd+space") + "\n" + _call("write", content="Notes", press_enter="true")
    assert [a.kind for _, _, a in holo.parse_batch(text)] == ["key", "write"]


def test_batch_click_then_write_is_allowed_but_second_click_is_cut():
    text = _call("click", element="Search field", x=500, y=40) + _call("write", content="hi") + _call("click", element="Go", x=700, y=40) + _call("key", keys="return")
    assert [a.kind for _, _, a in holo.parse_batch(text)] == ["click", "write"]


def test_batch_cuts_answer_that_follows_actions_and_caps_length():
    assert [a.kind for _, _, a in holo.parse_batch(_call("write", content="x") + _call("answer", content="done"))] == ["write"]
    six = "".join(_call("key", keys="tab") for _ in range(6))
    assert len(holo.parse_batch(six)) == holo.MAX_BATCH


def test_batch_cuts_at_unparseable_call_but_first_must_be_valid():
    assert len(holo.parse_batch(_call("key", keys="tab") + _call("bogus"))) == 1
    with pytest.raises(Exception):
        holo.parse_batch(_call("bogus"))


class BatchPolicy(MockPolicy):
    """Returns a fixed batch on the first step, then answers."""

    def __init__(self, batch):
        super().__init__()
        self.batch, self.results, self.n = batch, [], 0

    def step(self, frame, on_first_token=None):
        self.n += 1
        return StepOutput(self.batch if self.n == 1 else [Action("answer", text="ok")], raw="")

    def record_result(self, result):
        self.results.append(result)


def _run_policy(policy, host):
    async def go():
        ex = ThreadPoolExecutor(1)

        async def model_call(fn, *a):
            return await asyncio.get_running_loop().run_in_executor(ex, fn, *a)

        metrics = MetricsLog(None)
        return await run_task("t", host, policy, model_call, metrics, asyncio.Event()), metrics.records

    return asyncio.run(go())


def test_loop_runs_a_batch_in_one_step_with_settle_between():
    host, pol = FakeHost(), BatchPolicy([Action("key", keys="cmd+space"), Action("write", text="Notes", press_enter=True)])
    res, records = _run_policy(pol, host)
    assert [a.kind for a in host.executed] == ["key", "write"] and res.steps == 3
    assert host.settles == 1 and records[0]["n_actions"] == 2 and pol.results[:2] == ["Done.", "Done."]


def test_loop_skips_rest_of_batch_after_declined_action(mac):
    host = FakeHost(approve=False)
    pol = BatchPolicy([Action("key", keys="cmd+delete"), Action("write", text="x")])
    _run_policy(pol, host)
    assert host.executed == [] and len(pol.results) == 2 and pol.results[1].startswith("Skipped")


def test_repeated_action_is_flagged_then_stopped_but_scrolling_is_not():
    click = Action("click", x=0.5, y=0.5)
    host = FakeHost()
    res, records = run([click] * 5 + [Action("answer", text="ok")], host)
    assert len(host.executed) == 3  # fourth and fifth identical clicks are not sent
    assert records[3]["blocked"] == "repeated action"

    class MovingPage(FakeHost):  # each scroll shows something new, as on a long page
        async def observe(self):
            return Observation(Image.new("RGB", (64, 40), (len(self.executed) * 30, 0, 0)), self.app)

    host = MovingPage()
    run([Action("scroll", x=0.5, y=0.5, direction="down")] * 6 + [Action("answer", text="ok")], host)
    assert len(host.executed) == 6


def test_step_limit_reports_saved_notes():
    from skyfall_engine.loop import _out_of_steps

    class P:
        saved_notes = ["a fact"]

    assert "a fact" in _out_of_steps(P(), 25) and "25" in _out_of_steps(object(), 25)


# --- voice --------------------------------------------------------------------

from skyfall_engine import asr  # noqa: E402


def test_stop_phrases():
    assert asr.is_stop("Stop.") and asr.is_stop("never mind") and asr.is_stop("Cancel that!")
    assert not asr.is_stop("stop the timer in the Clock app") and not asr.is_stop("")


class FakeTranscriber:
    said = "stop"

    def __init__(self, model_id):
        pass

    def load(self):
        pass

    def transcribe(self, pcm):
        return self.said


def _voice_session(port, said, speak_when):
    """Host that speaks once: either at `ready` (nothing running) or after the first action."""

    async def go():
        seen, spoke = [], False
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(json.dumps({"type": "hello", "token": TOKEN}))

            async def speak():
                await ws.send(json.dumps({"type": "listen", "on": True}))
                await ws.send(json.dumps({"type": "audio"}))
                await ws.send(b"\x00\x00" * 16000)

            async for raw in ws:
                msg = json.loads(raw)
                seen.append(msg)
                match msg["type"]:
                    case "ready":
                        if speak_when == "idle":
                            await speak()
                        else:
                            await ws.send(json.dumps({"type": "task", "text": "make a shopping list in Notes"}))
                    case "heard" if speak_when == "idle":
                        break
                    case "observe":
                        await ws.send(json.dumps({"type": "frame", "id": msg["id"], "frontmost_app": "Finder"}))
                        await ws.send(jpeg())
                    case "action":
                        await ws.send(json.dumps({"type": "result", "id": msg["id"], "ok": True, "message": "Done."}))
                        if not spoke:
                            spoke = True
                            await speak()
                    case "done":
                        break
        return seen

    return go


def _with_voice_server(coro_factory, port, said, monkeypatch):
    FakeTranscriber.said = said
    monkeypatch.setattr(asr, "make_transcriber", FakeTranscriber)

    async def go():
        srv = asyncio.create_task(server.serve_forever(port, TOKEN, "mock", None, {}, "fake"))
        await asyncio.sleep(0.2)
        try:
            return await asyncio.wait_for(coro_factory(), 10)
        finally:
            srv.cancel()

    return asyncio.run(go())


def test_saying_stop_during_a_task_aborts_it(monkeypatch):
    seen = _with_voice_server(_voice_session(18767, "stop", "running"), 18767, "Stop.", monkeypatch)
    assert seen[0] == {"type": "ready", "model": "mock", "voice": True, "elements": False}
    heard = next(m for m in seen if m["type"] == "heard")
    assert heard["handled"] == "stop"
    assert seen[-1]["type"] == "done" and seen[-1]["outcome"] == "aborted"
    assert sum(m["type"] == "action" for m in seen) == 1  # nothing ran after the user spoke


def test_speech_during_a_task_steers_it_and_speech_when_idle_is_handed_back(monkeypatch):
    seen = _with_voice_server(_voice_session(18768, "", "running"), 18768, "use the blue one", monkeypatch)
    heard = next(m for m in seen if m["type"] == "heard")
    assert (heard["text"], heard["handled"]) == ("use the blue one", "guidance")
    assert seen[-1]["outcome"] == "done"
    seen = _with_voice_server(_voice_session(18769, "", "idle"), 18769, "open Notes", monkeypatch)
    assert seen[-1] == {"type": "heard", "text": "open Notes", "handled": "none"}


def test_pause_outlasts_the_listening_limit_and_typed_guidance_replaces_the_chosen_step(monkeypatch):
    monkeypatch.setattr(server, "LISTEN_HOLD_TIMEOUT_S", 0.05)

    class Ws:
        async def send(self, raw):
            pass

    async def go():
        s = server.Session(Ws(), MockPolicy([]), None, None)
        s.task = asyncio.create_task(asyncio.sleep(30))
        say = lambda **m: s.handle(json.dumps(m))  # noqa: E731
        await say(type="pause", on=True)
        step = asyncio.create_task(s.execute(Action("key", keys="cmd+t")))
        await asyncio.sleep(0.2)
        assert not step.done()  # well past the limit for listening
        await say(type="listen", on=True)
        await say(type="listen", on=False)  # a tap of the talk key does not end the pause
        await asyncio.sleep(0.1)
        assert not step.done()
        await say(type="say", text="use the other tab")
        await say(type="pause", on=False)
        assert "not run" in await asyncio.wait_for(step, 1)
        assert s.guidance.get_nowait() == "use the other tab"

        # Without the pause button, holding for speech still runs out by itself.
        await say(type="listen", on=True)
        await asyncio.wait_for(s._wait_while_listening(), 1)
        await say(type="pause", on=True)
        await say(type="abort")
        assert s._clear_to_act.is_set() and not s._paused
        s.task.cancel()

    asyncio.run(go())


def test_earlier_tasks_are_passed_to_the_next_one():
    s = server.Session(None, MockPolicy([]), None, None)
    assert s._context() == ""
    for i in range(6):
        s._remember(f"task {i}", "an answer\nover two lines")
    ctx = s._context()
    assert "task 5" in ctx and "task 1" not in ctx and "an answer over two lines" in ctx
    assert ctx.endswith("The user now asks: ")

    seen = []

    class P(MockPolicy):
        def reset(self, task):
            seen.append(task)
            super().reset(task)

    async def model_call(fn, *a):
        return fn(*a)

    host = FakeHost()
    asyncio.run(run_task("now summarise it", host, P([Action("answer", text="ok")], delay_s=0), model_call, MetricsLog(None), asyncio.Event(), context=ctx))
    assert seen[0].startswith("Earlier in this conversation") and seen[0].endswith("now summarise it")


# --- streaming and real targets ---------------------------------------------------


def test_first_action_runs_while_the_model_is_still_writing_the_second():
    import threading
    import time as _time

    first_ran = threading.Event()
    order = []

    class Host(FakeHost):
        async def execute(self, action):
            order.append(("ran", action.kind))
            first_ran.set()
            return await super().execute(action)

    class Streaming(MockPolicy):
        calls = 0

        def step(self, frame, on_first_token=None, on_action=None):
            Streaming.calls += 1
            if Streaming.calls > 1:
                return StepOutput([Action("answer", text="ok")], raw="")
            a, b = Action("key", keys="cmd+t"), Action("write", text="hi")
            on_action(a)
            order.append(("model saw first run", first_ran.wait(2)))  # still "writing" the second call
            on_action(b)
            _time.sleep(0.05)
            order.append(("model finished", None))
            return StepOutput([a, b], raw="")

    host = Host()
    ex = ThreadPoolExecutor(1)

    async def go():
        async def model_call(fn, *a):
            return await asyncio.get_running_loop().run_in_executor(ex, fn, *a)

        return await run_task("t", host, Streaming([]), model_call, MetricsLog(None), asyncio.Event())

    res = asyncio.run(go())
    assert res.outcome == "done"
    assert [a.kind for a in host.executed] == ["key", "write"]  # each exactly once, in order
    assert order[0] == ("ran", "key") and order[1] == ("model saw first run", True)
    assert host.settles == 1  # the screen settles between the two


def test_real_target_under_the_pointer_feeds_the_safety_check():
    class Host(FakeHost):
        async def inspect(self, action):
            return self.target

    host = Host(approve=False)
    host.target = "link \"Blog post\""
    run([Action("click", x=0.5, y=0.5), Action("answer", text="ok")], host)
    assert host.asked == [] and len(host.executed) == 1  # a link that mentions a risky word is not asked about

    host = Host(approve=False)
    host.target = "button \"Send\""
    res, records = run([Action("click", x=0.5, y=0.5, element="the blue button"), Action("answer", text="ok")], host)
    assert len(host.asked) == 1 and host.executed == []  # asked because of the real label, and declined
    assert records[0]["targets"] == ['button "Send"']


# --- modes and instant commands -------------------------------------------------------


def _run_mode(script, host, mode):
    async def go():
        async def model_call(fn, *a):
            return fn(*a)

        return await run_task("t", host, MockPolicy(script, delay_s=0), model_call, MetricsLog(None), asyncio.Event(), mode=mode)

    return asyncio.run(go())


def test_confirm_mode_asks_before_every_action_and_guide_mode_never_acts():
    script = [Action("key", keys="cmd+t"), Action("answer", text="ok")]
    host = FakeHost(approve=True)
    assert _run_mode(script, host, "confirm").outcome == "done"
    assert len(host.asked) == 1 and len(host.executed) == 1

    host = FakeHost(approve=True)
    assert _run_mode(script, host, "guide").outcome == "done"
    assert host.asked[0][1] == "guide" and host.executed == []


def test_instant_command_skips_the_model_and_falls_back_when_it_fails():
    async def host_side(port, text, ok=True):
        seen = []
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(json.dumps({"type": "hello", "token": TOKEN}))
            async for raw in ws:
                msg = json.loads(raw)
                seen.append(msg)
                match msg["type"]:
                    case "ready":
                        await ws.send(json.dumps({"type": "task", "text": text, "frontmost_app": "Safari"}))
                    case "observe":
                        await ws.send(json.dumps({"type": "frame", "id": msg["id"], "frontmost_app": "Safari"}))
                        await ws.send(jpeg())
                    case "action":
                        good = ok or msg["action"]["kind"] != "open_app"
                        await ws.send(json.dumps({"type": "result", "id": msg["id"], "ok": good, "message": "Done." if good else "No application named that."}))
                    case "done":
                        break
        return seen

    seen = _with_server(lambda: host_side(18770, "scroll down"), 18770)
    assert [m["type"] for m in seen] == ["ready", "action", "done"]  # no observe: the model never ran
    assert seen[1]["action"] == {"kind": "scroll", "x": 0.5, "y": 0.5, "direction": "down"} and seen[2]["instant"] is True

    seen = _with_server(lambda: host_side(18771, "open YouTube", ok=False), 18771)
    assert any(m["type"] == "observe" for m in seen) and "instant" not in seen[-1]  # handed to the model


def test_done_is_held_back_until_the_model_has_looked_at_the_result():
    class Recording(MockPolicy):
        def __init__(self, script):
            super().__init__(script, delay_s=0)
            self.results = []

        def record_result(self, result):
            self.results.append(result)

    def go(script, **kw):
        policy, host = Recording(script), FakeHost()

        async def inner():
            ex = ThreadPoolExecutor(1)

            async def model_call(fn, *a):
                return await asyncio.get_running_loop().run_in_executor(ex, fn, *a)

            metrics = MetricsLog(None)
            return await run_task("add milk to the list", host, policy, model_call, metrics, asyncio.Event(), **kw), metrics.records

        res, records = asyncio.run(inner())
        return res, records, policy, host

    click, fix = Action("click", x=0.5, y=0.5), Action("key", keys="return")

    # Acting then reporting done: the report is held, the model is shown the task and the screen again.
    res, records, policy, host = go([click, Action("answer", text="early"), fix, Action("answer", text="really done")])
    assert (res.outcome, res.answer, res.steps) == ("done", "really done", 5)  # the fix is checked too
    assert [a.kind for a in host.executed] == ["click", "key"]
    held = [r for r in records if "check" in r]
    assert [r["held_answer"] for r in held] == ["early", "really done"]
    assert "add milk to the list" in policy.results[1] and policy.results[1].startswith("Not finished yet")

    # Nothing was changed (a question answered from the screen, or after scrolling): no check.
    res, *_ = go([Action("scroll", x=0.5, y=0.5, direction="down"), Action("answer", text="42")])
    assert (res.answer, res.steps) == ("42", 2)

    # At most MAX_CHECKS checks, never on the last step, and not at all when turned off.
    loop_script = [click, Action("answer", text="a"), click, Action("answer", text="b"), click, Action("answer", text="c")]
    assert go(loop_script)[0].answer == "c"
    assert go([click, Action("answer", text="a")], max_steps=2)[0].outcome == "done"
    assert go([click, Action("answer", text="a")], verify=False)[0].steps == 2


def test_a_note_is_placed_in_clear_space_near_its_subject():
    from PIL import ImageDraw

    from skyfall_engine import annotate

    # A screen that is busy everywhere except a blank band on the right.
    frame = Image.new("RGB", (1280, 800), "white")
    draw = ImageDraw.Draw(frame)
    for y in range(0, 800, 6):
        draw.line((0, y, 820, y), fill="black")
    anchor = (0.5, 0.5)
    x, y, w, h = annotate.place(frame, anchor, "This switch turns on dark mode for the whole app.")
    assert x >= 820 / 1280 and x + w <= 1 and 0 <= y and y + h <= 1  # entirely in the blank band
    assert abs((y + h / 2) - anchor[1]) < 0.2  # and level with what it explains, not in a far corner

    # A second note about the same thing does not land on the first, and neither covers the thing.
    second = annotate.place(frame, anchor, "Another note.", [(x, y, w, h)])
    assert not annotate._overlap(second, (x, y, w, h))
    for box in ((x, y, w, h), second):
        assert not (box[0] <= anchor[0] <= box[0] + box[2] and box[1] <= anchor[1] <= box[1] + box[3])

    # Longer text gets a taller box, up to a limit.
    assert annotate.note_size("word " * 30)[1] > annotate.note_size("short")[1]
    assert annotate.note_size("word " * 500)[1] == annotate.note_size("word " * 200)[1]


def test_notes_are_numbered_and_sent_to_the_host_with_their_place_and_need_no_approval():
    host = FakeHost(approve=False)
    script = [
        Action("note", x=0.2, y=0.2, element="Send button", text="Sends the message."),
        Action("note", x=0.6, y=0.6, element="Delete button", text="Deletes it for good."),
        Action("answer", text="Labelled both."),
    ]
    res, _ = run(script, host)
    assert (res.outcome, res.steps) == ("done", 3)  # notes change nothing, so there is no look-again step
    assert host.asked == []  # not even for a note beside "Send" or "Delete"
    first, second = host.executed
    assert (first.extra["n"], second.extra["n"]) == (1, 2)
    assert len(first.extra["box"]) == 4 and first.to_wire()["extra"]["box"] == first.extra["box"]
    from skyfall_engine import annotate

    assert not annotate._overlap(tuple(first.extra["box"]), tuple(second.extra["box"]))

    # The model cannot see its notes, so it may write one twice: the repeat is not drawn again.
    host = FakeHost()
    again = Action("note", x=0.2, y=0.2, element="Send button", text="Sends the  message.")
    run([script[0], again, script[2]], host)
    assert len(host.executed) == 1


def test_scrolling_that_finds_nothing_is_called_out_and_then_stopped():
    """A page scrolled to its end and back, over and over (taken from a real run that did this for 20 steps)."""

    class Page(FakeHost):
        """A page three screens long: the picture changes with the scroll position, and not at either end."""

        def __init__(self):
            super().__init__()
            self.at = 0

        async def observe(self):
            return Observation(Image.new("RGB", (64, 40), (80 * self.at, 80 * self.at, 80 * self.at)), "Safari")

        async def execute(self, action):
            if action.kind == "scroll":
                self.at = max(0, min(2, self.at + (1 if action.direction == "down" else -1)))
            return await super().execute(action)

    class Recording(MockPolicy):
        def __init__(self, script):
            super().__init__(script, delay_s=0)
            self.told = []

        def add_guidance(self, text):
            self.told.append(text)

    def go(script, max_steps=25):
        policy, host = Recording(script), Page()

        async def inner():
            ex = ThreadPoolExecutor(1)

            async def model_call(fn, *a):
                return await asyncio.get_running_loop().run_in_executor(ex, fn, *a)

            return await run_task("which players were added?", host, policy, model_call, MetricsLog(None), asyncio.Event(), max_steps=max_steps)

        return asyncio.run(inner()), policy, host

    down, up = (Action("scroll", x=0.5, y=0.5, direction=d) for d in ("down", "up"))

    # Down past the bottom: told it is at the bottom. Then back and forth: told that, then stopped.
    res, policy, host = go([down, down, down, up, down, up, down, up, down, up])
    assert "bottom of it" in policy.told[0]
    assert any("back and forth" in t for t in policy.told)
    assert res.outcome == "done" and res.answer.startswith("I scrolled through the whole page and could not find")
    assert len(host.executed) < 8  # not left to run to the step limit

    # Reading a page to the end and answering is untouched: one remark at the bottom at most, and the answer stands.
    res, policy, _ = go([down, down, Action("answer", text="found it")])
    assert (res.outcome, res.answer, policy.told) == ("done", "found it", [])

    # A long run in one direction is remarked on but never stops the task by itself.
    class Endless(Page):
        async def observe(self):
            self.n = getattr(self, "n", 0) + 1
            return Observation(Image.new("RGB", (64, 40), (self.n * 9 % 255, 0, 0)), "Safari")

    policy, host = Recording([down] * 12 + [Action("answer", text="read it all")]), Endless()

    async def long_read():
        ex = ThreadPoolExecutor(1)

        async def model_call(fn, *a):
            return await asyncio.get_running_loop().run_in_executor(ex, fn, *a)

        return await run_task("summarise this", host, policy, model_call, MetricsLog(None), asyncio.Event())

    res = asyncio.run(long_read())
    assert res.answer == "read it all" and len(policy.told) == 2 and all("times in a row" in t for t in policy.told)


def test_a_background_task_tells_the_model_which_window_it_is_in(monkeypatch):
    from skyfall_engine.policy import MockPolicy

    told = []
    plain = MockPolicy.reset
    monkeypatch.setattr(MockPolicy, "reset", lambda self, task: (told.append(task), plain(self, task))[1])

    async def host_side(port, extra):
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(json.dumps({"type": "hello", "token": TOKEN}))
            async for raw in ws:
                msg = json.loads(raw)
                match msg["type"]:
                    case "ready":
                        await ws.send(json.dumps({"type": "task", "text": "tidy up this page", "frontmost_app": "Safari"} | extra))
                    case "observe":
                        await ws.send(json.dumps({"type": "frame", "id": msg["id"], "frontmost_app": "Safari"}))
                        await ws.send(jpeg())
                    case "action":
                        await ws.send(json.dumps({"type": "result", "id": msg["id"], "ok": True, "message": "Done."}))
                    case "settle":
                        await ws.send(json.dumps({"type": "settled", "id": msg["id"]}))
                    case "done":
                        break

    _with_server(lambda: host_side(18780, {"background": "Safari"}), 18780)
    _with_server(lambda: host_side(18781, {}), 18781)
    assert told[0].startswith("You are working only inside the Safari window") and told[0].endswith("tidy up this page")
    assert "open_app" in told[0] and told[1] == "tidy up this page"


def test_notes_aimed_at_one_spot_or_written_over_and_over_do_not_pile_up():
    """From a real run: five notes all pointing at the middle of the screen, rewritten for four steps."""
    host = FakeHost()
    script = [
        Action("note", x=0.5, y=0.5, element="the screen", text="This is the main area."),
        Action("note", x=0.51, y=0.5, element="the sidebar", text="This is the file list."),  # same spot, new words
        Action("note", x=0.1, y=0.4, element="the sidebar", text="This is the file list."),  # aimed properly this time
        Action("note", x=0.5, y=0.5, element="the screen", text="This is the main area."),
        Action("note", x=0.5, y=0.5, element="the screen", text="This is the main area."),
        Action("note", x=0.9, y=0.9, element="never reached", text="Never written."),
    ]
    res, records = run(script, host)
    assert [a.extra["n"] for a in host.executed] == [1, 2]  # the second and the repeats were not drawn
    assert "note 1 already points at that spot" in records[1]["results"][0]
    assert records[2]["note_at"] == [[0.1, 0.4]] and records[-2]["stopped"] == "repeating notes"
    assert (res.outcome, res.steps) == ("done", 5)  # ended for the model after two replies of repeats
    assert res.answer == "I wrote these notes on the screen:\n1. This is the main area.\n2. This is the file list."
