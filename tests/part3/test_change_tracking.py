"""The updated_at trigger (D-004): it moves when a business value changes, and only then.

Rows come from the real AlaTenn receipt fixture (8 rows). `updated_at` comes from
clock_timestamp(), which advances inside a transaction, so the rolled-back `db_keyed`
fixture is enough here.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import psycopg
import pytest

from criterion_pipeline import load
from tests.part1.test_load import fixture_rows
from tests.sqlutil import DDL_PATH, TRACKING_DDL_PATH, load_sql

pytestmark = pytest.mark.db

LOC = "010137"


def stamps(conn: psycopg.Connection) -> dict[str, datetime]:
    return dict(conn.execute("SELECT loc, updated_at FROM pipeline.flow_raw").fetchall())


def moved(conn: psycopg.Connection, before: dict[str, datetime]) -> set[str]:
    after = stamps(conn)
    assert all(after[loc] >= before[loc] for loc in before)
    return {loc for loc in after if after[loc] != before.get(loc)}


def test_identical_rescrape_does_not_move_updated_at(db_keyed: psycopg.Connection) -> None:
    load.upsert(db_keyed, fixture_rows())
    before = stamps(db_keyed)
    again = fixture_rows()
    for row in again:
        row["scrape_date"] += timedelta(hours=1)
        row["file_name"] = "runs/second-run/file.json"
    load.upsert(db_keyed, again)
    assert moved(db_keyed, before) == set()


@pytest.mark.parametrize(
    "change",
    [
        {"scheduled_quantity": 600.0},
        {"design_capacity": None},  # to NULL
        {"loc_zone": "Z1"},  # from NULL (not published by AlaTenn)
        {"loc_zone": ""},  # NULL and '' are different values
    ],
)
def test_a_changed_value_moves_only_that_row(
    db_keyed: psycopg.Connection, change: dict[str, Any]
) -> None:
    load.upsert(db_keyed, fixture_rows())
    before = stamps(db_keyed)
    revised = fixture_rows()
    next(row for row in revised if row["loc"] == LOC).update(change)
    counts = load.upsert(db_keyed, revised)
    assert (counts.inserted, counts.updated, counts.unchanged) == (0, 1, 7)
    assert moved(db_keyed, before) == {LOC}


def test_a_manual_update_is_tracked_too(db_keyed: psycopg.Connection) -> None:
    load.upsert(db_keyed, fixture_rows())
    before = stamps(db_keyed)
    db_keyed.execute("UPDATE pipeline.flow_raw SET it_desc = 'x' WHERE loc = %s", (LOC,))
    assert moved(db_keyed, before) == {LOC}


@pytest.mark.parametrize(
    "assignment",
    [
        "load_date = now()",
        "scrape_date = now()",
        "file_name = 'other'",
        "flow_uuid = gen_random_uuid()",
        "updated_at = 'infinity'",  # the trigger owns the column
        "loc = loc",
    ],
)
def test_bookkeeping_updates_are_not_changes(db_keyed: psycopg.Connection, assignment: str) -> None:
    load.upsert(db_keyed, fixture_rows())
    before = stamps(db_keyed)
    db_keyed.execute("UPDATE pipeline.flow_raw SET " + assignment)
    assert moved(db_keyed, before) == set()


def test_migrating_a_table_with_rows_keeps_them_and_can_run_twice(db: psycopg.Connection) -> None:
    db.execute(load_sql(DDL_PATH))
    db.execute("INSERT INTO pipeline.flow_raw (loc) VALUES ('a'), ('b')")
    before = db.execute("SELECT flow_uuid, loc, load_date FROM pipeline.flow_raw").fetchall()
    db.execute(load_sql(TRACKING_DDL_PATH))
    first = stamps(db)
    db.execute(load_sql(TRACKING_DDL_PATH))
    assert db.execute("SELECT flow_uuid, loc, load_date FROM pipeline.flow_raw").fetchall() == (
        before
    )
    assert stamps(db) == first
    assert None not in first.values()
