"""WebSocket server that connects the engine to the host app (host/ on macOS, desktop/ on Windows and Linux).

Listens on 127.0.0.1 only and requires the launch token in the first message.
All messages are JSON text, except a screen frame: a `frame` message is
followed by one binary message holding the JPEG bytes.

Host -> engine
    hello     {token}
    task      {text, mode, frontmost_app, background?}  mode: auto|confirm|guide (see loop.run_task);
              background: name of the one app to work in while the user uses others
    frame     {id, frontmost_app, elements?}  then binary JPEG; elements: [{role, label, x, y, w, h}] (see elements.py)
    result    {id, ok, message}
    settled   {id}
    element   {id, role, label}           what is under a point, in reply to `inspect`
    approval  {id, granted}
    say       {text}                      guidance while a task is running
    forget    {}                          drop the memory of earlier tasks
    listen    {on}                        the talk key went down (or was let go with nothing said)
    pause     {on}                        hold the task until told to go on. Unlike `listen`, it does not run out;
                                          anything said to steer the task also ends it
    audio     {partial}                   then binary: 16 kHz mono 16-bit PCM of one utterance;
                                          partial: the utterance so far, for a live transcript only
    abort     {}

Engine -> host
    ready             {model, voice, elements}  elements: send the list of on-screen controls with each frame
    heard             {text, handled}      handled: stop|guidance|none (none: nothing was running)
    heard             {text, partial}      live transcript of speech still in progress
    observe           {id}
    inspect           {id, x, y}           what is under this point? reply `element`
    settle            {id}                 wait for the screen to stop changing; reply `settled`
    action            {id, action, description}
    approval_request  {id, action, description, reason}
    status            {phase, text}       phase: loading|idle|thinking|acting
    done              {outcome, answer, steps, step_latency, instant}
    error             {message}
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import io
import json
import os
import signal
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

import time

from skyfall_engine import asr, elements, instant, safety
from skyfall_engine.actions import Action
from skyfall_engine.loop import Observation, run_task
from skyfall_engine.metrics import MetricsLog, summarise
from skyfall_engine.policy import Policy, default_model, make_policy

HOST_REPLY_TIMEOUT_S = 30
APPROVAL_TIMEOUT_S = 120
INSPECT_TIMEOUT_S = 1.5
HISTORY_TURNS, HISTORY_ANSWER_CHARS = 4, 700  # earlier tasks the model is reminded of
LISTEN_HOLD_TIMEOUT_S = 45  # never stay paused forever if the host goes quiet



def background_hint(app: str) -> str:
    """What the model must know when it works inside one app while the user is using another."""
    if not app:
        return ""
    return (
        f"You are working only inside the {app} window, in the background, while the user does other things. "
        "The picture shows just that window. Shortcuts that belong to the whole system, such as Spotlight "
        "(cmd+space) or switching apps, do not work here: call open_app or open_url to go to another app or page. "
        "Dragging, right-clicking and double-clicking are not available.\n\n"
    )


class Aborted(Exception):
    """The user aborted while the loop was waiting on the host."""


class Session:
    """One connected host. Implements the loop's `Host` protocol over the socket."""

    def __init__(
        self,
        ws: ServerConnection,
        policy: Policy,
        executor: ThreadPoolExecutor,
        metrics_dir: Path | None,
        transcriber: asr.Transcriber | asr.OnnxTranscriber | None = None,
    ):
        self.ws = ws
        self.transcriber = transcriber
        # Clear while the user is speaking: the loop then neither looks nor acts.
        self._clear_to_act = asyncio.Event()
        self._clear_to_act.set()
        self._paused = False  # the user pressed pause, which has no time limit
        self._spoke_during_step = False
        self._partial_busy = False
        self._last_instant: tuple[float, list[Action]] | None = None
        self.history: list[tuple[str, str]] = []  # (task, how it ended), oldest first
        self.policy = policy
        self.executor = executor
        self.metrics_dir = metrics_dir
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._frame_header: dict | None = None
        self.abort = asyncio.Event()
        self.guidance: asyncio.Queue[str] = asyncio.Queue()
        self.task: asyncio.Task | None = None

    # -- plumbing ------------------------------------------------------------

    async def send(self, type_: str, **fields) -> None:
        await self.ws.send(json.dumps({"type": type_, **fields}))

    async def _request(self, type_: str, timeout: float, **fields):
        self._next_id += 1
        rid = self._next_id
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self.send(type_, id=rid, **fields)
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    def _resolve(self, rid, value) -> None:
        fut = self._pending.get(rid)
        if fut and not fut.done():
            fut.set_result(value)

    async def model_call(self, fn, *args):
        """Run a blocking policy call on the single model thread."""
        return await asyncio.get_running_loop().run_in_executor(self.executor, fn, *args)

    # -- Host protocol ---------------------------------------------------------

    async def _wait_while_listening(self) -> None:
        while not self._clear_to_act.is_set():
            try:
                await asyncio.wait_for(self._clear_to_act.wait(), LISTEN_HOLD_TIMEOUT_S)
            except asyncio.TimeoutError:
                if not self._paused:
                    self._clear_to_act.set()
        if self.abort.is_set():
            raise Aborted()

    async def observe(self) -> Observation:
        await self._wait_while_listening()
        self._spoke_during_step = False
        header, jpeg = await self._request("observe", HOST_REPLY_TIMEOUT_S)
        frame = Image.open(io.BytesIO(jpeg)).convert("RGB")
        return Observation(frame, header.get("frontmost_app"), elements.from_wire(header.get("elements")))

    async def settle(self) -> None:
        """Wait until the host reports the screen has stopped changing."""
        await self._request("settle", HOST_REPLY_TIMEOUT_S)

    async def inspect(self, action: Action) -> str | None:
        """The role and label of what is under the action's point, from the host's accessibility view."""
        if action.x is None or action.y is None:
            return None
        try:
            reply = await self._request("inspect", INSPECT_TIMEOUT_S, x=action.x, y=action.y)
        except asyncio.TimeoutError:
            return None
        text = f"{reply.get('role') or ''} {reply.get('label') or ''}".strip()
        return text or None

    async def execute(self, action: Action) -> str:
        await self._wait_while_listening()
        if self._spoke_during_step:
            # Chosen before the user spoke, so it may no longer be what they want.
            return "Error: not run, because the user spoke first. Follow their new instruction."
        reply = await self._request("action", HOST_REPLY_TIMEOUT_S, action=action.to_wire(), description=action.describe())
        if reply.get("ok"):
            return reply.get("message") or "Done."
        return f"Error: {reply.get('message') or 'the action failed'}"

    async def approve(self, action: Action, reason: str) -> bool:
        try:
            reply = await self._request(
                "approval_request", APPROVAL_TIMEOUT_S, action=action.to_wire(), description=action.describe(), reason=reason
            )
        except asyncio.TimeoutError:
            return False
        return bool(reply.get("granted"))

    async def status(self, phase: str, text: str) -> None:
        await self.send("status", phase=phase, text=text)

    # -- incoming ------------------------------------------------------------

    async def handle(self, message) -> None:
        if isinstance(message, bytes):
            header, self._frame_header = self._frame_header, None
            if header is not None and header.get("type") == "audio" and header.get("partial"):
                asyncio.create_task(self._heard_partial(message))
            elif header is not None and header.get("type") == "audio":
                # Transcribing waits its turn on the model thread, so handle it off the receive loop.
                asyncio.create_task(self._heard(message))
            elif header is not None:
                self._resolve(header.get("id"), (header, message))
            return
        msg = json.loads(message)
        match msg.get("type"):
            case "task":
                mode = msg.get("mode") if msg.get("mode") in ("auto", "confirm", "guide") else "auto"
                background = str(msg.get("background") or "").strip()[:60]
                await self._start_task(str(msg.get("text", "")).strip(), mode, msg.get("frontmost_app"), background)
            case "frame" | "audio":
                self._frame_header = msg
            case "listen":
                if msg.get("on") and self.task and not self.task.done():
                    self._clear_to_act.clear()
                elif not self._paused:
                    self._clear_to_act.set()
            case "pause":
                self._paused = bool(msg.get("on")) and self.task is not None and not self.task.done()
                self._clear_to_act.clear() if self._paused else self._clear_to_act.set()
            case "result" | "approval" | "settled" | "element":
                self._resolve(msg.get("id"), msg)
            case "say":
                text = str(msg.get("text", "")).strip()
                if text and self.task and not self.task.done():
                    self._spoke_during_step = True  # a step already chosen may no longer be wanted
                    self.guidance.put_nowait(text)
                elif text:
                    await self._start_task(text)
            case "forget":
                self.history.clear()
            case "abort":
                self._abort()

    async def _heard_partial(self, pcm: bytes) -> None:
        """Live transcript of speech still in progress. Best effort: skipped when the model thread is busy."""
        if self.transcriber is None or self._partial_busy or (self.task and not self.task.done()):
            return
        self._partial_busy = True
        try:
            text = await self.model_call(self.transcriber.transcribe, pcm)
            if text:
                await self.send("heard", text=text, partial=True)
        except Exception:
            pass
        finally:
            self._partial_busy = False

    async def _heard(self, pcm: bytes) -> None:
        """Transcribe one utterance, then stop, steer, or hand the text back as a new task."""
        text, handled = "", "none"
        try:
            if self.transcriber is not None:
                text = await self.model_call(self.transcriber.transcribe, pcm)
            if text and self.task and not self.task.done():
                if asr.is_stop(text):
                    handled = "stop"
                    self._abort()
                else:
                    handled = "guidance"
                    self._spoke_during_step = True
                    self.guidance.put_nowait(text)
            await self.send("heard", text=text, handled=handled)
        except ConnectionClosed:
            pass
        except Exception as e:
            await self.send("error", message=f"Could not transcribe: {type(e).__name__}: {e}")
        finally:
            if handled != "none":
                self._paused = False  # what was said says how to go on
            if not self._paused:
                self._clear_to_act.set()

    def _abort(self) -> None:
        self.abort.set()
        self._paused = False
        self._clear_to_act.set()
        # Unblock anything waiting on the host so the loop can exit promptly.
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(Aborted())

    def _context(self) -> str:  # see also background_hint
        """Earlier tasks and their results, so a follow-up like "now summarise it" makes sense."""
        if not self.history:
            return ""
        lines = ["Earlier in this conversation (for context; the screen may have changed since):"]
        for i, (task, result) in enumerate(self.history, 1):
            lines.append(f"{i}. The user asked: {task}\n   Result: {result}")
        return "\n".join(lines) + "\n\nThe user now asks: "

    def _remember(self, task: str, result: str) -> None:
        self.history.append((task[:300], " ".join(result.split())[:HISTORY_ANSWER_CHARS] or "Done."))
        del self.history[:-HISTORY_TURNS]

    async def _start_task(self, text: str, mode: str = "auto", frontmost_app: str | None = None, background: str = "") -> None:
        if not text:
            return
        if self.task and not self.task.done():
            await self.send("error", message="A task is already running. Press Esc twice to stop it first.")
            return
        self.abort.clear()
        self._paused = False
        self._clear_to_act.set()
        while not self.guidance.empty():
            self.guidance.get_nowait()
        self.task = asyncio.create_task(self._run(text, mode, frontmost_app, background))

    async def _instant(self, text: str, frontmost_app: str | None, metrics: MetricsLog) -> bool:
        """Run `text` without the model if it is a simple command. False means: let the model handle it."""
        actions = instant.match(text, self._last_instant)
        if not actions:
            return False
        started = time.perf_counter()
        ran = []
        for action in actions:
            verdict = safety.review(action, frontmost_app)
            if verdict.decision == "deny":
                return False
            if verdict.decision == "ask" and not await self.approve(action, verdict.reason):
                await self.send("done", outcome="aborted", answer="", steps=len(ran), step_latency={}, instant=True)
                return True
            result = await self.execute(action)
            if result.startswith("Error"):
                # "open YouTube" looks like an app but is not one: the model can work out what was meant.
                if not ran:
                    return False
                break
            ran.append(action)
        self._last_instant = (time.monotonic(), actions)
        metrics.write({
            "run": "instant", "task": text[:500], "did": [a.describe()[:200] for a in ran],
            "executed": round(time.perf_counter() - started, 4),
        })
        self._remember(text, "Done: " + "; ".join(a.describe() for a in ran))
        await self.send("done", outcome="done", answer="", steps=len(ran), step_latency={}, instant=True)
        return True

    async def _run(self, text: str, mode: str = "auto", frontmost_app: str | None = None, background: str = "") -> None:
        path = self.metrics_dir / "steps.jsonl" if self.metrics_dir else None
        metrics = MetricsLog(path)
        try:
            if mode == "auto" and await self._instant(text, frontmost_app, metrics):
                await self.send("status", phase="idle", text="")
                return
            result = await run_task(
                text, self, self.policy, self.model_call, metrics, self.abort, self.guidance, context=background_hint(background) + self._context(), mode=mode
            )
            self._remember(text, result.answer if result.outcome == "done" else f"Not finished ({result.outcome}). {result.answer}")
            await self.send(
                "done",
                outcome=result.outcome,
                answer=result.answer,
                steps=result.steps,
                step_latency=summarise(metrics.records, "action_parsed"),
            )
        except Aborted:
            self._remember(text, "Stopped by the user before it finished.")
            await self.send("done", outcome="aborted", answer="Stopped.", steps=len(metrics.records), step_latency={})
        except (ConnectionClosed, asyncio.CancelledError):
            return  # the host went away; nothing left to tell it
        except Exception as e:  # report, then stay alive for the next task
            await self.send("error", message=f"{type(e).__name__}: {e}")
            await self.send("done", outcome="error", answer="", steps=len(metrics.records), step_latency={})
        try:
            await self.send("status", phase="idle", text="")
        except ConnectionClosed:
            pass


def _stop_with_us(policy: Policy, exit_with_parent: bool) -> None:
    """Take the model's own process down with the engine, however the engine is told to stop.

    With `exit_with_parent`, the host holds the other end of our standard input. It closes when
    the host quits or crashes, on every system, so the engine never outlives it.
    """
    close = getattr(policy, "close", None)

    def stop(*_) -> None:
        if close:
            close()
        os._exit(0)  # a model call may still be running on its thread; do not wait for it

    if close:
        signal.signal(signal.SIGTERM, stop)
    if exit_with_parent:
        def wait_for_parent() -> None:
            while sys.stdin.buffer.read(1024):
                pass
            stop()

        threading.Thread(target=wait_for_parent, name="parent", daemon=True).start()


async def serve_forever(
    port: int, token: str, model: str, metrics_dir: Path | None, policy_kwargs: dict, voice_model: str | None = None,
    exit_with_parent: bool | None = None,  # None: leave signals and standard input alone (tests)
) -> None:
    policy = make_policy(model, **policy_kwargs)
    if exit_with_parent is not None:
        _stop_with_us(policy, exit_with_parent)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="model")
    loaded = asyncio.get_running_loop().run_in_executor(executor, policy.load)
    # Speech to text loads after the main model, on the same thread, and is optional:
    # if it cannot load, typing still works.
    transcriber = asr.make_transcriber(voice_model) if voice_model else None
    voice = {"ok": False}

    def load_voice() -> None:
        try:
            transcriber.load()
            voice["ok"] = True
        except Exception as e:
            print(f"voice disabled: {type(e).__name__}: {e}", flush=True)

    voice_loaded = asyncio.get_running_loop().run_in_executor(executor, load_voice) if transcriber else None
    busy = asyncio.Lock()

    async def handler(ws: ServerConnection) -> None:
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 10))
        except (asyncio.TimeoutError, ValueError, ConnectionClosed):
            await ws.close(4001, "expected hello")
            return
        if hello.get("type") != "hello" or not hmac.compare_digest(str(hello.get("token", "")), token):
            await ws.close(4003, "bad token")
            return
        if busy.locked():
            await ws.close(4009, "another host is connected")
            return
        async with busy:
            session = Session(ws, policy, executor, metrics_dir, transcriber)
            if not loaded.done():
                await session.send("status", phase="loading", text=f"Loading {policy.name}")
            try:
                await loaded
            except Exception as e:
                await session.send("error", message=f"Could not load {policy.name}: {e}")
                return
            if voice_loaded is not None:
                await voice_loaded
            if not voice["ok"]:
                session.transcriber = None
            await session.send("ready", model=policy.name, voice=voice["ok"], elements=bool(getattr(policy, "use_elements", False)))
            try:
                async for message in ws:
                    await session.handle(message)
            except ConnectionClosed:
                pass
            finally:
                session.abort.set()
                if session.task:
                    session.task.cancel()

    # max_size bounds a frame; a 1440-wide JPEG is well under 2 MB.
    try:
        async with serve(handler, "127.0.0.1", port, max_size=8 * 1024 * 1024):
            print(f"skyfall-engine listening on 127.0.0.1:{port} model={model}", flush=True)
            await asyncio.Future()
    finally:
        if close := getattr(policy, "close", None):
            close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Skyfall engine server")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--model", default=os.environ.get("SKYFALL_MODEL") or default_model(), help="MLX model id, a GGUF repo such as owner/name-GGUF:Q4_K_M, or 'mock'")
    ap.add_argument("--thinking", action="store_true", help="let the model reason before each action (slower)")
    ap.add_argument("--keep-images", type=int, default=1, help="screenshots kept in context")
    ap.add_argument(
        "--elements", action="store_true", default=os.environ.get("SKYFALL_ELEMENTS") == "1",
        help="give the model the host's numbered list of on-screen controls, to press by number",
    )
    ap.add_argument("--voice-model", default=os.environ.get("SKYFALL_VOICE_MODEL", asr.DEFAULT_MODEL), help="speech-to-text model; '' to disable voice")
    ap.add_argument("--metrics-dir", default="runs", help="folder for steps.jsonl; '' to disable")
    ap.add_argument("--exit-with-parent", action="store_true", help="stop when standard input closes")
    args = ap.parse_args()

    token = os.environ.get("SKYFALL_TOKEN", "")
    if len(token) < 16:
        sys.exit("SKYFALL_TOKEN must be set to a random string of at least 16 characters")
    kwargs = {} if args.model == "mock" else {"thinking": args.thinking, "keep_images": args.keep_images, "use_elements": args.elements}
    try:
        asyncio.run(serve_forever(args.port, token, args.model, Path(args.metrics_dir) if args.metrics_dir else None, kwargs, None if args.model == "mock" else (args.voice_model or None), args.exit_with_parent))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
