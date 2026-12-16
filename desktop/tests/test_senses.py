"""Screen settling, finding apps, hearing speech, and the keys that work everywhere."""

import io

import numpy as np
import pytest
from fakes import FakeDesktop
from PIL import Image, ImageDraw

from skyfall_desktop.apps import match_app
from skyfall_desktop.platform.base import KeyEvents
from skyfall_desktop.platform.hotkeys import KeyWatcher
from skyfall_desktop.platform.linux_common import clean_env, installed_apps
from skyfall_desktop.screen import Screen, changed_fraction
from skyfall_desktop.voice import FRAME, SpeechDetector


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def screen_that(changes_until):
    clock, desktop = Clock(), FakeDesktop()

    def draw():
        if clock.now < changes_until:
            desktop.image = Image.new("RGB", (1920, 1080), (int(clock.now * 2000) % 256,) * 3)

    desktop.on_grab = draw
    return Screen(desktop, clock=clock, sleep=clock.sleep), clock


def test_a_still_screen_is_settled_quickly():
    screen, clock = screen_that(changes_until=0)
    screen.wait_until_settled()
    assert clock.now < 0.35


def test_waits_for_a_moving_screen_but_not_forever():
    screen, clock = screen_that(changes_until=0.4)
    screen.wait_until_settled(timeout=2)
    assert 0.5 < clock.now < 0.75
    screen, clock = screen_that(changes_until=99)
    screen.wait_until_settled()
    assert 0.8 <= clock.now < 0.9


def test_a_blinking_caret_does_not_count_as_movement():
    a = Image.new("L", (160, 100), 255)
    b = a.copy()
    ImageDraw.Draw(b).rectangle((10, 10, 11, 16), fill=0)
    assert 0 < changed_fraction(a, b) < 0.03


def test_frame_is_a_jpeg_at_the_models_size():
    image = Image.open(io.BytesIO(Screen(FakeDesktop(), width=1280).frame()))
    assert (image.format, image.size) == ("JPEG", (1280, 720))


APPS = {1: "Microsoft Edge", 2: "Word Viewer", 3: "Word", 4: "Barcode Reader", 5: "Visual Studio Code", 6: "Files"}


@pytest.mark.parametrize(
    ("said", "found"), [("edge", 1), ("word", 3), ("Code", 5), ("visual studio", 5), ("files", 6), ("File", None), ("studio visual", None), ("", None), ("!", None)]
)
def test_match_app(said, found):
    assert match_app(said, APPS) == found


def test_installed_linux_apps(tmp_path):
    mine, system = tmp_path / "mine/applications", tmp_path / "system/applications"
    (system / "kde").mkdir(parents=True)
    mine.mkdir(parents=True)
    entry = "[Desktop Entry]\nType=Application\nName={}\nExec=x %U\n{}"
    (system / "browser.desktop").write_text(entry.format("Firefox", "GenericName=Web Browser\nName[de]=Feuerfuchs\n\n[Desktop Action new]\nName=New Window\n"))
    (system / "hidden.desktop").write_text(entry.format("Helper", "NoDisplay=true\n"))
    (system / "kde" / "dolphin.desktop").write_text(entry.format("Dolphin", ""))
    (system / "old.desktop").write_text(entry.format("Old name", ""))
    (mine / "old.desktop").write_text(entry.format("New name", ""))
    (system / "broken.desktop").write_bytes(b"\xff\xfe nonsense")
    names, kinds = installed_apps([tmp_path / "mine", tmp_path / "system", tmp_path / "missing"])
    assert sorted(names.values()) == ["Dolphin", "Firefox", "New name"]
    assert list(kinds.values()) == ["Web Browser"]


def test_apps_get_the_users_environment(monkeypatch):
    import sys

    if sys.platform == "win32":
        pytest.skip("about Linux paths, which are joined with a colon")

    from skyfall_desktop.platform import linux_common

    ours = f"{sys.prefix}/bin"
    monkeypatch.setattr(linux_common, "_ORIGINAL_ENV", {"PATH": f"{ours}:/usr/bin", "SKYFALL_TOKEN": "secret", "VIRTUAL_ENV": "x", "LANG": "C"})
    assert clean_env() == {"PATH": "/usr/bin", "LANG": "C"}


def sound(seconds, level, seed=1):
    rng = np.random.default_rng(seed)
    samples = (rng.normal(0, level, int(seconds * 16_000)) * 32767).clip(-32768, 32767).astype("<i2")
    return [samples[i : i + FRAME].tobytes() for i in range(0, len(samples) - FRAME + 1, FRAME)]


def listen(*parts):
    heard = []
    detector = SpeechDetector(
        on_start=lambda: heard.append("start"),
        on_partial=lambda pcm: heard.append("partial"),
        on_utterance=lambda pcm: heard.append(round(len(pcm) / 32_000, 1)),
        on_false_start=lambda: heard.append("false start"),
    )
    for part in parts:
        for frame in part:
            detector.feed(frame)
    return heard


def test_speech_is_cut_out_of_the_quiet_around_it():
    heard = listen(sound(1, 0.002), sound(2, 0.1), sound(1.5, 0.002))
    assert heard[0] == "start" and "partial" in heard
    assert 2.8 <= heard[-1] <= 3.4  # with a little before and the pause after


def test_a_short_stop_is_heard_but_a_click_is_not():
    assert listen(sound(1, 0.002), sound(0.25, 0.1), sound(1, 0.002))[-1] > 0.8
    assert listen(sound(1, 0.002), sound(0.06, 0.2), sound(1, 0.002)) == []
    assert listen(sound(1, 0.002), sound(0.13, 0.2), sound(1, 0.002)) == ["start", "false start"]


def test_steady_noise_becomes_the_background():
    assert listen(sound(3, 0.011)) == []


def watch(took_over=False):
    clock, seen = Clock(), []
    events = KeyEvents(
        stop=lambda: seen.append("stop"), escape=lambda: seen.append("escape"), talk=lambda down: seen.append(f"talk {down}"),
        took_over=(lambda: seen.append("took over")) if took_over else None, open=lambda: seen.append("open"),
    )  # fmt: skip
    return KeyWatcher(events, escape="esc", talk="talk", opens=("space", ({"ctrl"}, {"alt", "alt left"})), clock=clock), clock, seen


def tap(watcher, key, mine=False):
    watcher.pressed(key, mine)
    watcher.released(key, mine)


def test_escape_twice_stops():
    watcher, clock, seen = watch()
    tap(watcher, "esc")
    clock.now = 0.3
    tap(watcher, "esc")
    assert seen == ["escape", "escape", "stop"]


def test_the_shortcut_that_opens_skyfall_needs_all_its_keys():
    watcher, _, seen = watch()
    tap(watcher, "space")
    watcher.pressed("ctrl", False)
    tap(watcher, "space")
    watcher.pressed("alt left", False)
    tap(watcher, "space", mine=True)
    assert seen == []
    tap(watcher, "space")
    assert seen == ["open"]


def test_loudness_is_the_most_since_it_was_last_asked():
    from skyfall_desktop.voice import Loudness

    loudness = Loudness()
    for level in (1000, 16384, 2000):
        loudness.add(np.full(FRAME, level, dtype="<i2").tobytes())
    assert loudness.take() == 0.5 and loudness.take() == 0


def test_two_slow_escapes_do_not_stop_and_neither_does_holding_it():
    watcher, clock, seen = watch()
    tap(watcher, "esc")
    clock.now = 0.8
    for _ in range(5):  # held down, the key repeats
        watcher.pressed("esc", False)
        clock.now += 0.03
    assert "stop" not in seen


def test_skyfalls_own_keys_are_ignored():
    watcher, _, seen = watch(took_over=True)
    tap(watcher, "esc", mine=True)
    tap(watcher, "esc", mine=True)
    watcher.clicked(mine=True)
    assert seen == []


def test_talk_key_reports_down_and_up_once():
    watcher, _, seen = watch()
    for _ in range(4):
        watcher.pressed("talk", False)
    watcher.released("talk", False)
    assert seen == ["talk True", "talk False"]


def test_taking_over_needs_a_deliberate_movement():
    watcher, clock, seen = watch(took_over=True)
    for x in (0, 10, 20):
        watcher.moved(x, 0, False)
    assert seen == []
    watcher.moved(90, 0, False)
    assert seen == ["took over"]
    clock.now = 5
    watcher.moved(91, 0, False)
    assert seen == ["took over"]
    tap(watcher, "a")
    assert seen == ["took over"] * 2
