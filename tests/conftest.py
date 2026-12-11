import pytest


class Clock:
    """A fixed 'now' for the services, so date-dependent results do not drift with the wall clock."""

    def __init__(self, monkeypatch):
        self.now = "2026-12-11T09:00:00Z"
        for module in ("backend.services.review", "backend.services.explorer"):
            monkeypatch.setattr(f"{module}.now_iso", lambda: self.now)

    def set(self, iso: str) -> None:
        self.now = iso


@pytest.fixture()
def clock(monkeypatch):
    return Clock(monkeypatch)
