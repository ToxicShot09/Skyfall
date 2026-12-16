"""The desktop portal and the accessibility service, against a stand-in bus."""

import os
import sys
import time

import pytest
from fakes import FakeBus

pytest.importorskip("jeepney")
if sys.platform == "win32":
    pytest.skip("only used on Linux", allow_module_level=True)

from jeepney import FileDescriptor  # noqa: E402

from skyfall_desktop.platform import atspi, portal  # noqa: E402
from skyfall_desktop.platform.base import ActionFailed, Target  # noqa: E402
from skyfall_desktop.platform.dbus import Bus, Portal, PortalDenied  # noqa: E402

SESSION = "/org/freedesktop/portal/desktop/session/1_42/s"
REQUEST = "org.freedesktop.portal.Request"


class FakePortal:
    """Answers like xdg-desktop-portal: a request path at once, the result later as a signal."""

    def __init__(self, declines=(), devices=3, stream=None):
        self.bus = FakeBus(self._answer)
        self.declines, self.devices = declines, devices
        self.stream = stream if stream is not None else {"size": ("(ii)", (1920, 1080)), "pipewire-serial": ("t", 77)}

    def _answer(self, name, path, method, body):
        short = method.removeprefix("org.freedesktop.portal.")
        if method == "org.freedesktop.DBus.Properties.Get":
            return "v", (("u", {"AvailableCursorModes": 7, "version": 2}[body[1]]),)
        results = {
            "RemoteDesktop.CreateSession": {"session_handle": ("s", SESSION)},
            "RemoteDesktop.SelectDevices": {},
            "ScreenCast.SelectSources": {},
            "RemoteDesktop.Start": {"devices": ("u", self.devices), "streams": ("a(ua{sv})", [(51, self.stream)]), "restore_token": ("s", "remember-me")},
            "GlobalShortcuts.CreateSession": {"session_handle": ("s", SESSION)},
            "GlobalShortcuts.BindShortcuts": {"shortcuts": ("a(sa{sv})", [("stop", {"trigger_description": ("s", "Ctrl+Alt+.")}), ("talk", {"trigger_description": ("s", "Ctrl+Alt+Space")}), ("open", {"trigger_description": ("s", "Ctrl+Alt+/")})])},
        }
        if short in results:
            token = body[-1]["handle_token"][1]
            handle = f"/org/freedesktop/portal/desktop/request/1_42/{token}"
            code = 1 if short in self.declines else 0
            self.bus.emit(handle, REQUEST, "Response", "ua{sv}", (code, {} if code else results[short]))
            return "o", (handle,)
        return None

    def asked(self, method):
        return next(body for _, _, m, body in self.bus.calls if m == f"org.freedesktop.portal.{method}")


def open_session(fake, tmp_path, on_closed=lambda: None):
    session = portal.RemoteSession(Portal(Bus(router=fake.bus)), tmp_path / "state" / "token")
    session.open(on_closed)
    return session


def test_asks_for_one_screen_and_both_input_devices(tmp_path):
    fake = FakePortal()
    session = open_session(fake, tmp_path)
    assert (session.node, session.serial, session.size) == (51, 77, (1920, 1080))
    devices = fake.asked("RemoteDesktop.SelectDevices")[1]
    assert devices["types"] == ("u", 3) and devices["persist_mode"] == ("u", 2) and "restore_token" not in devices
    sources = fake.asked("ScreenCast.SelectSources")[1]
    assert sources["types"] == ("u", 1) and sources["multiple"] == ("b", False) and sources["cursor_mode"] == ("u", 2)


def test_the_answer_is_remembered_for_next_time(tmp_path):
    open_session(FakePortal(), tmp_path)
    saved = tmp_path / "state" / "token"
    assert saved.read_text() == "remember-me"
    assert saved.stat().st_mode & 0o777 == 0o600
    again = FakePortal()
    open_session(again, tmp_path)
    assert again.asked("RemoteDesktop.SelectDevices")[1]["restore_token"] == ("s", "remember-me")


@pytest.mark.parametrize("options", [{"declines": ("RemoteDesktop.Start",)}, {"devices": 2}])
def test_a_no_is_reported(tmp_path, options):
    with pytest.raises(PortalDenied):
        open_session(FakePortal(**options), tmp_path)


def test_input_goes_out_in_the_desktops_own_units(tmp_path):
    fake = FakePortal()
    session = open_session(fake, tmp_path)
    fake.bus.calls.clear()
    session.move(0.5, 1.0)
    session.button("left", True)
    session.scroll(-2, 3)
    session.key(0xFF0D, True)
    assert [(m.rsplit(".", 1)[1], *body[2:]) for _, _, m, body in fake.bus.calls] == [
        ("NotifyPointerMotionAbsolute", 51, 960.0, 1079.0),
        ("NotifyPointerButton", 272, 1),
        ("NotifyPointerAxisDiscrete", 0, 3),
        ("NotifyPointerAxisDiscrete", 1, -2),
        ("NotifyKeyboardKeysym", 0xFF0D, 1),
    ]
    assert all(body[0] == SESSION for _, _, _, body in fake.bus.calls)


def test_ending_the_session_is_noticed_and_input_then_fails(tmp_path):
    fake, closed = FakePortal(), []
    session = open_session(fake, tmp_path, on_closed=lambda: closed.append(True))
    fake.bus.emit(SESSION, "org.freedesktop.portal.Session", "Closed", "a{sv}", ({},))
    deadline = time.monotonic() + 2
    while not closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert closed
    fake.bus._answer = lambda *call: TimeoutError("gone")
    with pytest.raises(ActionFailed):
        session.move(0, 0)


def test_shortcuts_report_presses_of_their_own_session_only():
    fake, seen = FakePortal(), []
    bound = portal.Shortcuts(Portal(Bus(router=fake.bus))).bind(lambda name, down: seen.append((name, down)))
    assert bound == {"stop": "Ctrl+Alt+.", "talk": "Ctrl+Alt+Space", "open": "Ctrl+Alt+/"}
    where = ("/org/freedesktop/portal/desktop", "org.freedesktop.portal.GlobalShortcuts")
    fake.bus.emit(*where, "Activated", "osta{sv}", ("/someone/else", "stop", 1, {}))
    fake.bus.emit(*where, "Activated", "osta{sv}", (SESSION, "talk", 2, {}))
    fake.bus.emit(*where, "Deactivated", "osta{sv}", (SESSION, "talk", 3, {}))
    deadline = time.monotonic() + 2
    while len(seen) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sorted(seen) == [("talk", False), ("talk", True)]


def test_gstreamer_command_follows_the_installed_version():
    new = portal.gstreamer_command(7, 51, 77, (1280, 720), "target-object always-copy do-timestamp")
    assert "target-object=77" in new and "fd=7" in new and "always-copy=true" in new
    old = portal.gstreamer_command(7, 51, 77, (1280, 720), "path fd")
    assert "path=51" in old and not any(a.startswith(("target-object", "always-copy", "do-timestamp")) for a in old)
    assert "video/x-raw,format=RGBx,width=1280,height=720" in new


def video(script, size=(40, 20)):
    return portal.Video([sys.executable, "-c", f"import sys, time\nout = sys.stdout.buffer\nn = {size[0] * size[1] * 4}\n{script}"], size)


def test_video_gives_the_newest_picture_and_keeps_it():
    v = video("for i in range(5):\n  out.write(bytes([i]) * n)\nout.flush()\ntime.sleep(30)")
    try:
        assert set(v.latest()) == {4}
        assert set(v.latest()) == {4}  # nothing new: the screen has not changed
    finally:
        v.close()


def test_video_of_a_screen_that_never_stops_moving():
    v = video("i = 0\nwhile True:\n  out.write(bytes([i % 250]) * n); out.flush(); i += 1; time.sleep(0.005)")
    try:
        start = time.monotonic()
        v.latest()
        first = v.latest()
        assert time.monotonic() - start < 5
        assert v.latest() != first
    finally:
        v.close()


def test_video_that_ends_is_an_error():
    v = video("out.write(b'x' * (n // 2))")
    with pytest.raises(ActionFailed):
        v.latest()
    v.close()


# -- accessibility

A = "org.a11y.atspi.Accessible."
C = "org.a11y.atspi.Component."
NULL = ("", "/org/a11y/atspi/null")


class FakeTree:
    """Apps, windows and controls: {(bus, path): {name, role, states, box, children, at, parent}}."""

    def __init__(self, nodes, pids):
        self.nodes, self.pids = nodes, pids
        self.slow: set[str] = set()
        self.bus = FakeBus(self._answer)

    def _answer(self, name, path, method, body):
        if name in self.slow:
            time.sleep(0.02)
            return TimeoutError()
        if method.endswith("GetConnectionUnixProcessID"):
            return "u", (self.pids[body[0]],)
        node = self.nodes[name, path]
        if method == "org.freedesktop.DBus.Properties.Get":
            value = node.get("name", "") if body[1] == "Name" else node.get("parent", NULL)
            return "v", (("s" if body[1] == "Name" else "(so)", value),)
        if method == A + "GetChildren":
            return "a(so)", (node.get("children", []),)
        if method == A + "GetState":
            bits = sum(1 << b for b in node.get("states", []))
            return "au", ([bits & 0xFFFFFFFF, bits >> 32],)
        if method == A + "GetRoleName":
            return "s", (node["role"],)
        if method == C + "GetExtents":
            return "(iiii)", (node["box"],)
        if method == C + "GetAccessibleAtPoint":
            return "(so)", (node.get("at", NULL),)
        raise AssertionError(method)


ROOT = ("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root")


def tree():
    shell, editor, vault = (":1.1", "/r"), (":1.2", "/r"), (":1.3", "/r")
    window, label, button, secret, area = ((":1.2", f"/{n}") for n in ("w", "label", "button", "secret", "area"))
    nodes = {
        ROOT: {"children": [shell, editor, vault]},
        shell: {"name": "gnome-shell", "children": [(":1.1", "/w")]},
        (":1.1", "/w"): {"states": [1, 25]},
        editor: {"name": "Text Editor", "children": [window]},
        window: {"role": "frame", "states": [25], "box": (100, 50, 800, 600), "at": label},
        label: {"role": "label", "name": "Save", "box": (110, 60, 30, 10), "at": label, "parent": button},
        button: {"role": "push button", "name": "Save  file", "box": (100, 54, 96, 54), "parent": window},
        secret: {"role": "password text", "name": "Password", "box": (0, 0, 50, 20), "parent": window},
        area: {"role": "filler", "name": "", "box": (0, 0, 500, 500), "parent": window},
        vault: {"name": "KeePassXC", "children": [(":1.3", "/w")]},
        (":1.3", "/w"): {"states": [1, 25]},
    }  # fmt: skip
    return FakeTree(nodes, {":1.1": 10, ":1.2": 20, ":1.3": 30})


def test_active_app_skips_the_shell():
    fake = tree()
    assert atspi.Accessibility(Bus(router=fake.bus)).active_app() == "KeePassXC"


def test_an_app_that_hangs_does_not_hide_the_active_one():
    fake = tree()
    fake.slow = {":1.2"}
    assert atspi.Accessibility(Bus(router=fake.bus)).active_app() == "KeePassXC"


def test_no_active_app():
    fake = tree()
    fake.nodes[":1.3", "/w"]["states"] = [25]
    assert atspi.Accessibility(Bus(router=fake.bus)).active_app() is None


SCREEN = (100, 0, 960, 540)  # a monitor that does not start at the corner


def test_a_label_inside_a_button_is_the_button():
    target = atspi.Accessibility(Bus(router=tree().bus)).target_at(20, 115, 65, *SCREEN)
    assert target == Target("button", "Save file", (0.0, 0.1, 0.1, 0.1))


def test_password_fields_and_plain_areas():
    fake = tree()
    fake.nodes[":1.2", "/w"]["at"] = (":1.2", "/secret")
    assert atspi.Accessibility(Bus(router=fake.bus)).target_at(20, 115, 65, *SCREEN).role == "password field"
    fake.nodes[":1.2", "/w"]["at"] = (":1.2", "/area")
    assert atspi.Accessibility(Bus(router=fake.bus)).target_at(20, 115, 65, *SCREEN) == Target("area", "", None)


def test_nothing_to_report_outside_the_window_or_for_another_process():
    access = atspi.Accessibility(Bus(router=tree().bus))
    assert access.target_at(20, 5, 5, *SCREEN) is None
    assert access.target_at(999, 115, 65, *SCREEN) is None


def test_file_descriptors_come_through():
    read, write = os.pipe()

    class WithVideo(FakeBus):
        def send_and_get_reply(self, message, *, timeout=None):
            from types import SimpleNamespace

            from jeepney import MessageType

            return SimpleNamespace(header=SimpleNamespace(message_type=MessageType.method_return), body=(FileDescriptor(read),))

    session = portal.RemoteSession(Portal(Bus(router=WithVideo(None))), None)
    assert session.video() == read
    os.close(read)
    os.close(write)


# -- the Wayland desktop as a whole


@pytest.fixture
def wayland(monkeypatch, tmp_path):
    from skyfall_desktop.platform import wayland as module

    fake = FakePortal()
    commands = []

    class FakeVideo:
        size = (1280, 720)

        def __init__(self, command, size, pass_fds):
            commands.append((command, size, pass_fds))

        def latest(self):
            return bytes([10, 20, 30, 0]) * (1280 * 720)

        def close(self): ...

    read, write = os.pipe()
    monkeypatch.setattr(module, "Bus", lambda: Bus(router=fake.bus))
    monkeypatch.setattr(module, "Video", FakeVideo)
    monkeypatch.setattr(module, "gstreamer_properties", lambda: "target-object")
    monkeypatch.setattr(module, "_state_dir", lambda: tmp_path)
    monkeypatch.setattr(module.RemoteSession, "video", lambda self: read)
    monkeypatch.setattr(atspi.Accessibility, "_connect", staticmethod(lambda: Bus(router=tree().bus)))
    desktop = module.WaylandDesktop()
    desktop.start()
    yield desktop, fake, commands
    desktop.close()
    os.close(write)


def typed(fake):
    return [body[2:] for _, _, m, body in fake.bus.calls if m.endswith("NotifyKeyboardKeysym")]


def test_wayland_picture_and_app(wayland):
    desktop, _, commands = wayland
    assert commands[0][1] == (1280, 720) and len(commands[0][2]) == 1
    assert desktop.grab().getpixel((5, 5)) == (10, 20, 30)
    assert desktop.frontmost_app() == "KeePassXC"


def test_wayland_typing_and_shortcuts(wayland):
    desktop, fake, _ = wayland
    desktop.type_text("é€")
    assert typed(fake) == [(0xE9, 1), (0xE9, 0), (0x010020AC, 1), (0x010020AC, 0)]
    fake.bus.calls.clear()
    desktop.press(["ctrl", "shift"], "n")
    assert typed(fake) == [(0xFFE3, 1), (0xFFE1, 1), (ord("n"), 1), (ord("n"), 0), (0xFFE1, 0), (0xFFE3, 0)]


def test_wayland_keys_and_their_names(wayland):
    from skyfall_desktop.platform.base import KeyEvents

    desktop, fake, _ = wayland
    seen = []
    assert desktop.stop_keys == desktop.talk_keys == desktop.open_keys == ()
    desktop.listen_to_keys(
        KeyEvents(
            stop=lambda: seen.append("stop"), escape=lambda: None, talk=lambda down: seen.append(down),
            lost_access=lambda why: seen.append("lost"), keys_changed=lambda: seen.append("keys"), open=lambda: seen.append("open"),
        )
    )  # fmt: skip

    def wait_for(what):
        deadline = time.monotonic() + 2
        while what not in seen and time.monotonic() < deadline:
            time.sleep(0.01)
        assert what in seen

    wait_for("keys")
    assert (desktop.stop_keys, desktop.talk_keys, desktop.open_keys) == (("Ctrl+Alt+.",), ("Ctrl+Alt+Space",), ("Ctrl+Alt+/",))
    fake.bus.emit("/org/freedesktop/portal/desktop", "org.freedesktop.portal.GlobalShortcuts", "Activated", "osta{sv}", (SESSION, "stop", 1, {}))
    wait_for("stop")
    fake.bus.emit("/org/freedesktop/portal/desktop", "org.freedesktop.portal.GlobalShortcuts", "Activated", "osta{sv}", (SESSION, "open", 2, {}))
    wait_for("open")
    fake.bus.emit(SESSION, "org.freedesktop.portal.Session", "Closed", "a{sv}", ({},))
    wait_for("lost")


def test_a_wayland_desktop_without_remote_control_says_so(monkeypatch):
    from skyfall_desktop.platform import wayland as module
    from skyfall_desktop.platform.base import SetupNeeded

    monkeypatch.setattr(module, "gstreamer_properties", lambda: "")
    monkeypatch.setattr(module, "Bus", lambda: Bus(router=FakeBus(lambda *call: TimeoutError())))
    with pytest.raises(SetupNeeded, match="X11 session"):
        module.WaylandDesktop().start()
