"""The microphone: push to talk, and hands-free listening that finds where speech starts and ends.

Audio is 16 kHz mono 16-bit, kept in memory only for as long as one utterance.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable

import numpy as np

SAMPLE_RATE = 16_000
MAX_SECONDS = 60
FRAME = 320  # samples: 20 ms
FRAME_BYTES = FRAME * 2


def available() -> str | None:
    """None if there is a microphone to use, else why not."""
    try:
        import sounddevice

        sounddevice.query_devices(kind="input")
        return None
    except OSError as e:  # the PortAudio library is missing
        return f"The PortAudio library is not installed ({e})."
    except Exception as e:
        return f"No microphone is available ({e})."


def _rms(frame: bytes) -> float:
    samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768
    return float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0


class Loudness:
    """How loud the microphone has been since the last time someone asked. The window draws it."""

    def __init__(self):
        self._most = 0.0

    def add(self, frame: bytes) -> None:
        self._most = max(self._most, _rms(frame))

    def take(self) -> float:
        most, self._most = self._most, 0.0
        return most


loudness = Loudness()


class Mic:
    """Open only between `start` and `stop`."""

    def __init__(self, on_frame: Callable[[bytes], None]):
        self._on_frame = on_frame
        self._stream = None

    def start(self) -> None:
        import sounddevice

        def arrived(data, *_) -> None:
            frame = bytes(data)
            loudness.add(frame)
            self._on_frame(frame)

        self._stream = sounddevice.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME, callback=arrived)
        self._stream.start()

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()


class Recorder:
    """Records from `start` to `stop`, for the talk key."""

    def __init__(self):
        self._mic = Mic(self._add)
        self._lock = threading.Lock()
        self._pcm = bytearray()
        self.recording = False

    def _add(self, frame: bytes) -> None:
        with self._lock:
            if len(self._pcm) < MAX_SECONDS * SAMPLE_RATE * 2:
                self._pcm += frame

    def start(self) -> None:
        with self._lock:
            self._pcm.clear()
        self._mic.start()
        self.recording = True

    def so_far(self) -> bytes:
        with self._lock:
            return bytes(self._pcm)

    def stop(self) -> bytes:
        self.recording = False
        self._mic.stop()
        with self._lock:
            return bytes(self._pcm)


class SpeechDetector:
    """Splits a stream of 20 ms frames into utterances, by loudness against the room's background."""

    def __init__(
        self,
        on_start: Callable[[], None],
        on_partial: Callable[[bytes], None],  # the utterance so far, about every 0.7 s
        on_utterance: Callable[[bytes], None],
        on_false_start: Callable[[], None],  # something loud that was too short to be speech
    ):
        self.on_start, self.on_partial, self.on_utterance, self.on_false_start = on_start, on_partial, on_utterance, on_false_start
        self._noise = 0.003
        self.reset()

    def reset(self) -> None:
        self._before: deque[bytes] = deque(maxlen=25)  # the 0.5 s before speech is detected
        self._utterance = bytearray()
        self._speaking = False
        self._loud_run = self._quiet_run = self._voiced = self._since_partial = 0

    def feed(self, frame: bytes) -> None:
        level = _rms(frame)
        loud = level > max(self._noise * 2.5, 0.012)
        if not self._speaking:
            if not loud:
                self._noise = min(0.05, self._noise * 0.95 + level * 0.05)
            self._loud_run = self._loud_run + 1 if loud else 0
            self._before.append(frame)
            if self._loud_run >= 6:  # 120 ms of sound
                self._speaking = True
                self._utterance = bytearray(b"".join(self._before))
                self._before.clear()
                self._voiced, self._quiet_run, self._since_partial = self._loud_run, 0, 0
                self.on_start()
            return
        self._utterance += frame
        if loud:
            self._voiced, self._quiet_run = self._voiced + 1, 0
        else:
            self._quiet_run += 1
        self._since_partial += 1
        if self._since_partial >= 35 and self._quiet_run < 10:
            self._since_partial = 0
            self.on_partial(bytes(self._utterance))
        too_long = len(self._utterance) >= 30 * SAMPLE_RATE * 2
        if self._quiet_run >= 40 or too_long:  # 0.8 s of quiet ends the utterance
            done, voiced = bytes(self._utterance), self._voiced
            self.reset()
            if voiced >= 8:  # "stop" is only about 0.2 s of sound
                self.on_utterance(done)
            else:
                self.on_false_start()


class Listener:
    """Hands-free: the microphone stays open and feeds a SpeechDetector."""

    def __init__(self, detector: SpeechDetector):
        self._detector = detector
        self._mic = Mic(detector.feed)
        self.listening = False

    def start(self) -> None:
        self._detector.reset()
        self._mic.start()
        self.listening = True

    def stop(self) -> None:
        self.listening = False
        self._mic.stop()
