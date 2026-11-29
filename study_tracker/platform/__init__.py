"""OS-specific monitoring and single-instance lock abstractions."""

from study_tracker.platform.base import PlatformMonitor, SingleInstanceLock

__all__ = ["PlatformMonitor", "SingleInstanceLock"]
