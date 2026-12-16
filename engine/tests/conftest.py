import pytest

from skyfall_engine import platforms


@pytest.fixture
def mac(monkeypatch):
    """Run a test as if on a Mac, for the ones that spell out Mac key names such as cmd."""
    monkeypatch.setattr(platforms, "CURRENT", platforms.MACOS)
