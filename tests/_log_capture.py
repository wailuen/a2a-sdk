"""C-134: capture every ``agent_sdk`` log record, independent of propagation."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator


@contextmanager
def capture_agent_sdk_logs() -> Iterator[list[logging.LogRecord]]:
    records: list[logging.LogRecord] = []

    class _Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _Collector()
    handler.setLevel(logging.DEBUG)
    target = logging.getLogger("agent_sdk")
    old_level = target.level
    target.setLevel(logging.DEBUG)
    target.addHandler(handler)
    try:
        yield records
    finally:
        target.removeHandler(handler)
        target.setLevel(old_level)


def record_text(record: logging.LogRecord) -> str:
    return " ".join([record.getMessage(), str(record.msg), str(record.args)])
