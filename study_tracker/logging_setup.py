"""Safe rotating file logging that never records passwords or study notes."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from study_tracker.config import get_default_log_path

_SENSITIVE_PATTERN = re.compile(
    r"(password|passwd|pwd|secret|recovery_key|notes)\s*[:=]\s*(['\"]?)(.+?)\2(?=\s|$|,|;|\))",
    re.IGNORECASE,
)


class SensitiveDataFilter(logging.Filter):
    """Scrubs accidental password or study-notes key-value leaks from log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: (
                        "[REDACTED]"
                        if str(k).lower() in {"password", "passwd", "notes", "secret", "recovery_key"}
                        else v
                    )
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                sanitized = []
                for arg in record.args:
                    if isinstance(arg, str):
                        sanitized.append(_SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", arg))
                    else:
                        sanitized.append(arg)
                record.args = tuple(sanitized)
        return True


def configure_logging(log_path: Path | None = None, level: int = logging.INFO) -> logging.Logger:
    """Configure application logging with a rotating file handler."""
    target = log_path or get_default_log_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("study_tracker")
    logger.setLevel(level)
    logger.propagate = False

    # Avoid adding duplicate handlers if called multiple times.
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    handler = RotatingFileHandler(
        target,
        maxBytes=2 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    handler.setFormatter(formatter)
    handler.addFilter(SensitiveDataFilter())
    logger.addHandler(handler)
    return logger
