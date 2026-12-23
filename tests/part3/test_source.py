"""The sync window (D-004): nothing lost, nothing sent twice, whatever writers do."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import psycopg
import pytest

from criterion_pipeline import load
from criterion_pipeline.sync import source
from criterion_pipeline.sync.columns import BOOKKEEPING, SOURCE_COLUMNS, VALUE_COLUMNS

pytestmark = pytest.mark.db

Connect = Callable[[], psycopg.Connection]
INSERT = "INSERT INTO pipeline.flow_raw (loc) VALUES (%s)"
LOC = SOURCE_COLUMNS.index("loc")


def locs(conn: psycopg.Connection, low: datetime | None, high: datetime) -> list[str]:
    return [row[LOC] for row in source.read_window(conn, low, high)]


def test_column_list_matches_the_table(pg: psycopg.Connection) -> None:
    rows = pg.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'pipeline' AND table_name = 'flow_raw' ORDER BY ordinal_position"
    ).fetchall()
    assert tuple(r[0] for r in rows) == SOURCE_COLUMNS
    assert len(VALUE_COLUMNS) == 42


def test_trigger_ignores_exactly_the_bookkeeping_columns(pg: psycopg.Connection) -> None:
    row = pg.execute("SELECT prosrc FROM pg_proc WHERE proname = 'flow_raw_set_updated_at'")
    body = row.fetchone()[0]
    listed = body.split("ARRAY[")[1].split("]")[0]
    assert {name.strip(" '") for name in listed.split(",")} == {*BOOKKEEPING, "updated_at"}


def test_windows_are_adjacent_without_gap_or_overlap(pg: psycopg.Connection) -> None:
    pg.execute(INSERT, ("a",))
    first = source.upper_bound(pg)
    pg.execute(INSERT, ("b",))
    second = source.upper_bound(pg)
    assert locs(pg, None, first) == ["a"]
    assert locs(pg, first, second) == ["b"]
    assert locs(pg, second, source.upper_bound(pg)) == []


def test_rows_sharing_the_boundary_timestamp_are_sent_once(pg: psycopg.Connection) -> None:
    # The trigger never gives out equal stamps on purpose, so set them with it off.
    pg.execute("ALTER TABLE pipeline.flow_raw DISABLE TRIGGER flow_raw_set_updated_at")
    boundary = datetime(2026, 12, 20, 12, 0, 0, 123456)
    insert = (
        "INSERT INTO pipeline.flow_raw (loc, updated_at) "
        "VALUES (%s, %s::timestamp AT TIME ZONE 'UTC')"
    )
    for loc in ("a", "b", "c"):
        pg.execute(insert, (loc, boundary))
    assert sorted(locs(pg, None, boundary)) == ["a", "b", "c"]
    assert locs(pg, boundary, datetime(2026, 12, 21)) == []


def test_a_writer_that_commits_late_is_not_skipped(connect: Connect) -> None:
    writer, reader = connect(), connect()
    writer.execute("BEGIN")
    writer.execute(INSERT, ("late",))  # stamped now, not committed yet

    # The bound cannot be taken while the row is invisible: it would be skipped forever.
    with pytest.raises(source.LockUnavailableError):
        source.upper_bound(reader, attempts=1, lock_timeout="100ms")

    # The writer commits between two attempts; the retry then covers its row.
    high = source.upper_bound(
        reader, attempts=2, lock_timeout="100ms", sleep=lambda _: writer.execute("COMMIT") and None
    )
    assert locs(reader, None, high) == ["late"]


def test_the_lock_is_released_at_once(connect: Connect) -> None:
    reader, writer = connect(), connect()
    source.upper_bound(reader)
    writer.execute("SET lock_timeout = '100ms'")
    writer.execute(INSERT, ("a",))  # would raise if the SHARE lock were still held


def test_a_full_read_includes_rows_changed_after_the_bound(pg: psycopg.Connection) -> None:
    pg.execute(INSERT, ("a",))
    pg.execute(INSERT, ("b",))
    high = source.upper_bound(pg)
    pg.execute("UPDATE pipeline.flow_raw SET loc_name = 'edited' WHERE loc = 'a'")
    assert locs(pg, None, high) == ["b"]  # why a full sync must not use the bound
    assert sorted(row[LOC] for row in source.read_all(pg)) == ["a", "b"]


def test_the_session_time_zone_does_not_shift_timestamps(pg: psycopg.Connection) -> None:
    pg.execute(INSERT, ("a",))
    high = source.upper_bound(pg)
    expected = list(source.read_window(pg, None, high))
    pg.execute("SET TIME ZONE 'America/Chicago'")
    assert list(source.read_window(pg, None, high)) == expected
    assert abs((source.upper_bound(pg) - high).total_seconds()) < 60


def test_not_ready_without_an_enabled_trigger(pg: psycopg.Connection) -> None:
    source.check_ready(pg)
    pg.execute("ALTER TABLE pipeline.flow_raw DISABLE TRIGGER flow_raw_set_updated_at")
    with pytest.raises(load.NotReadyError, match="missing or disabled"):
        source.check_ready(pg)
