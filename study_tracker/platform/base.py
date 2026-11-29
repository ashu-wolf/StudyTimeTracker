"""Abstract OS platform monitoring and single-instance lock interfaces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable


class SingleInstanceLock(ABC):
    """Prevents multiple copies of the application from running simultaneously."""

    @abstractmethod
    def acquire(self) -> bool:
        """Attempt to acquire the application-wide lock. Returns False if another instance holds it."""

    @abstractmethod
    def release(self) -> None:
        """Release the lock on clean shutdown."""


class PlatformMonitor(ABC):
    """OS-independent interface for idle detection and power/session event notifications."""

    @abstractmethod
    def get_idle_seconds(self) -> float:
        """Return seconds elapsed since the last keyboard or mouse input."""

    @abstractmethod
    def start(
        self,
        *,
        on_lock: Callable[[], None],
        on_unlock: Callable[[], None],
        on_sleep: Callable[[], None],
        on_resume: Callable[[], None],
        on_shutdown: Callable[[], None],
    ) -> None:
        """Start listening for OS lock, sleep/hibernate, and sign-out/shutdown notifications."""

    @abstractmethod
    def stop(self) -> None:
        """Stop listening for OS notifications and free native resources."""
