"""The whole app with a stand-in desktop and the real engine, running its scripted model."""

import sys

import pytest
from fakes import FakeDesktop, visible_words
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QSystemTrayIcon

from skyfall_desktop import app as app_module
from skyfall_desktop.app import SkyfallApp
from skyfall_desktop.engine_process import EngineProcess
from skyfall_desktop.platform.base import Target


@pytest.fixture
def make_app(qt, until, tmp_path, monkeypatch):
    monkeypatch.setenv("SKYFALL_MODEL", "mock")
    monkeypatch.setenv("SKYFALL_VOICE_MODEL", "")
    monkeypatch.delenv("SKYFALL_ENGINE_URL", raising=False)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    apps = []

    def make(desktop=None, ready=True):
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        app = SkyfallApp(desktop or FakeDesktop(), EngineProcess(tmp_path, ("--metrics-dir", "")), settings)
        apps.append(app)
        app.start()
        if ready:
            until(lambda: app.ready, 30)
        return app

    yield make
    for app in apps:
        app.close()


class Engine:
    """Records what the app sends, in place of a connection."""

    def __init__(self, app):
        self.sent = []
        if app._engine:
            app._engine.close()
        app._engine = self

    def send(self, message, data=None):
        self.sent.append(message)

    def send_frame(self, request_id, jpeg, frontmost_app):
        self.sent.append({"type": "frame", "id": request_id, "jpeg": jpeg, "frontmost_app": frontmost_app})

    def send_audio(self, pcm, partial=False):
        self.sent.append({"type": "audio", "partial": partial, "bytes": len(pcm)})

    def close(self): ...

    def last(self, kind):
        return next((m for m in reversed(self.sent) if m["type"] == kind), None)


def shown(app):
    return visible_words(app.hud)


def ask_for(app, text):
    app.hud.field.setPlainText(text)
    app.hud._submit()


def test_a_task_from_start_to_finish(make_app, until):
    app = make_app()
    assert app.hud.phase == "ready" and app.hud.field.isVisible()
    ask_for(app, "write a note")
    assert app.running and app.hud.field.toPlainText() == "" and not app.hud.field.isVisible()
    assert "Working" in shown(app) and "write a note" in shown(app) and "Esc | Esc | to stop" in shown(app)
    until(lambda: app.running is False, 30)
    did = [d for d in app.desktop.did if d[0] != "inspect"]
    assert any(d[0] == "press" for d in did) and any(d[0] == "type" for d in did)
    assert "Done" in shown(app) and " steps  ·  " in shown(app)
    app.hud.steps_toggle.click()
    assert app.hud.steps and all(text in shown(app) for text, _ in app.hud.steps)
    assert app.hud.field.isVisible() and not app.overlay.isVisible()


def test_a_finished_task_can_be_run_again_or_put_away(make_app):
    app = make_app()
    engine = Engine(app)
    app.submit("open the calculator")
    app._handle({"type": "done", "outcome": "done", "answer": "It is open.", "steps": 2})
    assert "It is open." in shown(app)
    app._speech_was_noise()  # a noise in the room does not take the answer away
    app.hud.again.click()
    assert app.running and app.hud.task == "open the calculator"
    app._handle({"type": "done", "outcome": "done", "answer": "Open.", "steps": 1})
    app.hud.clear_button.click()
    assert app.hud.phase == "ready" and "Open." not in shown(app) and engine is app._engine


def test_the_engine_stops_with_the_app(make_app, until):
    app = make_app()
    process = app._process._process
    app.close()
    assert process.poll() is not None
    assert app.desktop.closed


def test_stopping_before_the_task_reaches_the_engine(make_app, until):
    app = make_app()
    app.submit("write a note")
    app.abort()
    until(lambda: not app.running)
    assert "Stopped" in shown(app)
    assert not [d for d in app.desktop.did if d[0] in ("press", "type")]


def test_a_task_typed_too_early_starts_by_itself(make_app, until):
    app = make_app(ready=False)
    ask_for(app, "too early")
    assert not app.running and "too early" in shown(app) and not app.hud.field.isVisible()
    app.hud.change.click()  # it can still be changed
    assert app.hud.field.toPlainText() == "too early" and app.hud.queued == ""
    ask_for(app, "write a note")
    until(lambda: app.running, 30)
    assert app.hud.task == "write a note" and app.hud.queued == ""
    until(lambda: not app.running, 30)


def test_missing_setup_is_explained_and_can_be_tried_again(make_app, until):
    app = make_app(FakeDesktop(problems=[("xdotool is not installed", "Install it")]), ready=False)
    until(lambda: app.hud.phase == "setup")
    assert "xdotool is not installed" in shown(app) and "Install it" in shown(app)
    app.hud.try_again.click()
    until(lambda: app.ready, 30)
    assert app.hud.phase == "ready" and not app.hud.try_again.isVisible()


def test_an_engine_that_dies_can_be_started_again(make_app, until):
    app = make_app()
    app._process._process.kill()
    until(lambda: app.hud.phase == "failed")
    assert "The engine stopped" in shown(app) and app.hud.open_log.isVisible() and not app.ready
    app.hud.try_again.click()
    until(lambda: app.ready, 30)


def test_why_the_model_did_not_load_is_kept(make_app, until, monkeypatch):
    monkeypatch.setenv("SKYFALL_MODEL", "someone/Model-GGUF")
    monkeypatch.setenv("SKYFALL_LLAMA_SERVER", "/nowhere/llama-server")
    app = make_app(ready=False)
    until(lambda: app.hud.title == "The engine stopped", 60)
    assert "/nowhere/llama-server" in shown(app)


def test_approval(make_app, until):
    app = make_app()
    engine = Engine(app)
    app.running = True
    app.desktop.target = Target("button", "Send", (0.4, 0.4, 0.1, 0.05))
    request = {"type": "approval_request", "id": 9, "description": "Click “Send”", "reason": "button may send something", "action": {"kind": "click", "x": 0.45, "y": 0.42}}
    app.hud.hide_for_user()
    app._handle(request)
    assert app.hud.isVisible() and app.hud.allow.isVisible() and app.hud.deny.isVisible()
    assert "Needs your OK" in shown(app) and "Click “Send” | Asking because the button may send something." in shown(app)
    until(lambda: app.overlay.isVisible())
    assert app.overlay._outline is not None
    app.hud.deny.click()
    assert engine.last("approval") == {"type": "approval", "id": 9, "granted": False}
    assert not app.overlay.isVisible() and not app.hud.allow.isVisible()
    app.hud.on_approval(True)  # a second answer goes nowhere
    assert len([m for m in engine.sent if m["type"] == "approval"]) == 1


def test_an_approval_nobody_answered_goes_away(make_app):
    app = make_app()
    engine = Engine(app)
    app.submit("send it")
    app._handle({"type": "approval_request", "id": 9, "description": "Click “Send”", "reason": "button may send something", "action": {}})
    app._handle({"type": "observe", "id": 10})  # the engine took it as a no, and went on
    assert app.hud.phase == "working" and app._pending_approval is None
    app.hud.on_approval(True)
    assert engine.last("approval") is None


def test_pausing_and_saying_what_to_do_differently(make_app, until):
    app = make_app()
    engine = Engine(app)
    app.submit("book a table")
    until(lambda: engine.last("task"))
    app._handle({"type": "action", "id": 1, "action": {"kind": "click", "x": 0.1, "y": 0.9}, "description": "Click “Eight o’clock”"})
    app.hud.pause.click()
    assert engine.last("pause") == {"type": "pause", "on": True} and app.hud.phase == "paused"
    until(lambda: app.hud.field.isVisible() and not app.hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
    ask_for(app, "make it seven")
    assert app.hud.phase == "working" and app.hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    until(lambda: engine.last("pause")["on"] is False)
    assert engine.sent.index(engine.last("say")) < engine.sent.index(engine.last("pause"))  # or it would go on the old way
    assert engine.last("say")["text"] == "make it seven" and app.hud.steps[-1] == ("Make it seven", "said")
    app.hud.pause.click()
    app.hud.carry_on.click()
    assert app.hud.phase == "working" and len([m for m in engine.sent if m["type"] == "say"]) == 1
    app.hud.pause.click()
    app.hud.stop_paused.click()
    assert engine.last("abort") and "Stopping" in shown(app)
    app._handle({"type": "done", "outcome": "aborted", "steps": 1})
    assert app.hud.phase == "stopped" and not app.paused


def test_guide_mode_points_and_waits(make_app, until):
    app = make_app()
    engine = Engine(app)
    app.running = True
    app._handle({"type": "approval_request", "id": 3, "description": "Click “File”", "reason": "guide", "action": {"kind": "click", "x": 0.8, "y": 0.8}})
    assert (app.hud.allow.text(), app.hud.deny.text()) == ("I did it", "Skip")
    until(lambda: app.overlay.isVisible())
    assert app.overlay._arrow is not None
    app.hud.allow.click()
    assert engine.last("approval")["granted"] is True
    assert app.hud.phase == "working"


def test_skyfall_never_clicks_its_own_window(make_app, until, qt):
    app = make_app()
    engine = Engine(app)
    app.running = True
    screen = qt.primaryScreen().geometry()
    middle = app.hud.frameGeometry().center()
    x, y = middle.x() / screen.width(), middle.y() / screen.height()
    visible = []
    button = app.desktop.button
    app.desktop.button = lambda name, down: (visible.append(app.hud.isVisible()), button(name, down))
    app._handle({"type": "action", "id": 1, "action": {"kind": "click", "x": x, "y": y}, "description": "Click"})
    until(lambda: engine.last("result"))
    assert engine.last("result")["ok"] and visible == [False, False]
    until(app.hud.isVisible)
    visible.clear()
    app._handle({"type": "action", "id": 2, "action": {"kind": "click", "x": 0.1, "y": 0.9}, "description": "Click"})
    until(lambda: engine.last("result")["id"] == 2)
    assert visible == [True, True]


@pytest.mark.parametrize("composited", [True, False])
def test_skyfalls_windows_are_not_in_its_pictures(make_app, until, composited):
    desktop = FakeDesktop(hides_windows=False)
    desktop.composited = composited
    app = make_app(desktop)
    engine = Engine(app)
    seen = []
    desktop.on_grab = lambda: seen.append(app.hud.isVisible() and app.hud.windowOpacity() > 0)
    app._handle({"type": "observe", "id": 5})
    until(lambda: engine.last("frame"))
    assert seen[-1] is False
    assert engine.last("frame")["jpeg"][:2] == b"\xff\xd8" and engine.last("frame")["frontmost_app"] == "Notepad"
    until(lambda: app.hud.isVisible() and app.hud.windowOpacity() == 1)


def test_windows_left_out_by_the_system_stay_visible(make_app, until):
    app = make_app()
    engine = Engine(app)
    seen = []
    app.desktop.on_grab = lambda: seen.append(app.hud.isVisible())
    app._handle({"type": "observe", "id": 5})
    until(lambda: engine.last("frame"))
    assert all(seen)


def test_a_screen_that_cannot_be_captured_stops_the_task(make_app, until):
    app = make_app()
    engine = Engine(app)
    app.running = True

    def fail():
        raise OSError("no picture")

    app.desktop.on_grab = fail
    app._handle({"type": "observe", "id": 5})
    until(lambda: app._stop_reason)
    assert engine.last("abort")
    app._handle({"type": "done", "outcome": "aborted", "steps": 1})
    assert "no picture" in shown(app)


def test_esc_twice_stops_a_running_task(make_app, until):
    app = make_app()
    engine = Engine(app)
    app.running = True
    app.desktop.events.stop()
    until(lambda: engine.last("abort"))
    assert "Stopping" in shown(app)
    app._handle({"type": "action", "id": 4, "action": {"kind": "write", "text": "no"}, "description": "Type"})
    until(lambda: engine.last("result"))
    assert engine.last("result")["ok"] is False and ("type", "no") not in app.desktop.did


def test_failed_actions_are_reported_to_the_model(make_app, until):
    app = make_app()
    engine = Engine(app)
    app._handle({"type": "action", "id": 4, "action": {"kind": "key", "keys": "hyper+x"}, "description": "Press"})
    until(lambda: engine.last("result"))
    assert engine.last("result") == {"type": "result", "id": 4, "ok": False, "message": "Unknown key “hyper+x”."}


def test_engine_errors_stay_readable_after_the_task_ends(make_app):
    app = make_app()
    Engine(app)
    app.submit("count the files")
    app._handle({"type": "error", "message": "ValueError: out of memory"})
    app._handle({"type": "done", "outcome": "error", "answer": "", "steps": 0})
    assert "Something went wrong" in shown(app) and "out of memory" in shown(app)
    app.hud.try_again.click()
    assert app.running and app.hud.task == "count the files"


class FakeMic:
    recording = listening = False

    def __init__(self, pcm=b"\0" * 64_000):
        self.pcm = pcm

    def so_far(self):
        return self.pcm

    def start(self):
        self.recording = self.listening = True

    def stop(self):
        self.recording = self.listening = False
        return self.pcm


@pytest.fixture
def voiced(make_app, monkeypatch):
    monkeypatch.setattr(app_module.voice, "available", lambda: None)
    app = make_app()
    engine = Engine(app)
    app._recorder = app._listener = FakeMic()
    app._handle({"type": "ready", "voice": True})
    return app, engine


def test_hold_to_talk(voiced, until):
    app, engine = voiced
    assert "Hold | right Ctrl | to talk" in shown(app)
    app.desktop.events.talk(True)
    until(lambda: app._recorder.recording)
    assert "Listening" in shown(app)
    until(lambda: engine.last("audio"))  # what was said so far, for the live transcript
    assert engine.last("audio")["partial"]
    app._handle({"type": "heard", "text": "open the", "partial": True})
    assert "open the" in shown(app)
    app.desktop.events.talk(False)
    until(lambda: not engine.last("audio")["partial"])
    assert app.hud.phase == "transcribing"
    app._handle({"type": "heard", "text": "open the calculator", "handled": "none"})
    until(lambda: engine.last("task"))
    assert engine.last("task") == {"type": "task", "text": "open the calculator", "mode": "auto", "frontmost_app": "Notepad"}


def test_a_quick_tap_on_the_talk_key_is_nothing(voiced, until):
    app, engine = voiced
    app.desktop.events.talk(True)
    until(lambda: app._recorder.recording)
    app.desktop.events.talk(False)
    until(lambda: engine.last("listen") == {"type": "listen", "on": False})
    assert engine.last("audio") is None and app.hud.phase == "ready"


def test_hands_free(voiced, until):
    app, engine = voiced
    app.hud.listen.click()
    until(lambda: app._hands_free)
    assert app.hud.listen.accessibleName() == "Stop listening hands-free" and "Listening for you" in shown(app)
    app._speech_started()
    assert app.hud.phase == "listening"
    app._speech_ended(b"\0" * 32_000)
    assert engine.last("audio")["partial"] is False
    app._handle({"type": "heard", "text": "hm", "handled": "none"})  # one stray word starts nothing
    assert not app.running
    assert app.hud.phase == "ready"
    app._handle({"type": "heard", "text": "open settings", "handled": "none"})
    assert app.running
    app._handle({"type": "done", "outcome": "done", "answer": "Here they are.", "steps": 1})
    app.hud.listen.click()
    until(lambda: not app._hands_free)
    assert "Here they are." in shown(app)


def test_speaking_during_a_task_redirects_it(voiced):
    app, engine = voiced
    app._hands_free = True
    app.submit("book a table")
    app._speech_started()
    assert engine.last("listen") == {"type": "listen", "on": True} and app.hud.phase == "listening"
    app._speech_ended(b"\0" * 32_000)
    app._handle({"type": "heard", "text": "make it seven", "handled": "guidance"})
    assert app.hud.phase == "working" and "Make it seven" in shown(app)
    app._handle({"type": "heard", "text": "stop", "handled": "stop"})
    assert "Stopping" in shown(app)
    app._handle({"type": "done", "outcome": "aborted", "steps": 1})
    assert "You said stop." in shown(app)


def test_skyfall_does_not_listen_to_itself(voiced, until):
    app, engine = voiced
    app._hands_free = True
    app.desktop.is_speaking = lambda: True
    app._speech_started()
    assert not app._hearing


def test_answers_can_be_spoken(make_app):
    app = make_app()
    Engine(app)
    app._toggle_speak()
    app.running = True
    app._handle({"type": "done", "outcome": "done", "answer": "It is noon.", "steps": 1})
    assert app.desktop.said == ["It is noon."]


def test_choices_are_remembered(make_app):
    first = make_app()
    first._choose_mode("guide")
    first._toggle_speak()
    first._settings.sync()
    first.hud.begin_task("water the plants")
    first._settings.sync()
    second = make_app(ready=False)
    assert second.mode == "guide" and second._speak_answers and second.hud.mode == "guide"
    assert second.hud.recents == ["water the plants"]
    second.hud.forget_recents()
    assert second.hud.recents == [] and not second._settings.contains("recentTasks")


def test_the_shortcut_opens_skyfall(make_app, until):
    app = make_app()
    app.hud.hide_for_user()
    app.desktop.events.open()
    until(app.hud.isVisible)
    app.hud.tuck(True)
    app.desktop.events.open()
    until(lambda: not app.hud.tucked)
    Engine(app)
    app.submit("count the files")
    app.desktop.events.open()  # during a task it puts the panel away, and never takes the keyboard
    until(lambda: app.hud.tucked)
    assert app.hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus


def test_closing_hides_with_a_tray_and_quits_without(make_app, monkeypatch):
    app = make_app()
    app.hud.close_button.click()
    assert not app.hud.isVisible()
    app.show()
    assert app.hud.isVisible()
    quits = []
    monkeypatch.setattr(app, "quit", lambda: quits.append(1))
    app._tray.hide()
    app.hud.close_button.click()
    assert quits == [1]


def test_losing_the_screen_is_explained(make_app, until):
    app = make_app()
    Engine(app)
    app.running = True
    app.desktop.events.lost_access("Screen sharing was ended.")
    until(lambda: not app.ready)
    assert "Skyfall can no longer see the screen" in shown(app) and "Screen sharing was ended." in shown(app)
    app._handle({"type": "done", "outcome": "aborted", "steps": 1})
    assert "Skyfall can no longer see the screen" in shown(app)  # the reason stays


@pytest.mark.skipif(sys.platform == "win32", reason="reads the process list")
def test_the_token_is_not_on_the_command_line(make_app):
    import subprocess

    app = make_app()
    process = app._process._process
    line = subprocess.run(["ps", "-o", "args=", "-p", str(process.pid)], capture_output=True, text=True).stdout
    assert "skyfall_engine.server" in line and app._engine._token not in line
