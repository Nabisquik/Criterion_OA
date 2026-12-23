"""The Postgres side of the sync: readiness, the window's upper bound, and the rows.

Every timestamp that leaves this module is naive UTC. The conversion is written in
the SQL (AT TIME ZONE 'UTC'), so the session's time zone cannot shift it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import psycopg
from psycopg import sql

from criterion_pipeline import load
from criterion_pipeline.log import LOGGER_NAME, kv
from criterion_pipeline.sync.columns import TABLE_COLUMNS

log = logging.getLogger(LOGGER_NAME)

LOCK_TIMEOUT = "2s"
LOCK_ATTEMPTS = 5

_COLUMNS = sql.SQL(", ").join(map(sql.Identifier, TABLE_COLUMNS))
_ROWS = sql.SQL("SELECT {columns}, updated_at AT TIME ZONE 'UTC' FROM pipeline.flow_raw").format(
    columns=_COLUMNS
)


class LockUnavailableError(Exception):
    """A writer kept its transaction open through every attempt."""


def check_ready(conn: psycopg.Connection) -> None:
    """Fail early if the key or the change tracking is missing or switched off."""
    load.check_ready(conn)
    enabled = conn.execute(
        "SELECT 1 FROM pg_trigger WHERE tgname = 'flow_raw_set_updated_at' "
        "AND tgrelid = to_regclass('pipeline.flow_raw') AND tgenabled IN ('O', 'A')"
    ).fetchone()
    if enabled is None:
        raise load.NotReadyError(
            "Trigger flow_raw_set_updated_at is missing or disabled on pipeline.flow_raw. "
            "Run `make migrate`; if it was disabled, enable it and run a full sync."
        )


def upper_bound(
    conn: psycopg.Connection,
    *,
    attempts: int = LOCK_ATTEMPTS,
    lock_timeout: str = LOCK_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
) -> datetime:
    """Return a time (UTC) up to which every change to flow_raw is committed (D-004).

    The SHARE lock conflicts with every writer. Once it is granted, no writer is
    open, so everything stamped before now is committed. Writers that start later
    are stamped later, because the trigger reads the clock while holding its own
    lock. The lock lasts for one SELECT.

    New writers queue behind a waiting lock request, so the wait is short and the
    pause between attempts lets that queue drain.
    """
    for attempt in range(1, attempts + 1):
        try:
            with conn.transaction():
                conn.execute("SELECT set_config('lock_timeout', %s, true)", (lock_timeout,))
                conn.execute("LOCK TABLE pipeline.flow_raw IN SHARE MODE")
                row = conn.execute("SELECT clock_timestamp() AT TIME ZONE 'UTC'").fetchone()
                assert row is not None
                return row[0]
        except psycopg.errors.LockNotAvailable:
            log.warning(
                "flow_raw is being written, lock not granted %s",
                kv(attempt=attempt, attempts=attempts, lock_timeout=lock_timeout),
            )
            if attempt < attempts:
                sleep(float(attempt))
    raise LockUnavailableError(
        f"no SHARE lock on pipeline.flow_raw after {attempts} attempts of {lock_timeout}: "
        "a writer is holding a long transaction"
    )


def read_window(
    conn: psycopg.Connection, low: datetime | None, high: datetime
) -> Iterator[tuple[Any, ...]]:
    """Rows changed after `low` (None = from the beginning) up to and including `high`."""
    query = _ROWS + sql.SQL(
        " WHERE (%(low)s::timestamp IS NULL OR updated_at > %(low)s::timestamp AT TIME ZONE 'UTC')"
        " AND updated_at <= %(high)s::timestamp AT TIME ZONE 'UTC'"
        " ORDER BY updated_at, flow_uuid"
    )
    return _stream(conn, query, {"low": low, "high": high})


def read_all(conn: psycopg.Connection) -> Iterator[tuple[Any, ...]]:
    """Every row, in one snapshot and with no upper bound (D-005).

    A full sync marks production rows that are absent from the export as deleted, so
    a row edited after the upper bound was taken must still be in it.
    """
    return _stream(conn, _ROWS + sql.SQL(" ORDER BY updated_at, flow_uuid"), {})


def _stream(
    conn: psycopg.Connection, query: sql.Composed, params: dict[str, Any]
) -> Iterator[tuple[Any, ...]]:
    # A server-side cursor: one statement, one snapshot, rows fetched in batches.
    with conn.transaction(), conn.cursor(name="sync_export") as cur:
        cur.execute(query, params)
        yield from cur


def now(conn: psycopg.Connection) -> datetime:
    row = conn.execute("SELECT clock_timestamp() AT TIME ZONE 'UTC'").fetchone()
    assert row is not None
    return row[0]
