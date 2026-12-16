"""The connection to the engine. The messages are described in engine/skyfall_engine/server.py."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from queue import Queue

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


class EngineClient:
    """Callbacks run on this client's own thread. `send` never waits and works from any thread."""

    def __init__(
        self,
        url: str,
        token: str,
        on_message: Callable[[dict], None],
        on_disconnect: Callable[[str], None],
        is_engine_running: Callable[[], bool] = lambda: True,
        connect_timeout: float = 180,  # the first start on a slow disk takes a while
    ):
        self._url, self._token = url, token
        self._on_message, self._on_disconnect, self._is_engine_running = on_message, on_disconnect, is_engine_running
        self._timeout = connect_timeout
        self._outbox: Queue[tuple[dict, bytes | None] | None] = Queue()
        self._closed = threading.Event()
        self._socket = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="engine client", daemon=True).start()

    def close(self) -> None:
        self._closed.set()
        self._outbox.put(None)
        if self._socket:
            self._socket.close()

    def send(self, message: dict, data: bytes | None = None) -> None:
        """Send a message, and right after it the binary part if it has one."""
        self._outbox.put((message, data))

    def send_frame(self, request_id: int, jpeg: bytes, frontmost_app: str | None) -> None:
        self.send({"type": "frame", "id": request_id} | ({"frontmost_app": frontmost_app} if frontmost_app else {}), jpeg)

    def send_audio(self, pcm: bytes, partial: bool = False) -> None:
        self.send({"type": "audio"} | ({"partial": True} if partial else {}), pcm)

    def _connect(self):
        deadline = time.monotonic() + self._timeout
        while not self._closed.is_set():
            try:
                # Straight to this computer: never through a proxy from the environment.
                opening = connect(self._url, max_size=8 * 1024 * 1024, open_timeout=5, compression=None, proxy=None)
                # The library wants a `with` block. `close` and the end of `_run` do the closing instead,
                # so that failing to connect can be told apart from losing the connection.
                return opening.__enter__()
            except (OSError, TimeoutError, WebSocketException) as e:
                if not self._is_engine_running():
                    raise ConnectionError("The engine stopped while starting") from None
                if time.monotonic() > deadline:
                    raise ConnectionError(f"Could not reach the engine: {e}") from None
                self._closed.wait(0.3)
        return None

    def _run(self) -> None:
        reason = "The engine closed the connection"
        try:
            self._socket = self._connect()
            if self._socket is None:
                return
            self._socket.send(json.dumps({"type": "hello", "token": self._token}))
            threading.Thread(target=self._write, name="engine sender", daemon=True).start()
            for message in self._socket:
                if isinstance(message, str):
                    self._on_message(json.loads(message))
        except (OSError, WebSocketException, ValueError) as e:
            reason = str(e) or type(e).__name__
        finally:
            self._outbox.put(None)
            if self._socket:
                self._socket.close()
        if not self._closed.is_set():
            self._on_disconnect(reason)

    def _write(self) -> None:
        # One thread does all the sending, so a message and its binary part are never split up.
        while (item := self._outbox.get()) is not None:
            message, data = item
            try:
                self._socket.send(json.dumps(message))
                if data is not None:
                    self._socket.send(data)
            except (OSError, WebSocketException):
                return  # the reading side reports it
