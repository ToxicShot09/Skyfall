"""Skyfall for Windows and Linux. Run with `python -m skyfall_desktop`, or with --check to see what works."""

from __future__ import annotations

import argparse
import getpass
import os
import signal
import sys


def _show_running_copy(name: str) -> bool:
    """If Skyfall is already open, bring its window to the front."""
    from PySide6.QtNetwork import QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return True


def main() -> int:
    ap = argparse.ArgumentParser(prog="skyfall_desktop", description="Skyfall for Windows and Linux")
    ap.add_argument("--check", action="store_true", help="say what works on this computer and what is missing, then stop")
    args = ap.parse_args()

    from skyfall_desktop.engine_process import log_dir
    from skyfall_desktop.hud import prepare_environment
    from skyfall_desktop.platform import current, linux_common  # noqa: F401  (keeps a copy of the environment as it is now)

    if sys.stdout is None:  # started without a console, as from the Start menu
        log_dir().mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(log_dir() / "app.log", "w", encoding="utf-8", buffering=1)

    prepare_environment(os.environ)
    if args.check:
        from skyfall_desktop.check import run

        return run()

    from PySide6.QtCore import QTimer
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication

    from skyfall_desktop.app import SkyfallApp
    from skyfall_desktop.icon import app_icon

    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("Skyfall")
    qt.setDesktopFileName("dev.skyfall.app")
    qt.setWindowIcon(app_icon())
    qt.setStyle("Fusion")  # the same look everywhere
    qt.setQuitOnLastWindowClosed(False)

    name = f"skyfall-{getpass.getuser()}"
    if _show_running_copy(name):
        return 0
    QLocalServer.removeServer(name)  # left behind by a crash
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    server.listen(name)

    skyfall = SkyfallApp(current())
    server.newConnection.connect(lambda: (server.nextPendingConnection().deleteLater(), skyfall.show()))

    # Let Ctrl+C in a terminal work: Python only looks at signals when it gets to run.
    for which in (signal.SIGINT, signal.SIGTERM):
        signal.signal(which, lambda *_: qt.quit())
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start(300)

    skyfall.start()
    code = qt.exec()
    server.close()
    skyfall.close()
    sys.stdout.flush()
    # A thread may still be waiting for a system dialog or a slow app. Python would wait for it.
    os._exit(code)


if __name__ == "__main__":
    sys.exit(main())
