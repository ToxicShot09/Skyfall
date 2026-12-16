"""Starts the engine as a child process, and stops it again.

For development, set SKYFALL_ENGINE_URL and SKYFALL_TOKEN to use an engine that is already running.
"""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import sys
from pathlib import Path

import skyfall_engine

_WINDOWS = sys.platform == "win32"


def log_dir() -> Path:
    if _WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Skyfall" / "Logs"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "skyfall"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class EngineProcess:
    def __init__(self, folder: Path | None = None, options: tuple[str, ...] = ()):
        """`folder` is where the log goes. `options` are added to the engine's command line."""
        self._options = options
        self.log = (folder or log_dir()) / "engine.log"
        self._process: subprocess.Popen | None = None

    def start(self) -> tuple[str, str]:
        """Start the engine and return its address and token."""
        env = os.environ
        if env.get("SKYFALL_ENGINE_URL") and env.get("SKYFALL_TOKEN"):
            return env["SKYFALL_ENGINE_URL"], env["SKYFALL_TOKEN"]
        port, token = _free_port(), secrets.token_hex(24)
        # It stops by itself when its standard input closes, so it never outlives this app, even after a crash.
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":  # opened from the Start menu; that one has no standard input
            python = python.with_name("python.exe")
        args = [str(python), "-m", "skyfall_engine.server", "--port", str(port), "--exit-with-parent", *self._options]
        if env.get("SKYFALL_THINKING") == "1":
            args.append("--thinking")
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if _WINDOWS else {"start_new_session": True}
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "wb") as log:
            self._process = subprocess.Popen(
                args,
                cwd=Path(skyfall_engine.__file__).parents[1],  # engine/, where runs/ is kept
                # The token goes by environment: a command line can be read by every user.
                env={**env, "SKYFALL_TOKEN": token, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"},
                stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, **options,
            )  # fmt: skip
        return f"ws://127.0.0.1:{port}", token

    def is_running(self) -> bool:
        """Also true when the engine was started by someone else, as far as this can tell."""
        return self._process is None or self._process.poll() is None

    def stop(self, wait: float = 8) -> None:
        """Stop the engine and wait for it, so its memory is free afterwards."""
        process, self._process = self._process, None
        if process is None:
            return
        process.stdin.close()
        try:
            process.wait(wait)
        except subprocess.TimeoutExpired:
            # With everything it started: the model runs in a process of its own.
            if _WINDOWS:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(5)
