"""OS platform factory and cross-platform file-lock fallback."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from study_tracker.config import get_app_data_dir
from study_tracker.platform.base import PlatformMonitor, SingleInstanceLock


class FallbackSingleInstanceLock(SingleInstanceLock):
    """File-based fallback lock for non-Windows OSes until native monitors are added."""

    def __init__(self, lock_path: Path | None = None) -> None:
        self._lock_path = lock_path or (get_app_data_dir() / "app.lock")
        self._acquired = False

    def acquire(self) -> bool:
        if self._lock_path.exists():
            return False
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path.write_text("locked", encoding="utf-8")
        self._acquired = True
        return True

    def release(self) -> None:
        if self._acquired and self._lock_path.exists():
            self._lock_path.unlink(missing_ok=True)
            self._acquired = False


class NoopPlatformMonitor(PlatformMonitor):
    """Fallback monitor when running on unsupported platforms."""

    def get_idle_seconds(self) -> float:
        return 0.0

    def start(
        self,
        *,
        on_lock: Callable[[], None],
        on_unlock: Callable[[], None],
        on_sleep: Callable[[], None],
        on_resume: Callable[[], None],
        on_shutdown: Callable[[], None],
    ) -> None:
        return None

    def stop(self) -> None:
        return None


def create_platform_monitor() -> PlatformMonitor:
    if sys.platform == "win32":
        from study_tracker.platform.windows import WindowsPlatformMonitor

        return WindowsPlatformMonitor()
    return NoopPlatformMonitor()


def create_single_instance_lock() -> SingleInstanceLock:
    if sys.platform == "win32":
        from study_tracker.platform.windows import WindowsSingleInstanceLock

        return WindowsSingleInstanceLock()
    return FallbackSingleInstanceLock()
