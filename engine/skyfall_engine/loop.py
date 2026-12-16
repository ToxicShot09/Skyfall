"""The agent loop: observe, decide, check, act, repeat.

The loop knows nothing about WebSockets or MLX. It talks to a `Host` (which
captures the screen and performs actions) and a `Policy` (which picks actions).
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from dataclasses import dataclass, field, replace
from typing import Protocol

import numpy as np
from PIL import Image

from skyfall_engine import annotate, safety
from skyfall_engine.actions import Action, ActionError
from skyfall_engine.metrics import MetricsLog, StepTimer
from skyfall_engine.policy import Policy


@dataclass
class Observation:
    frame: Image.Image
    frontmost_app: str | None = None
    elements: list = field(default_factory=list)  # the controls on screen, when the host can list them


class Host(Protocol):
    async def observe(self) -> Observation: ...
    async def execute(self, action: Action) -> str: ...
    async def settle(self) -> None: ...
    async def approve(self, action: Action, reason: str) -> bool: ...
    async def status(self, phase: str, text: str) -> None: ...


@dataclass
class RunResult:
    outcome: str  # "done" | "aborted" | "step_limit" | "error"
    answer: str
    steps: int


class Abort(Exception):
    """Raised inside the loop when the user aborts."""


REPEAT_WARN, REPEAT_BLOCK = 2, 4  # identical actions in a row before the model is told, then stopped
WRAP_UP_AT = 3  # steps from the limit at which the model is told to finish
SCROLL_HINTS = (6, 10)  # scrolls in a row at which the model is told to stop and think
MAX_SCROLL_HINTS = 2  # warnings for hitting the end or doubling back; the next one ends the task
NOTE_APART = 0.03  # two notes closer than this, as a share of the screen, point at the same spot
MAX_IDLE_NOTE_STEPS = 2  # replies in a row that only repeat notes before the task is ended for the model
MAX_CHECKS = 2  # times per task the model is made to look again before its "done" is accepted
_CHANGES = ("click", "write", "key", "drag", "open_app", "open_url")  # actions that can alter something


def _check_request(task: str, last: Action | None = None) -> str:
    """What the model is told when it reports done after acting, before the report is accepted."""
    left_typed = ""
    if last is not None and last.kind in ("click", "write") and last.text and not last.press_enter:
        # The commonest false "done": the last item is typed into a field and never submitted.
        left_typed = (
            f" Your last action only typed “{last.text[:60]}”. If that needed to be added, saved or sent, "
            "it has not been yet: press the button or Enter for it."
        )
    return (
        "Not finished yet: first check your work. This is a new screenshot, taken after your last action. "
        f"The task was: {task.strip()[:400]}\n"
        "Go through each part of the task and find the proof on this screen that it is done: the item in "
        "the list, the text in the field, the confirmation message. Text you typed counts only if it was "
        f"also added, saved or sent.{left_typed} If any part is missing or wrong, fix it now. "
        "If every part is visibly done, call answer again."
    )


def _thumb(frame: Image.Image) -> np.ndarray:
    return np.asarray(frame.convert("L").resize((64, 40)), dtype=np.int16)


def _same_screen(a: np.ndarray, b: np.ndarray) -> bool:
    """Whether two screenshots show the same thing, give or take a pointer or a blinking cursor."""
    return float(np.abs(a - b).mean()) < 1.5


def _scroll_hint(directions: list[str], stuck: bool, hinted_turns: int) -> tuple[str, bool] | None:
    """What to tell a model that keeps scrolling, and whether it counts towards stopping the
    task, or None if there is nothing to say yet. A long run in one direction is only remarked
    on: a long article is read that way. Hitting the end, or doubling back, counts.

    A small model that cannot find something on a page tends to scroll to the end, then back,
    then down again, for as long as it is allowed. Scrolling is never blocked as a repeated
    action, because reading a long page needs many scrolls, so it is watched here instead.
    """
    last = directions[-1]
    turns = sum(a != b for a, b in zip(directions, directions[1:]))
    if stuck:
        end = {"down": "bottom", "up": "top"}.get(last, "end")
        return (
            f"The page did not move: you are at the {end} of it. Do not scroll {last} again. If what you need was not "
            "on this page, call answer and say so, or look somewhere else: another page, or a search."
        ), True
    if turns >= 2 and turns > hinted_turns:
        return (
            "You are scrolling back and forth over the same page, and have seen all of it. Call answer with what "
            "your notes hold, and say plainly if the information is not on this page."
        ), True
    if len(directions) in SCROLL_HINTS:
        return (
            f"You have scrolled {len(directions)} times in a row. If this page does not have what you need, stop "
            "scrolling: call answer and say so, or try a search."
        ), False
    return None


def _gave_up_scrolling(policy) -> str:
    notes = list(getattr(policy, "saved_notes", []))
    text = "I scrolled through the whole page and could not find that on it."
    return text + ("\n\nWhat I noted on the way:\n" + "\n".join(f"- {n}" for n in notes) if notes else "")


def _signature(action) -> tuple:
    """Two actions with the same signature do the same thing: clicks within ~2% of the screen match."""
    near = lambda v: None if v is None else round(v * 50)  # noqa: E731
    return (action.kind, near(action.x), near(action.y), action.text, action.keys, action.direction)


def _out_of_steps(policy, max_steps: int) -> str:
    notes = list(getattr(policy, "saved_notes", []))
    if not notes:
        return f"Stopped after {max_steps} steps without finishing."
    return f"I ran out of steps ({max_steps}) before finishing. What I found so far:\n" + "\n".join(f"- {n}" for n in notes)


_ACTING_ROLES = ("button", "menu item", "checkbox", "password field")


GUIDE = "guide"  # the reason sent with an approval request in guide mode


class _Stopped(Exception):
    """The user aborted between two actions of one reply."""


def _end(metrics: MetricsLog, run_id: str, outcome: str, text: str, steps: int) -> RunResult:
    metrics.write({"run": run_id, "outcome": outcome, "answer": text[:2000], "steps": steps})
    return RunResult(outcome, text, steps)


async def run_task(
    task: str,
    host: Host,
    policy: Policy,
    model_call,  # awaitable wrapper that runs a blocking function on the model thread
    metrics: MetricsLog,
    abort: asyncio.Event,
    guidance: asyncio.Queue[str] | None = None,
    max_steps: int = 25,
    context: str = "",  # earlier tasks in this conversation, shown to the model before the task
    mode: str = "auto",  # auto: act; confirm: ask before every action; guide: point, and let the user act
    verify: bool = True,  # after acting, make the model look at the screen again before "done" is accepted
) -> RunResult:
    run_id = uuid.uuid4().hex[:8]
    await model_call(policy.reset, context + task)
    bad_outputs = 0
    last_sig, repeats = None, 0
    unchecked = False  # something was changed since the model last checked the screen
    last_change: Action | None = None
    note_boxes: list[annotate.Box] = []  # where this task's notes are, so they do not overlap
    notes_written: set[str] = set()
    note_anchors: list[tuple[float, float]] = []  # what each note points at
    note_texts: list[str] = []
    idle_note_steps = 0  # replies in a row that only asked for notes and got none drawn
    checks = 0
    scrolls: list[str] = []  # directions scrolled since the last action of any other kind
    scroll_hints, hinted_turns = 0, 0
    scrolled_last_step = False
    before_scroll: np.ndarray | None = None  # the screen as it was before the last scroll
    streams = "on_action" in inspect.signature(policy.step).parameters
    inspect_target = getattr(host, "inspect", None)

    for step in range(1, max_steps + 1):
        if abort.is_set():
            return _end(metrics, run_id, "aborted", "Stopped.", step - 1)

        # Anything the user said since the last step steers the next one.
        while guidance is not None and not guidance.empty():
            await model_call(policy.add_guidance, guidance.get_nowait())

        if step == max_steps - WRAP_UP_AT + 1 and step > 1:
            await model_call(policy.add_guidance, f"You have {WRAP_UP_AT} steps left. Call answer now with what you have found so far.")

        timer = StepTimer(run_id, step)
        if step == 1:
            timer.set(task=task[:500])
        obs = await host.observe()
        timer.mark("frame")
        thumb = _thumb(obs.frame)
        if scrolled_last_step and scrolls:
            stuck = before_scroll is not None and _same_screen(before_scroll, thumb)
            if found := _scroll_hint(scrolls, stuck, hinted_turns):
                hint, counts = found
                if counts and scroll_hints >= MAX_SCROLL_HINTS:
                    timer.set(stopped="scrolling without finding anything")
                    metrics.write(timer.record())
                    return _end(metrics, run_id, "done", _gave_up_scrolling(policy), step - 1)
                scroll_hints += counts
                hinted_turns = sum(a != b for a, b in zip(scrolls, scrolls[1:]))
                timer.set(scroll_hint=hint[:80])
                await model_call(policy.add_guidance, hint)
        before_scroll, scrolled_last_step = thumb, False
        await host.status("thinking", "")

        # Run the reply's actions in order, each as soon as the model has finished writing it, so
        # the first can be under way while the next is still being written. Every call needs a
        # result in the history, so once one is stopped the rest are recorded as skipped and the
        # model looks at the screen again.
        results: list[str] = []
        stopped = False
        targets: list[str] = []
        note_spots: list[list[float]] = []  # where this reply's notes point, for the log

        async def run_one(action: Action) -> None:
            nonlocal stopped, last_sig, repeats, unchecked, last_change, scrolled_last_step, scroll_hints, hinted_turns
            if abort.is_set():
                raise _Stopped()
            if stopped:
                results.append("Skipped: an earlier action in this reply did not complete.")
                return
            if action.kind == "note":
                # Notes are kept out of screenshots, so the model cannot see the ones it has
                # written and tends to write them again.
                written = " ".join((action.text or "").lower().split())
                if written in notes_written:
                    results.append("That note is already on the screen; you cannot see your notes in screenshots. If every note is written, call answer.")
                    return
                # A model that cannot tell where things are gives every note the same spot, and the
                # notes then pile up around one point that means nothing.
                same = next((i for i, (ax, ay) in enumerate(note_anchors, 1) if abs(ax - action.x) < NOTE_APART and abs(ay - action.y) < NOTE_APART), None)
                if same is not None:
                    results.append(
                        f"Not written: note {same} already points at that spot. Give the x and y of the thing this note is about, "
                        "which is a different place for each note. If it is not one particular thing on the screen, put it in your answer instead."
                    )
                    return
                notes_written.add(written)
                note_anchors.append((action.x, action.y))
                note_texts.append(action.text or "")
                note_spots.append([round(action.x, 3), round(action.y, 3)])
                # The model says what to write and about what; a clear place for it is found here.
                box = annotate.place(obs.frame, (action.x, action.y), action.text or "", note_boxes)
                note_boxes.append(box)
                action = replace(action, extra={"box": list(box), "n": len(note_boxes)})
            if action.kind in ("point", "note"):
                # Drawing on the screen changes nothing, so it needs no check and runs in every mode.
                await host.status("acting", action.describe())
                results.append(await host.execute(action))
                return
            # What is really under the pointer, when the host can tell, so the safety check
            # does not rest only on the model's own description of its target.
            seen = action
            if inspect_target is not None and action.kind in ("click", "drag"):
                try:
                    target = await inspect_target(action)
                except Exception:
                    target = None
                if target:
                    targets.append(target[:120])
                    # Only controls that do something count. A link or a line of text that merely
                    # contains a word like "post" or "order" would ask for approval far too often.
                    if target.startswith(_ACTING_ROLES):
                        seen = replace(action, element=f"{action.element or ''} | {target}")
            verdict = safety.review(seen, obs.frontmost_app)
            if verdict.decision == "deny":
                timer.set(blocked=verdict.reason)
                results.append(f"Blocked: {verdict.reason}. Choose a different approach or call answer.")
                stopped = True
                return
            if mode == "guide":
                # Show the user where and what, and let them do it. Skyfall touches nothing.
                did_it = await host.approve(action, GUIDE)
                timer.set(guided=did_it)
                results.append(
                    "The user did this step themselves." if did_it
                    else "The user skipped this step. Carry on from what the screen shows, or call answer."
                )
                return
            if verdict.decision == "ask" or mode == "confirm":
                reason = verdict.reason if verdict.decision == "ask" else "you asked to approve every step"
                granted = await host.approve(action, reason)
                timer.set(approval=granted)
                if not granted:
                    results.append("The user declined this action. Do not retry it; call answer if you cannot continue.")
                    stopped = True
                    return
            # A small model can get stuck doing the same thing over and over. Scrolling is exempt:
            # reading a long page is the same scroll many times.
            sig = _signature(action)
            repeats = repeats + 1 if sig == last_sig and action.kind != "scroll" else 1
            last_sig = sig
            if repeats >= REPEAT_BLOCK:
                timer.set(blocked="repeated action")
                results.append("Not done: you have tried this exact action several times and it is not working. Do something different, or call answer with what you have.")
                stopped = True
                return
            if results:
                # Let the previous action take effect (a menu opening, a field gaining focus).
                await host.settle()
            await host.status("acting", action.describe())
            result = await host.execute(action)
            if action.kind == "scroll":
                scrolls.append(action.direction or "down")
                scrolled_last_step = True
            elif action.kind not in ("wait", "note", "point"):
                scrolls.clear()  # it went on to something else, so the count starts again
                scroll_hints = hinted_turns = 0
            if action.kind in _CHANGES:
                unchecked = True
                last_change = action
            if repeats >= REPEAT_WARN and not result.startswith("Error"):
                result += " This is the same action as your previous step. If the screen has not changed, it is not working: try something different."
            results.append(result)
            stopped = result.startswith("Error")

        ready: asyncio.Queue[Action] = asyncio.Queue()
        aio = asyncio.get_running_loop()
        if see := getattr(policy, "set_elements", None):
            await model_call(see, obs.elements)
        args = [obs.frame, lambda: timer.mark("first_token")]
        if streams:
            args.append(lambda action: aio.call_soon_threadsafe(ready.put_nowait, action))
        thinking = asyncio.ensure_future(model_call(policy.step, *args))
        ran = 0
        try:
            while True:
                waiting = asyncio.ensure_future(ready.get())
                await asyncio.wait({waiting, thinking}, return_when=asyncio.FIRST_COMPLETED)
                if not waiting.done():
                    waiting.cancel()
                    break
                timer.mark("action_parsed")
                await run_one(waiting.result())
                ran += 1
            try:
                out = await thinking
            except ActionError as e:
                bad_outputs += 1
                timer.set(error=str(e)[:200])
                metrics.write(timer.record())
                if bad_outputs >= 3:
                    return _end(metrics, run_id, "error", "The model kept producing output I could not act on.", step)
                await model_call(policy.record_result, f"Error: {e}. Reply with exactly one function call.")
                continue
            bad_outputs = 0
            timer.mark("action_parsed")
            timer.set(
                action="+".join(a.kind for a in out.actions),
                did=[a.describe()[:200] for a in out.actions],
                said=out.raw.split("<tool_call>")[0].strip()[:300],
                n_actions=len(out.actions),
                prompt_tokens=out.prompt_tokens,
                cached_tokens=out.cached_tokens,
                gen_tokens=out.gen_tokens,
                model_first_token_s=round(out.first_token_s, 4),
                model_decode_s=round(out.decode_s, 4),
            )
            if out.notes:
                timer.set(noted=out.notes)
            if out.calls:
                timer.set(calls=out.calls)
            if out.actions[0].kind == "answer":
                if verify and unchecked and checks < MAX_CHECKS and step < max_steps:
                    # The model has not seen the result of its last action, and small models report
                    # success out of habit. Hold the report back and show it the screen once more.
                    checks += 1
                    unchecked = False
                    timer.set(check=checks, held_answer=(out.actions[0].text or "")[:200])
                    metrics.write(timer.record())
                    await host.status("thinking", "Checking the result")
                    await model_call(policy.record_result, _check_request(task, last_change))
                    continue
                metrics.write(timer.record())
                return _end(metrics, run_id, "done", out.actions[0].text or "", step)
            # Anything not already run as it streamed: the tail of the queue, or the whole
            # reply when the policy does not stream.
            for action in out.actions[ran:]:
                await run_one(action)
        except _Stopped:
            metrics.write(timer.record())
            return _end(metrics, run_id, "aborted", "Stopped.", step)
        if targets:
            timer.set(targets=targets)
        timer.set(results=[r[:160] for r in results])
        if note_spots:
            timer.set(note_at=note_spots)
        timer.mark("executed")
        # Small models keep rewriting notes they cannot see. Told once, they often do it again,
        # so the second such reply in a row ends the task with the notes that are up.
        only_notes = bool(out.actions) and all(a.kind == "note" for a in out.actions)
        idle_note_steps = idle_note_steps + 1 if only_notes and not note_spots else 0
        if idle_note_steps >= MAX_IDLE_NOTE_STEPS:
            timer.set(stopped="repeating notes")
            metrics.write(timer.record())
            listed = "\n".join(f"{i}. {t}" for i, t in enumerate(note_texts, 1))
            return _end(metrics, run_id, "done", "I wrote these notes on the screen:\n" + listed, step)
        metrics.write(timer.record())
        for result in results:
            await model_call(policy.record_result, result)

    return _end(metrics, run_id, "step_limit", _out_of_steps(policy, max_steps), max_steps)
