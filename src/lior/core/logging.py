"""Structured logging with automatic secret redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"sk-[A-Za-z0-9\-_]{16,}"), "[REDACTED_OPENAI_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\.\-_]+", re.IGNORECASE), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(r"(x-goog-api-key[\"'\s:=]+)[^\s\"',}]+", re.IGNORECASE),
        r"\1[REDACTED_KEY]",
    ),
    (
        re.compile(r"(api[_-]?key[\"'\s:=]+)[^\s\"',}]+", re.IGNORECASE),
        r"\1[REDACTED_KEY]",
    ),
)


def redact_secrets(text: str) -> str:
    """Replace recognized secret tokens and API keys in text before logging or display."""
    masked = text
    for pattern, replacement in SECRET_PATTERNS:
        masked = pattern.sub(replacement, masked)
    return masked


class SecretRedactingFilter(logging.Filter):
    """Logging filter that masks sensitive tokens in log messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(logs_dir: Path, level: int = logging.INFO) -> logging.Logger:
    """Configure LIOR's root application logger with rotating file + console output."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("lior")
    logger.setLevel(level)
    logger.handlers.clear()
    logger.propagate = False

    redactor = SecretRedactingFilter()
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        logs_dir / "lior.log",
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(redactor)
    logger.addHandler(stream_handler)

    return logger


def close_logging() -> None:
    """Flush and close active LIOR logging handlers (releases file locks on Windows)."""
    logger = logging.getLogger("lior")
    for handler in list(logger.handlers):
        try:
            handler.flush()
            handler.close()
        finally:
            logger.removeHandler(handler)
