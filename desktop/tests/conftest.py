import os

import pytest

LIVE = os.environ.get("SKYFALL_LIVE_TESTS") == "1"
if not LIVE:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def qt():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["skyfall"])
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture(autouse=True)
def still(monkeypatch):
    """The panel changes at once instead of moving, so a test sees where it ends up."""
    from skyfall_desktop import style

    monkeypatch.setattr(style, "reduce_motion", lambda: True)


@pytest.fixture
def until(qt):
    """Let the window's thread run until something is true."""
    import time

    def wait(condition, seconds=10.0):
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError("it did not happen in time")
            qt.processEvents()
            time.sleep(0.005)
        return condition()

    return wait
