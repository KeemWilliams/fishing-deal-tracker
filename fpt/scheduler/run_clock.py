"""The one scheduling clock a tick uses for queue due times and rate limiting."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable


class RunClock:
    """`base` is the real clock in production, so a task queued by a fetch made
    during this run is already due when the queue is drained.

    A sleep also moves the clock forward by the full delay. With a real sleep
    the base has already moved that far; with a fake or no-op sleep (tests,
    offline fixture runs) this stands in for it. The delay itself is always
    passed to `sleep_fn` unchanged.
    """

    def __init__(self, base: Callable[[], datetime]):
        self._base = base
        self._floor: datetime | None = None

    def now(self) -> datetime:
        current = self._base()
        return current if self._floor is None else max(current, self._floor)

    def sleep(self, seconds: float, sleep_fn: Callable[[float], None]) -> None:
        wake_at = self.now() + timedelta(seconds=seconds)
        sleep_fn(seconds)
        self._floor = wake_at
