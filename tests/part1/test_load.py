"""Idempotent load (requirement 5, D-002, D-003) against the real schema in Postgres.

Each test runs inside a transaction that is rolled back (see tests/conftest.py).
Rows come from the real AlaTenn receipt fixture: 8 rows, "Total":8 in the file.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg
import pytest

from criterion_pipeline import load
from criterion_pipeline.adapters.alatenn import SPEC, parse_postings
from tests.part1.helpers import fixture_bytes, normalize_all, request

pytestmark = pytest.mark.db

COUNT = "SELECT count(*) FROM pipeline.flow_raw"


def fixture_rows() -> list[dict[str, Any]]:
    records = parse_postings(fixture_bytes("alatenn/timely_receipt.json"))
    return [dict(row.values) for row in normalize_all(records, SPEC, request())]


def test_first_load_inserts_every_row(db_keyed: psycopg.Connection) -> None:
    counts = load.upsert(db_keyed, fixture_rows())
    assert (counts.inserted, counts.updated, counts.unchanged) == (8, 0, 0)
    assert db_keyed.execute(COUNT).fetchone() == (8,)


def test_loaded_values_match_the_source(db_keyed: psycopg.Connection) -> None:
    load.upsert(db_keyed, fixture_rows())
    # First row of timely_receipt.json: LocId 010137, 65000 / 504 / 64496.
    row = db_keyed.execute(
        "SELECT tsp, tsp_short, tsp_name, cycle_id, cycle_desc, eff_gas_day::text, loc_qti, "
        "operating_capacity, scheduled_quantity, operationally_available, post_time, "
        "nomination_id, flow_uuid IS NOT NULL, load_date IS NOT NULL "
        "FROM pipeline.flow_raw WHERE loc = %s",
        ("010137",),
    ).fetchone()
    assert row == (
        "006900773",
        None,  # tsp_short: Criterion's internal code, never guessed
        "BBT (AlaTenn), LLC",
        1,
        "TIM",
        "2026-12-19",
        "RPQ",
        65000.0,
        504.0,
        64496.0,
        "16:48:16",
        None,  # not published
        True,
        True,
    )


def test_loading_twice_creates_no_duplicates_and_changes_nothing(
    db_keyed: psycopg.Connection,
) -> None:
    load.upsert(db_keyed, fixture_rows())
    before = db_keyed.execute(
        "SELECT flow_uuid, load_date, scrape_date, file_name FROM pipeline.flow_raw ORDER BY loc"
    ).fetchall()

    # A second run: same values, but a later scrape and a different raw file.
    second = fixture_rows()
    for row in second:
        row["scrape_date"] += timedelta(hours=1)
        row["file_name"] = row["file_name"].replace("test-run", "second-run")
    counts = load.upsert(db_keyed, second)

    assert (counts.inserted, counts.updated, counts.unchanged) == (0, 0, 8)
    assert db_keyed.execute(COUNT).fetchone() == (8,)
    after = db_keyed.execute(
        "SELECT flow_uuid, load_date, scrape_date, file_name FROM pipeline.flow_raw ORDER BY loc"
    ).fetchall()
    assert after == before  # untouched rows keep pointing at the file that produced them


def test_revised_posting_updates_in_place_and_keeps_flow_uuid(
    db_keyed: psycopg.Connection,
) -> None:
    load.upsert(db_keyed, fixture_rows())
    uuid_before = db_keyed.execute(
        "SELECT flow_uuid FROM pipeline.flow_raw WHERE loc = %s", ("010137",)
    ).fetchone()

    revised = fixture_rows()
    target = next(row for row in revised if row["loc"] == "010137")
    target.update(scheduled_quantity=600.0, operationally_available=64400.0)
    target["file_name"] = "runs/second-run/raw/alatenn/2026-12-19/1-TIM_receipt.json"
    counts = load.upsert(db_keyed, revised)

    assert (counts.inserted, counts.updated, counts.unchanged) == (0, 1, 7)
    assert db_keyed.execute(COUNT).fetchone() == (8,)
    row = db_keyed.execute(
        "SELECT flow_uuid, scheduled_quantity, operationally_available, file_name "
        "FROM pipeline.flow_raw WHERE loc = %s",
        ("010137",),
    ).fetchone()
    assert row == (
        uuid_before[0],
        600.0,
        64400.0,
        "runs/second-run/raw/alatenn/2026-12-19/1-TIM_receipt.json",
    )


def test_value_changing_to_null_counts_as_a_change(db_keyed: psycopg.Connection) -> None:
    load.upsert(db_keyed, fixture_rows())
    revised = fixture_rows()
    revised[0]["design_capacity"] = None
    counts = load.upsert(db_keyed, revised)
    assert (counts.inserted, counts.updated, counts.unchanged) == (0, 1, 7)


def test_new_cycle_for_the_same_location_is_a_new_row(db_keyed: psycopg.Connection) -> None:
    load.upsert(db_keyed, fixture_rows())
    evening = fixture_rows()
    for row in evening:
        row.update(cycle_id=2, cycle_desc="EVE")
    counts = load.upsert(db_keyed, evening)
    assert (counts.inserted, counts.updated, counts.unchanged) == (8, 0, 0)
    assert db_keyed.execute(COUNT).fetchone() == (16,)


def test_empty_batch_is_a_no_op(db_keyed: psycopg.Connection) -> None:
    counts = load.upsert(db_keyed, [])
    assert (counts.inserted, counts.updated, counts.unchanged) == (0, 0, 0)


def test_constraint_blocks_a_duplicate_from_any_other_writer(
    db_keyed: psycopg.Connection,
) -> None:
    insert = (
        "INSERT INTO pipeline.flow_raw (tsp, loc, loc_qti, eff_gas_day, cycle_id) "
        "VALUES (%s, %s, %s, %s, %s)"
    )
    key = ("006900773", "010137", "RPQ", "2026-12-19", 1)
    db_keyed.execute(insert, key)
    with pytest.raises(psycopg.errors.UniqueViolation), db_keyed.transaction():
        db_keyed.execute(insert, key)
    # NULLS NOT DISTINCT: a NULL in the key does not open a loophole.
    null_key = ("006900773", None, "RPQ", "2026-12-19", 1)
    db_keyed.execute(insert, null_key)
    with pytest.raises(psycopg.errors.UniqueViolation), db_keyed.transaction():
        db_keyed.execute(insert, null_key)


def test_constraint_script_can_run_twice(db_keyed: psycopg.Connection) -> None:
    from tests.sqlutil import KEY_DDL_PATH, load_sql

    db_keyed.execute(load_sql(KEY_DDL_PATH))  # second time: no error, no second constraint
    count = db_keyed.execute(
        "SELECT count(*) FROM pg_constraint WHERE conname = %s", (load.CONSTRAINT,)
    ).fetchone()
    assert count == (1,)


def test_check_ready_passes_with_the_constraint(db_keyed: psycopg.Connection) -> None:
    load.check_ready(db_keyed)


def test_check_ready_asks_for_migrate_without_the_constraint(db: psycopg.Connection) -> None:
    with pytest.raises(load.NotReadyError, match="make migrate"):
        load.check_ready(db)
