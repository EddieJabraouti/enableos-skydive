import pytest

from enableos import watch


@pytest.fixture(autouse=True)
def no_live_desktop_events(monkeypatch):
    monkeypatch.setattr(watch, "start", lambda: None)
