"""Logging setup: stdlib logging, key=value messages, run_id on every line."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

LOGGER_NAME = "criterion_pipeline"
_FORMAT = "%(asctime)s %(levelname)s run_id=%(run_id)s %(message)s"


def kv(**fields: Any) -> str:  # noqa: ANN401 - any value is printed with str()
    """Format fields as `key=value` pairs; values with spaces are quoted."""
    parts = []
    for key, value in fields.items():
        text = "" if value is None else str(value)
        if not text or any(ch.isspace() for ch in text):
            text = '"' + text.replace('"', "'") + '"'
        parts.append(f"{key}={text}")
    return " ".join(parts)


def setup_logging(run_id: str, level: str, log_file: Path | None) -> Callable[[], None]:
    """Attach stderr (and file) handlers for one run. Returns a function that removes them."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = True  # lets pytest's caplog see records

    def add_run_id(record: logging.LogRecord) -> bool:
        record.run_id = run_id
        return True

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file is not None:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    for handler in handlers:
        handler.setFormatter(logging.Formatter(_FORMAT))
        handler.addFilter(add_run_id)
        logger.addHandler(handler)

    def teardown() -> None:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()

    return teardown
