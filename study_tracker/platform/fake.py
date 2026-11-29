"""Fake platform monitor and lock for deterministic pytest testing without waiting in real time."""

from __future__ import annotations

from collections.abc import Callable

from study_tracker.clock import FakeClock
from study_tracker.platform.base import PlatformMonitor, SingleInstanceLock


class FakeSingleInstanceLock(SingleInstanceLock):
    """In-memory single-instance lock for unit tests."""

    def __init__(self, shared_held: dict[str, bool] | None = None, name: str = "default") -> None:
        self._registry = shared_held if shared_held is not None else {}
        self._name = name
        self._owned = False

    def acquire(self) -> bool:
        if self._registry.get(self._name, False):
            return False
        self._registry[self._name] = True
        self._owned = True
        return True

    def release(self) -> None:
        if self._owned:
            self._registry[self._name] = False
            self._owned = False


class FakePlatformMonitor(PlatformMonitor):
    """Simulated OS monitor synced with FakeClock for deterministic idle, lock, sleep, and shutdown tests."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self._last_input_mono = clock.monotonic()
        self._on_lock: Callable[[], None] = lambda: None
        self._on_unlock: Callable[[], None] = lambda: None
        self._on_sleep: Callable[[], None] = lambda: None
        self._on_resume: Callable[[], None] = lambda: None
        self._on_shutdown: Callable[[], None] = lambda: None
        self.started = False

    def get_idle_seconds(self) -> float:
        return max(0.0, self._clock.monotonic() - self._last_input_mono)

    def simulate_input(self) -> None:
        """Reset last input timestamp to current FakeClock monotonic time."""
        self._last_input_mono = self._clock.monotonic()

    def start(
        self,
        *,
        on_lock: Callable[[], None],
        on_unlock: Callable[[], None],
        on_sleep: Callable[[], None],
        on_resume: Callable[[], None],
        on_shutdown: Callable[[], None],
    ) -> None:
        self._on_lock = on_lock
        self._on_unlock = on_unlock
        self._on_sleep = on_sleep
        self._on_resume = on_resume
        self._on_shutdown = on_shutdown
        self.started = True

    def stop(self) -> None:
        self.started = False

    def trigger_lock(self) -> None:
        self._on_lock()

    def trigger_unlock(self) -> None:
        self._on_unlock()

    def trigger_sleep(self) -> None:
        self._on_sleep()

    def trigger_resume(self) -> None:
        self._on_resume()

    def trigger_shutdown(self) -> None:
        self._on_shutdown()
