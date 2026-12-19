"""02_latest_value.sql against synthetic rows.

Rules under test (CLAUDE.md "Domain rules", docs/ASSIGNMENT.md Part 2 Task 1):
  * latest pipeline cycle per tsp/loc/direction/gas day, posting order
    Timely(1) < Evening(2) < ID1(3) < ID2(4) < ID3(5), by cycle_id only;
  * Criterion Estimate (cycle 0) only when no pipeline cycle exists;
  * tie-break for the same key and cycle: latest scrape_date, then latest
    load_date, then lowest flow_uuid; NULL timestamps lose.
"""

import uuid
from datetime import timedelta

import psycopg
import pytest

from tests.part2.helpers import DAY1, DAY2, insert_rows, latest_values, row

pytestmark = pytest.mark.db

UUID_LOW = uuid.UUID("00000000-0000-0000-0000-000000000001")
UUID_HIGH = uuid.UUID("00000000-0000-0000-0000-000000000002")


def only(rows: list[dict]) -> dict:
    assert len(rows) == 1, rows
    return rows[0]


# --- posting order -----------------------------------------------------------


def test_picks_latest_cycle_regardless_of_insert_order(db: psycopg.Connection) -> None:
    rows = {c: row(cycle_id=c, scheduled_quantity=100.0 * c) for c in (3, 1, 5, 2, 4)}
    insert_rows(db, rows.values())

    pick = only(latest_values(db))

    assert pick["cycle_id"] == 5
    assert pick["source_flow_uuid"] == rows[5]["flow_uuid"]
    assert pick["scheduled_quantity"] == 500.0


def test_orders_by_cycle_id_not_cycle_desc(db: psycopg.Connection) -> None:
    # Labels deliberately contradict the ids: text order would pick cycle 2.
    late = row(cycle_id=5, cycle_desc="TIM")
    early = row(cycle_id=2, cycle_desc="ID3")
    insert_rows(db, [early, late])

    pick = only(latest_values(db))

    assert pick["source_flow_uuid"] == late["flow_uuid"]
    assert pick["cycle_desc"] == "TIM"


# --- estimate fallback -------------------------------------------------------


def test_estimate_ignored_when_any_pipeline_cycle_exists(db: psycopg.Connection) -> None:
    timely = row(cycle_id=1, scheduled_quantity=100.0)
    # Scraped later and with different values: must still lose.
    estimate = row(
        cycle_id=0,
        scheduled_quantity=999.0,
        scrape_date=timely["scrape_date"] + timedelta(days=1),
    )
    insert_rows(db, [estimate, timely])

    pick = only(latest_values(db))

    assert pick["source_flow_uuid"] == timely["flow_uuid"]
    assert pick["used_estimate"] is False


def test_estimate_used_when_no_pipeline_cycle(db: psycopg.Connection) -> None:
    estimate = row(cycle_id=0, scheduled_quantity=123.0, operationally_available=877.0)
    insert_rows(db, [estimate])

    pick = only(latest_values(db))

    assert pick["source_flow_uuid"] == estimate["flow_uuid"]
    assert pick["cycle_id"] == 0
    assert pick["used_estimate"] is True
    assert pick["pipeline_rows"] == 0
    assert pick["candidate_rows"] == 1
    assert pick["scheduled_quantity"] == 123.0


def test_estimate_fallback_is_decided_per_key(db: psycopg.Connection) -> None:
    receipt = row(loc_qti="RPQ", cycle_id=3)
    receipt_estimate = row(loc_qti="RPQ", cycle_id=0)
    delivery_estimate = row(loc_qti="DPQ", cycle_id=0)
    insert_rows(db, [receipt, receipt_estimate, delivery_estimate])

    picks = {p["direction"]: p for p in latest_values(db)}

    assert picks["RPQ"]["source_flow_uuid"] == receipt["flow_uuid"]
    assert picks["DPQ"]["source_flow_uuid"] == delivery_estimate["flow_uuid"]
    assert picks["DPQ"]["used_estimate"] is True


# --- tie-break (same key and cycle) ------------------------------------------


def test_tiebreak_latest_scrape_date_wins(db: psycopg.Connection) -> None:
    older = row(cycle_id=3, scheduled_quantity=100.0)
    newer = row(
        cycle_id=3, scheduled_quantity=200.0, scrape_date=older["scrape_date"] + timedelta(hours=1)
    )
    insert_rows(db, [newer, older])

    pick = only(latest_values(db))

    assert pick["source_flow_uuid"] == newer["flow_uuid"]
    assert pick["scheduled_quantity"] == 200.0


def test_tiebreak_equal_scrape_then_latest_load_date_wins(db: psycopg.Connection) -> None:
    first = row(cycle_id=3)
    second = row(
        cycle_id=3,
        scrape_date=first["scrape_date"],
        load_date=first["load_date"] + timedelta(minutes=5),
    )
    insert_rows(db, [second, first])

    assert only(latest_values(db))["source_flow_uuid"] == second["flow_uuid"]


def test_tiebreak_equal_timestamps_then_lowest_flow_uuid_wins(db: psycopg.Connection) -> None:
    high = row(cycle_id=3, flow_uuid=UUID_HIGH)
    low = row(
        cycle_id=3, flow_uuid=UUID_LOW, scrape_date=high["scrape_date"], load_date=high["load_date"]
    )
    insert_rows(db, [high, low])  # insert order must not matter

    assert only(latest_values(db))["source_flow_uuid"] == UUID_LOW


def test_tiebreak_null_scrape_date_loses(db: psycopg.Connection) -> None:
    known = row(cycle_id=3)
    unknown = row(cycle_id=3, scrape_date=None, load_date=known["load_date"] + timedelta(days=1))
    insert_rows(db, [unknown, known])

    assert only(latest_values(db))["source_flow_uuid"] == known["flow_uuid"]


# --- grain -------------------------------------------------------------------


def test_same_loc_on_two_pipelines_gives_two_rows(db: psycopg.Connection) -> None:
    insert_rows(db, [row(tsp="TSP_A", loc="L1"), row(tsp="TSP_B", loc="L1")])

    assert sorted(p["tsp"] for p in latest_values(db)) == ["TSP_A", "TSP_B"]


def test_one_row_per_direction_and_gas_day(db: psycopg.Connection) -> None:
    insert_rows(
        db,
        [
            row(loc_qti=d, eff_gas_day=day, cycle_id=c)
            for d in ("RPQ", "DPQ")
            for day in (DAY1, DAY2)
            for c in (1, 2)
        ],
    )

    picks = latest_values(db)

    assert sorted((p["direction"], p["eff_gas_day"]) for p in picks) == sorted(
        (d, day) for d in ("RPQ", "DPQ") for day in (DAY1, DAY2)
    )
    assert all(p["cycle_id"] == 2 for p in picks)


# --- exclusions --------------------------------------------------------------


def test_unknown_cycle_id_is_not_ranked(db: psycopg.Connection) -> None:
    timely = row(cycle_id=1)
    insert_rows(db, [timely, row(cycle_id=7)])  # 7 > 5 numerically, but is not a known cycle

    assert only(latest_values(db))["source_flow_uuid"] == timely["flow_uuid"]


def test_key_with_only_unknown_cycles_returns_no_row(db: psycopg.Connection) -> None:
    insert_rows(db, [row(cycle_id=7)])

    assert latest_values(db) == []


@pytest.mark.parametrize("column", ["loc", "loc_qti", "eff_gas_day"])
def test_rows_with_null_key_are_excluded(db: psycopg.Connection, column: str) -> None:
    insert_rows(db, [row(**{column: None})])

    assert latest_values(db) == []


# --- audit columns and stability ---------------------------------------------


def test_audit_counts(db: psycopg.Connection) -> None:
    insert_rows(db, [row(cycle_id=c) for c in (1, 2, 3)] + [row(cycle_id=0)])

    pick = only(latest_values(db))

    assert (pick["candidate_rows"], pick["pipeline_rows"]) == (4, 3)


def test_result_is_deterministic(db: psycopg.Connection) -> None:
    insert_rows(
        db,
        [row(cycle_id=3, flow_uuid=uuid.uuid4()) for _ in range(5)]
        + [row(loc_qti="DPQ", cycle_id=c) for c in (1, 0)],
    )

    assert latest_values(db) == latest_values(db)
