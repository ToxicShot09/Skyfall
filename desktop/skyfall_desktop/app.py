"""Wires the pieces together: window <-> engine <-> screen capture and input.

Everything here runs on the window's thread, except work handed to one of the executors:
`_hands` carries out actions, `_eyes` looks at the screen, `_ears` opens and closes the microphone.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from skyfall_desktop import voice
from skyfall_desktop.actuator import Actuator
from skyfall_desktop.engine_client import EngineClient
from skyfall_desktop.engine_process import EngineProcess
from skyfall_desktop.hud import HUD
from skyfall_desktop.icon import app_icon
from skyfall_desktop.overlay import Overlay
from skyfall_desktop.platform.base import ActionFailed, Desktop, KeyEvents, SetupNeeded, Target
from skyfall_desktop.screen import Screen

MODES = {"auto": "Act for Me", "confirm": "Ask Before Every Step", "guide": "Guide Me (I Do the Clicking)"}
FOCUS_RETURN_MS = 200  # time for the user's app to get the keyboard back
FIRST_LAUNCH = "The first launch downloads several GB, which can take a while."
REPAINT_S = 0.08  # time for the screen to be drawn again after a window was hidden


class _WindowThread(QObject):
    """Runs functions on the window's thread."""

    _call = Signal(object)

    def __init__(self):
        super().__init__()
        self._call.connect(lambda f: f(), Qt.ConnectionType.QueuedConnection)

    def post(self, f: Callable[[], None]) -> None:
        with contextlib.suppress(RuntimeError):  # the app is quitting
            self._call.emit(f)

    def run(self, f: Callable[[], object], timeout: float = 5):
        """Run it and wait for the result. Not for use on the window's thread."""
        result: Future = Future()

        def call() -> None:
            try:
                result.set_result(f())
            except Exception as e:
                result.set_exception(e)

        self.post(call)
        return result.result(timeout)


class SkyfallApp:
    def __init__(self, desktop: Desktop, engine_process: EngineProcess | None = None, settings: QSettings | None = None):
        self.desktop = desktop
        self._settings = settings or QSettings("Skyfall", "Skyfall")
        self._process = engine_process or EngineProcess()
        self._engine: EngineClient | None = None
        self._window = _WindowThread()
        self._hands, self._eyes, self._ears = (ThreadPoolExecutor(1, thread_name_prefix=n) for n in ("hands", "eyes", "ears"))

        saved = self._settings.value("mode", "auto")
        self.mode = saved if saved in MODES else "auto"
        self._speak_answers = self._settings.value("speakReplies", False, type=bool)
        self._started = self.ready = self.running = self._voice_ready = False
        self._aborted = threading.Event()
        self._stop_reason: str | None = None
        self._pending_approval: int | None = None
        self._steps: list[str] = []
        self._problem = ""  # the engine's latest error, until it is shown with what it ended
        self._retry: Callable[[], None] = lambda: None
        self._last_inspected: tuple[float, float, float, Target | None] = (-1, -1, 0, None)

        self._talking = self._hands_free = self._hearing = False
        self._talk_started = 0.0
        self._recorder = voice.Recorder()
        self._listener = voice.Listener(
            voice.SpeechDetector(
                on_start=lambda: self._window.post(self._speech_started),
                on_partial=lambda pcm: self._window.post(lambda: self._speech_so_far(pcm)),
                on_utterance=lambda pcm: self._window.post(lambda: self._speech_ended(pcm)),
                on_false_start=lambda: self._window.post(self._speech_was_noise),
            )
        )

        self._menu = self._build_menu()
        self.hud = HUD(self._menu, transparent=desktop.composited)
        self.overlay = Overlay(desktop.composited)
        self._in_pictures: set[QWidget] = set()  # our windows that the system cannot leave out of screenshots
        self.hud.on_submit, self.hud.on_stop, self.hud.on_approval = self.submit, self.abort, self._answer_approval
        self.hud.on_toggle_listening, self.hud.on_escape, self.hud.on_close = self._toggle_hands_free, desktop.stop_speaking, self._window_closed
        for window in (self.hud, self.overlay):
            window.on_shown = lambda window=window: self._leave_out_of_pictures(window)

        self._tray = QSystemTrayIcon(app_icon())
        self._tray.setToolTip("Skyfall")
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(lambda why: self.show() if why == QSystemTrayIcon.ActivationReason.Trigger else None)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()
        else:
            self.hud.close_button.setToolTip("Quit")  # with no tray icon there would be no way back

        self.actuator = Actuator(desktop, is_aborted=self._aborted.is_set, make_way=self._make_way)
        self.screen = Screen(desktop, out_of_sight=self._out_of_sight)
        if hasattr(desktop, "is_own_input"):
            desktop.is_own_input = lambda is_escape: self.actuator.just_pressed_escape() if is_escape else self.actuator.just_acted()

    # -- starting and quitting

    def start(self) -> None:
        self.hud.reveal()
        self._set_up()

    def _set_up(self) -> None:
        self.hud.set_mode("running")
        self.hud.stop.hide()
        self.hud.set_activity("thinking")
        self.hud.set_status("Starting…")

        def work() -> None:
            try:
                self.desktop.start()
            except SetupNeeded as e:
                title, detail = e.title, e.detail
            except Exception as e:
                title, detail = "Could not start", f"{type(e).__name__}: {e}"
            else:
                self._window.post(self._desktop_ready)
                return
            self._window.post(lambda: self._needs_user(title, detail, self._set_up))

        self._eyes.submit(work)

    def _needs_user(self, title: str, detail: str, retry: Callable[[], None]) -> None:
        self._retry = retry
        self.hud.reveal()
        self.hud.set_mode("setup")
        self.hud.set_activity("problem")
        self.hud.set_status(title, detail)

    def _desktop_ready(self) -> None:
        post = self._window.post
        took_over = None
        # Off by default: stopping on any touch of the mouse or keyboard gets in the way more than it helps.
        if os.environ.get("SKYFALL_STOP_ON_INPUT") == "1":
            took_over = lambda: post(self._user_took_over)  # noqa: E731
        self.desktop.listen_to_keys(
            KeyEvents(
                stop=lambda: post(self.abort),
                escape=lambda: post(self.desktop.stop_speaking),  # one Esc is enough to stop it talking
                talk=lambda down: post(self._talk_began if down else self._talk_ended),
                took_over=took_over,
                lost_access=lambda reason: post(lambda: self._lost_access(reason)),
                hints_changed=lambda: post(self._hints_changed),
            )
        )
        self._start_engine()

    def _start_engine(self) -> None:
        self.hud.set_mode("idle")
        self.hud.set_activity("thinking")
        self.hud.set_status("Starting the model…", FIRST_LAUNCH)
        try:
            url, token = self._process.start()
        except OSError as e:
            self._needs_user("Could not start the engine", str(e), self._start_engine)
            return
        client = EngineClient(
            url,
            token,
            on_message=lambda m: self._window.post(lambda: self._handle(m) if client is self._engine else None),
            on_disconnect=lambda why: self._window.post(lambda: self._engine_stopped(why) if client is self._engine else None),
            is_engine_running=self._process.is_running,
        )
        self._engine, self._problem = client, ""
        client.start()

    def _engine_stopped(self, why: str) -> None:
        self.ready = self.running = False
        self._pending_approval = None
        self._aborted.set()  # whatever is being typed or dragged right now
        self._engine = None
        self.overlay.clear()
        self._process.stop(wait=2)
        self._needs_user("The engine stopped", f"{self._problem or why}\nLog: {self._process.log}", self._start_engine)

    def _lost_access(self, reason: str) -> None:
        self.abort(reason="screen sharing was ended")
        self.ready = False
        self.hud.reveal()
        self.hud.set_activity("problem")
        self.hud.set_status("Skyfall can no longer see the screen", reason)

    def quit(self) -> None:
        QApplication.quit()

    def close(self) -> None:
        """Let go of everything. Called once, when the app ends."""
        self._aborted.set()
        engine, self._engine = self._engine, None
        if engine:
            engine.close()
        self.desktop.stop_speaking()
        self._tray.hide()
        self.hud.hide()
        self.overlay.hide()
        for executor in (self._hands, self._eyes, self._ears):
            executor.shutdown(wait=False, cancel_futures=True)
        with contextlib.suppress(Exception):
            if self._listener.listening:
                self._listener.stop()
            if self._recorder.recording:
                self._recorder.stop()
        self.desktop.close()
        self._process.stop()

    # -- menu

    def _build_menu(self) -> QMenu:
        menu = QMenu()

        def add(title: str, action: Callable[[], None]) -> QAction:
            item = menu.addAction(title)
            item.triggered.connect(lambda: action())
            return item

        add("Show Skyfall", self.show)
        add("Stop Current Task", self.abort)
        add("Start a New Conversation", self._forget)
        menu.addSeparator()
        group = QActionGroup(menu)
        for key, title in MODES.items():
            item = add(title, lambda key=key: self._choose_mode(key))
            item.setCheckable(True)
            item.setChecked(key == self.mode)
            group.addAction(item)
        menu.addSeparator()
        self._speak_item = add("Speak Answers Aloud", self._toggle_speak)
        self._speak_item.setCheckable(True)
        self._speak_item.setChecked(self._speak_answers)
        menu.addSeparator()
        add("Quit Skyfall", self.quit)
        return menu

    def show(self) -> None:
        """Bring the window back, from the tray or by opening Skyfall again."""
        if self.running:
            self.hud.reveal()
        else:
            self.hud.focus_input()

    def _window_closed(self) -> None:
        if self._tray.isVisible():
            self.hud.hide_for_user()
        else:
            self.quit()

    def _choose_mode(self, mode: str) -> None:
        self.mode = mode
        self._settings.setValue("mode", mode)

    def _toggle_speak(self) -> None:
        self._speak_answers = not self._speak_answers
        self._speak_item.setChecked(self._speak_answers)
        self._settings.setValue("speakReplies", self._speak_answers)
        if not self._speak_answers:
            self.desktop.stop_speaking()

    def _forget(self) -> None:
        """Skyfall reminds the model of the last few tasks and answers; this clears that."""
        self._send({"type": "forget"})
        if self.ready and not self.running:
            self.hud.set_status("Ready", "Started a new conversation.")

    # -- keeping Skyfall's own windows out of the way

    def _leave_out_of_pictures(self, window: QWidget) -> None:
        # Each time it is shown, since the system may have made a new window for it.
        if self.desktop.hide_from_capture(int(window.winId())):
            self._in_pictures.discard(window)
        else:
            self._in_pictures.add(window)

    @contextlib.contextmanager
    def _out_of_sight(self) -> Iterator[None]:
        """Hide what would show in a screenshot. Most systems need this; Windows can leave windows out by itself."""

        def vanish() -> list[QWidget]:
            windows = [w for w in self._in_pictures if w.isVisible()]
            for w in windows:
                w.setWindowOpacity(0) if self.desktop.composited else w.hide()
            return windows

        def return_(windows: list[QWidget]) -> None:
            for w in windows:
                w.setWindowOpacity(1)
                if not self.desktop.composited:
                    w.show()

        windows = self._window.run(vanish)
        try:
            if windows:
                time.sleep(REPAINT_S)
            yield
        finally:
            if windows:
                self._window.post(lambda: return_(windows))

    @contextlib.contextmanager
    def _make_way(self, x: float, y: float) -> Iterator[None]:
        """Keep Skyfall's clicks from landing on its own window."""
        in_the_way = self._window.run(lambda: self.hud.covers(x, y) and (self.hud.hide() or True))
        try:
            if in_the_way:
                time.sleep(REPAINT_S)
            yield
        finally:
            if in_the_way:
                self._window.post(self.hud.show)

    # -- tasks

    @property
    def _idle_hint(self) -> str:
        stop = self.desktop.stop_hint
        if self._hands_free:
            return "Listening. Just say what you want, or type it. Say “stop” to stop a task."
        if self._voice_ready and self.desktop.talk_hint:
            return f"Type a task, or {self.desktop.talk_hint} and speak. {stop}"
        return f"Type a task and press Enter. {stop}"

    def _hints_changed(self) -> None:
        if self.ready and not self.running and self.hud.status.text() == "Ready":
            self.hud.set_status("Ready", self._idle_hint)

    def _send(self, message: dict) -> None:
        if self._engine:
            self._engine.send(message)

    def submit(self, text: str) -> bool:
        """Start a task. False if Skyfall is not ready for one."""
        if not self.ready or self.running:
            return False
        self.running = True
        self._aborted.clear()
        self._stop_reason = None
        self._steps, self._problem = [], ""
        self.hud.set_mode("running")
        self.hud.release_focus()  # keystrokes must go to the user's app from here on
        self.hud.set_status("Working on it", text)
        self.hud.set_activity("thinking")
        self.desktop.stop_speaking()
        task = {"type": "task", "text": text, "mode": self.mode}

        def send() -> None:
            if app := self._frontmost_app():
                task["frontmost_app"] = app
            self._window.post(deliver)

        def deliver() -> None:
            if self._aborted.is_set():  # stopped before it began
                self._handle({"type": "done", "outcome": "aborted", "steps": 0})
            else:
                self._send(task)

        QTimer.singleShot(FOCUS_RETURN_MS, lambda: self._eyes.submit(send))
        return True

    def _frontmost_app(self) -> str | None:
        try:
            return self.desktop.frontmost_app()
        except Exception as e:
            print(f"could not tell which app is in front: {type(e).__name__}: {e}", flush=True)
            return None

    def abort(self, reason: str | None = None) -> None:
        if not self.running or self._aborted.is_set():
            return
        self._aborted.set()
        self._stop_reason = reason
        self._send({"type": "abort"})
        self.hud.set_status(f"{reason[0].upper()}{reason[1:]}. Stopping…" if reason else "Stopping…")

    def _user_took_over(self) -> None:
        if self._pending_approval is None:
            self.abort(reason="you took control")

    def _answer_approval(self, granted: bool) -> None:
        if self._pending_approval is None:
            if granted:  # the same button says "Try again" when something was missing
                retry, self._retry = self._retry, lambda: None
                retry()
            return
        request, self._pending_approval = self._pending_approval, None
        self.overlay.clear()
        self.hud.set_approval_titles()
        self.hud.set_activity("thinking")
        self.hud.set_mode("running")
        self._send({"type": "approval", "id": request, "granted": granted})

    # -- voice

    def _speech_started(self) -> None:
        # While Skyfall is talking, the microphone hears Skyfall: do not take that as the user.
        if not self._hands_free or self._pending_approval is not None or not self.ready or self.desktop.is_speaking():
            return
        self._hearing = True
        self.hud.set_activity("listening")
        if self.running:
            self._send({"type": "listen", "on": True})  # pause the task
        self.hud.set_status("Listening…")

    def _speech_so_far(self, pcm: bytes) -> None:
        if self._hearing and not self.running and self._engine:
            self._engine.send_audio(pcm, partial=True)

    def _speech_ended(self, pcm: bytes) -> None:
        if self._hearing and self._engine:
            self._hearing = False
            self.hud.set_activity("thinking" if self.running else "idle")
            self._engine.send_audio(pcm)

    def _speech_was_noise(self) -> None:
        if self._hearing:
            self._hearing = False
            self._carry_on()

    def _carry_on(self, idle_detail: str | None = None) -> None:
        """Nothing was said: back to how it was."""
        self._send({"type": "listen", "on": False})
        self.hud.set_activity("thinking" if self.running else "idle")
        self.hud.set_status("Working on it" if self.running else "Ready", "" if self.running else idle_detail or self._idle_hint)

    def _toggle_hands_free(self) -> None:
        if not self._voice_ready:
            return
        turn_on = not self._hands_free

        def work() -> None:
            try:
                self._listener.start() if turn_on else self._listener.stop()
            except Exception as e:
                message = str(e)
                self._window.post(lambda: self.hud.set_status("Could not use the microphone", message))
                return
            self._window.post(lambda: self._hands_free_changed(turn_on))

        self._ears.submit(work)

    def _hands_free_changed(self, on: bool) -> None:
        self._hands_free, self._hearing = on, False
        self._settings.setValue("handsFree", on)
        self.hud.set_listening(on)
        if not on:
            self._send({"type": "listen", "on": False})
        if self.ready and not self.running:
            self.hud.set_activity("idle")
            self.hud.set_status("Ready", self._idle_hint)

    def _talk_began(self) -> None:
        if not self._voice_ready or not self.ready or self._pending_approval is not None or self._hands_free or self._talking:
            return
        self._talking, self._talk_started = True, time.monotonic()
        if self.running:
            self._send({"type": "listen", "on": True})  # pause the task
        self.hud.set_activity("listening")
        self.hud.set_status("Listening…", "Let go when you are done.")

        def work() -> None:
            try:
                self._recorder.start()
            except Exception as e:
                message = str(e)

                def failed() -> None:
                    self._talking = False
                    self._carry_on()
                    self.hud.set_status("Could not use the microphone", message)

                self._window.post(failed)

        self._ears.submit(work)

    def _talk_ended(self) -> None:
        if not self._talking:
            return
        self._talking = False
        held = time.monotonic() - self._talk_started

        def work() -> None:
            if self._recorder.recording:
                pcm = self._recorder.stop()
                self._window.post(lambda: recorded(pcm))

        def recorded(pcm: bytes) -> None:
            if held < 0.35 or len(pcm) < 6_000 or not self._engine:
                self._carry_on()  # a quick tap is not speech
                return
            self.hud.set_activity("thinking" if self.running else "idle")
            self.hud.set_status("Transcribing…")
            self._engine.send_audio(pcm)

        self._ears.submit(work)

    def _heard(self, text: str, handled: str) -> None:
        # With the microphone always open, a stray word or a cough must not start a task.
        if self._hands_free and handled == "none" and len(text.split()) < 2:
            if not self.running:
                self.hud.set_status("Ready", self._idle_hint)
            return
        if not text:
            self.hud.set_status("Working on it" if self.running else "Ready", "I did not catch that.")
        elif handled == "stop":
            self._aborted.set()
            self._stop_reason = "you said stop"
            self.hud.set_status("Stopping…", f"Heard: {text}")
        elif handled == "guidance":
            self.hud.set_status("Working on it", f"Heard: {text}")
        else:
            self.submit(text)  # nothing was running, so this is a new task

    # -- marks on the screen

    def _inspect(self, x: float, y: float) -> Target | None:
        """The control under a point. Remembered briefly: the engine asks, then the mark for the same spot does."""
        lx, ly, when, target = self._last_inspected
        if (lx, ly) == (x, y) and time.monotonic() - when < 2:
            return target
        try:
            target = self.desktop.inspect(x, y)
        except Exception as e:
            print(f"could not look at the control: {type(e).__name__}: {e}", flush=True)
            target = None
        self._last_inspected = (x, y, time.monotonic(), target)
        return target

    def _mark(self, action: dict, text: str, seconds: float | None = 1.1, arrow: bool = False) -> None:
        """Mark where an action happens: an outline of the control if it is known, else a ring."""
        x, y = action.get("x"), action.get("y")
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            return
        pointer = self.desktop.pointer() if arrow else None
        request = self._pending_approval

        def work() -> None:
            target = self._inspect(x, y)
            self._window.post(lambda: draw(target.rect if target else None))

        def draw(outline) -> None:
            if seconds is None and self._pending_approval != request:
                return  # answered before the mark was ready
            self.overlay.mark((x, y), text, seconds, outline, pointer)

        self._hands.submit(work)

    # -- messages from the engine

    def _handle(self, m: dict) -> None:
        handler = getattr(self, f"_on_{m.get('type')}", None)
        if handler:
            handler(m)

    def _on_ready(self, m: dict) -> None:
        self.ready = True
        self._voice_ready = bool(m.get("voice"))
        if self._voice_ready and (problem := voice.available()):
            print(f"voice is off: {problem}", flush=True)
            self._voice_ready = False
        self.hud.set_mode("idle")
        self.hud.set_activity("idle")
        self.hud.set_listening(self._hands_free, available=self._voice_ready)
        self.hud.set_status("Ready", self._idle_hint)
        # Come back the way the user left it.
        if self._voice_ready and not self._hands_free and self._settings.value("handsFree", False, type=bool):
            self._toggle_hands_free()

    def _on_observe(self, m: dict) -> None:
        if self.running and not self._hearing:
            self.hud.set_activity("thinking")
        engine = self._engine

        def work() -> None:
            try:
                jpeg = self.screen.frame()
            except Exception as e:
                message = str(e) or type(e).__name__
                engine.send({"type": "abort"})
                self._window.post(lambda: failed(message))
                return
            engine.send_frame(m["id"], jpeg, self._frontmost_app())

        def failed(message: str) -> None:
            self._stop_reason = f"the screen could not be captured ({message})"

        self._eyes.submit(work)

    def _on_settle(self, m: dict) -> None:
        engine = self._engine

        def work() -> None:
            try:
                self.screen.wait_until_settled()
            except Exception as e:
                print(f"could not watch the screen: {type(e).__name__}: {e}", flush=True)
            engine.send({"type": "settled", "id": m["id"]})

        self._eyes.submit(work)

    def _on_inspect(self, m: dict) -> None:
        engine = self._engine

        def work() -> None:
            target = self._inspect(m["x"], m["y"])
            engine.send({"type": "element", "id": m["id"]} | ({"role": target.role, "label": target.label} if target else {}))

        self._hands.submit(work)

    def _on_action(self, m: dict) -> None:
        action, description, engine = m["action"], m.get("description") or "Acting", self._engine
        self.hud.set_status(description)
        self.hud.set_activity("acting")
        self._steps.append(description)
        reply = {"type": "result", "id": m["id"]}
        if action.get("kind") == "note":
            # Windows and Linux do not yet draw notes in clear space as the Mac app does: the
            # text is shown as a label on the thing itself, for long enough to read.
            self._mark(action, action.get("text") or "", seconds=20)
            self._send(reply | {"ok": True, "message": "The note is on the screen for the user."})
            return
        if action.get("kind") == "point":
            # Pointing only draws, with an arrow from the pointer, and leaves it up for a while.
            self._mark(action, action.get("text") or action.get("element") or "", seconds=12, arrow=True)
            self._send(reply | {"ok": True, "message": "Highlighted it on screen for the user."})
            return
        self._mark(action, description)

        def work() -> None:
            if self._aborted.is_set():
                engine.send(reply | {"ok": False, "message": "Stopped by the user."})
                return
            try:
                engine.send(reply | {"ok": True, "message": self.actuator.perform(action)})
            except ActionFailed as e:
                engine.send(reply | {"ok": False, "message": str(e)})
            except Exception as e:
                print(f"action failed: {type(e).__name__}: {e}", flush=True)
                engine.send(reply | {"ok": False, "message": f"It did not work: {type(e).__name__}"})

        self._hands.submit(work)

    def _on_approval_request(self, m: dict) -> None:
        self._pending_approval = m["id"]
        description, reason = m.get("description") or "", m.get("reason") or ""
        guide = reason == "guide"
        self.hud.set_mode("approval")
        self.hud.set_activity("waiting")
        if guide:  # Skyfall points, the user acts
            self._steps.append(description)
            self.hud.set_approval_titles("I did it", "Skip")
            self.hud.set_status(f"Your turn: {description}", "Do this step yourself, then click “I did it”. Skyfall will not click or type.")
        else:
            self.hud.set_approval_titles()
            why = reason if reason.startswith("you ") else f"the {reason or 'action may be hard to undo'}"
            self.hud.set_status(f"Allow this? {description}", f"Asking because {why}.")
            QApplication.beep()
        self.hud.reveal()  # an approval needs the user, even if they closed the window
        self._mark(m.get("action") or {}, description, seconds=None, arrow=guide)

    def _on_status(self, m: dict) -> None:
        if m.get("phase") == "loading":
            self.hud.set_status("Loading the model…", f"{m.get('text') or ''}\n{FIRST_LAUNCH}".strip())

    def _on_done(self, m: dict) -> None:
        self.running = False
        self._pending_approval = None
        self.overlay.clear()
        self.hud.set_approval_titles()
        self.hud.set_mode("idle")
        outcome, answer, count = m.get("outcome") or "", m.get("answer") or "", m.get("steps") or 0
        self.hud.set_activity("problem" if outcome == "error" else "idle")
        steps, self._steps = self._steps, []
        if m.get("instant"):
            # A simple command that ran without the model: nothing to report beyond what it did.
            self.hud.set_status("Done" if outcome == "done" else "Stopped", ", ".join(steps))
            return
        detail = f"{count} step{'' if count == 1 else 's'}"
        if median := (m.get("step_latency") or {}).get("p50"):
            detail += f", {median:.1f} s per step (median)"
        if outcome == "aborted":
            self.hud.set_status(f"Stopped: {self._stop_reason}" if self._stop_reason else "Stopped", detail)
            return
        if self._speak_answers and outcome == "done" and answer:
            self.desktop.speak(answer)
        title = "Done" if outcome == "done" else "Could not finish"
        answer = answer or self._problem
        record = "**Steps**\n" + "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1)) if steps else ""
        if text := "\n\n".join(part for part in (answer, record) if part):
            self.hud.reveal()
            self.hud.show_answer(text, title, detail)
        else:
            self.hud.set_status(title, detail)

    def _on_heard(self, m: dict) -> None:
        if not m.get("partial"):
            self._heard(m.get("text") or "", m.get("handled") or "none")
        elif self._hearing and not self.running:
            self.hud.set_status("Listening…", m.get("text") or "")

    def _on_error(self, m: dict) -> None:
        self._problem = m.get("message") or ""
        self.hud.set_activity("problem")
        self.hud.set_status("Something went wrong", self._problem)
