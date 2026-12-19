"""03_quality_checks.sql against controlled edge cases.

Each case starts from one clean gas day (10 rows, cycles 1-5 x RPQ/DPQ, all
checks pass), breaks one thing, and asserts:
  * the exact SET of checks that fire, so a check that over-fires fails too;
  * the expected record_key and a detail substring for the check under test.
Expected outcomes are derived from the rules in the SQL header and CLAUDE.md,
not from running the SQL.
"""

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest
from psycopg import sql

from tests.part2.helpers import (
    DAY1,
    DAY2,
    DAY3,
    catalog,
    complete_day,
    find,
    findings,
    fired,
    insert_rows,
    of_check,
    row,
)

pytestmark = pytest.mark.db

Rows = list[dict[str, Any]]
INF = math.inf


def group_key(
    direction: str,
    day: date = DAY1,
    cycle: int | None = None,
    tsp: str = "TSP1",
    loc: str = "L1",
) -> str:
    """The record_key format of 03's grouped checks (R5, I1, P3)."""
    key = f"tsp={tsp}|loc={loc}|dir={direction}|day={day.isoformat()}"
    return key if cycle is None else f"{key}|cycle={cycle}"


def run_checks(db: psycopg.Connection, rows: Rows) -> list[tuple[str, str, str]]:
    insert_rows(db, rows)
    found = findings(db)
    names = set(catalog(db))
    uncatalogued = fired(found) - names
    assert not uncatalogued, f"check names missing from qc_catalog: {uncatalogued}"
    return found


# --- clean baseline ------------------------------------------------------------


def test_clean_data_has_no_findings(db: psycopg.Connection) -> None:
    assert run_checks(db, complete_day(DAY1) + complete_day(DAY2)) == []


# --- one case per check: break one thing, assert exactly what fires -------------


@dataclass(frozen=True)
class Case:
    check: str
    build: Callable[[], tuple[Rows, str]]  # -> (rows, expected record_key)
    detail: str  # substring expected in the detail of `check`
    fires: frozenset[str]  # exact set of checks expected to fire


def _mutate(changes: dict[str, Any], direction: str = "RPQ", cycle: int = 3) -> tuple[Rows, str]:
    rows = complete_day(DAY1)
    target = find(rows, direction, cycle)
    target.update(changes)
    return rows, str(target["flow_uuid"])


def _r3() -> tuple[Rows, str]:
    rows = complete_day(DAY1)
    shared = find(rows, "DPQ", 3)["nomination_id"]
    find(rows, "RPQ", 3)["nomination_id"] = shared
    return rows, shared


def _without(direction: str, cycle: int | None = None) -> Rows:
    return [
        r
        for r in complete_day(DAY1)
        if not (r["loc_qti"] == direction and (cycle is None or r["cycle_id"] == cycle))
    ]


def _i1() -> tuple[Rows, str]:
    # A second row for the same tsp/loc/direction/day/cycle (own uuid and nomination_id).
    rows = complete_day(DAY1)
    copy = dict(find(rows, "RPQ", 3), flow_uuid=uuid.uuid4(), nomination_id="NOM-DUPLICATE-KEY")
    return rows + [copy], group_key("RPQ", cycle=3)


def _extra(**columns: Any) -> tuple[Rows, str]:
    extra = row(eff_gas_day=DAY1, **columns)
    return complete_day(DAY1) + [extra], str(extra["flow_uuid"])


def _p2() -> tuple[Rows, str]:
    rows = complete_day(DAY1)
    timely = find(rows, "RPQ", 1)
    target = find(rows, "RPQ", 3)
    target["scrape_date"] = timely["scrape_date"] - timedelta(hours=1)  # before cycles 1 and 2
    return rows, str(target["flow_uuid"])


def _p3() -> tuple[Rows, str]:
    rows = complete_day(DAY1)
    find(rows, "RPQ", 3)["scrape_date"] = find(rows, "RPQ", 4)["scrape_date"]
    return rows, group_key("RPQ")


CASES = [
    Case(
        "R1 available_mismatch",
        lambda: _mutate({"operationally_available": 999.0}),
        "operationally_available=999 but operating_capacity - scheduled_quantity=600 (diff 399",
        frozenset({"R1 available_mismatch"}),
    ),
    Case(
        "R1 available_mismatch",
        lambda: _mutate({"operating_capacity": None}),
        "not evaluated: operating_capacity=NULL",
        frozenset(
            {"R1 available_mismatch", "R2 scheduled_exceeds_capacity", "R4 missing_key_value"}
        ),
    ),
    Case(
        "R1 available_mismatch",
        lambda: _mutate({"operationally_available": math.nan}),
        "not evaluated: operationally_available=NaN",
        frozenset({"R1 available_mismatch", "I5 non_finite_quantity"}),
    ),
    Case(
        "R1 available_mismatch",
        # Infinity - Infinity is NaN: must be reported, never compared.
        lambda: _mutate(
            {"operating_capacity": INF, "scheduled_quantity": INF, "operationally_available": 0.0}
        ),
        "not evaluated: operating_capacity=Infinity, scheduled_quantity=Infinity",
        frozenset(
            {"R1 available_mismatch", "R2 scheduled_exceeds_capacity", "I5 non_finite_quantity"}
        ),
    ),
    Case(
        "R2 scheduled_exceeds_capacity",
        lambda: _mutate({"scheduled_quantity": 1200.0, "operationally_available": -200.0}),
        "scheduled_quantity=1200 exceeds operating_capacity=1000 by 200",
        frozenset({"R2 scheduled_exceeds_capacity", "I4 negative_quantity"}),
    ),
    Case(
        "R3 duplicate_nomination_id",
        _r3,
        "2 rows share this nomination_id",
        frozenset({"R3 duplicate_nomination_id"}),
    ),
    Case(
        "R5 direction_expectation_unknown",
        lambda: (complete_day(DAY1, flow_short=None), "tsp=TSP1|loc=L1"),
        "flow_short values {(null)}",
        frozenset({"R5 direction_expectation_unknown"}),
    ),
    Case(
        "R5 missing_direction",
        lambda: (_without("DPQ"), group_key("DPQ")),
        "no pipeline cycle posted for this direction and gas day (no estimate either)",
        frozenset({"R5 missing_direction"}),
    ),
    Case(
        "R5 missing_direction",
        # An estimate never satisfies the expectation of a pipeline cycle.
        lambda: (
            _without("DPQ") + [row(eff_gas_day=DAY1, loc_qti="DPQ", cycle_id=0)],
            group_key("DPQ"),
        ),
        "(a Criterion Estimate row exists)",
        frozenset({"R5 missing_direction"}),
    ),
    Case(
        "R5 missing_cycle",
        lambda: (_without("DPQ", cycle=2), group_key("DPQ", cycle=2)),
        "cycle 2 (Evening) not posted; pipeline cycles present: 1,3,4,5",
        frozenset({"R5 missing_cycle"}),
    ),
    Case(
        "I1 duplicate_natural_key",
        _i1,
        "2 rows for one tsp/loc/direction/gas day/cycle",
        frozenset({"I1 duplicate_natural_key"}),
    ),
    Case(
        "I2 unknown_cycle_id",
        lambda: _extra(cycle_id=7),
        "cycle_id=7",
        frozenset({"I2 unknown_cycle_id"}),
    ),
    Case(
        "I3 unknown_direction",
        lambda: _extra(loc_qti="rpq", cycle_id=3),
        "loc_qti='rpq' is not exactly 'RPQ' or 'DPQ'",
        frozenset({"I3 unknown_direction"}),
    ),
    Case(
        "I4 negative_quantity",
        lambda: _mutate({"design_capacity": -5.0}),
        "design_capacity=-5 is negative",
        frozenset({"I4 negative_quantity"}),
    ),
    Case(
        "I5 non_finite_quantity",
        lambda: _mutate({"storage_quantity": INF}),
        "storage_quantity=Infinity is not a finite number",
        frozenset({"I5 non_finite_quantity"}),
    ),
    Case(
        "C1 cycle_desc_mismatch",
        lambda: _mutate({"cycle_desc": "EVE"}),
        "cycle_id=3 has cycle_desc='EVE', expected 'ID1'",
        frozenset({"C1 cycle_desc_mismatch"}),
    ),
    Case(
        "C2 direction_columns_disagree",
        lambda: _mutate({"loc_qti_id": 2}),
        "loc_qti='RPQ' but loc_qti_id=2 (expected 1)",
        frozenset({"C2 direction_columns_disagree"}),
    ),
    Case(
        "C3 untrimmed_text",
        lambda: _mutate({"loc_name": "Location 1 "}),
        "loc_name='Location 1 ' has leading or trailing whitespace",
        frozenset({"C3 untrimmed_text"}),
    ),
    Case(
        "P1 missing_scrape_date",
        lambda: _mutate({"scrape_date": None}),
        "scrape_date is NULL",
        frozenset({"P1 missing_scrape_date"}),
    ),
    Case(
        "P2 cycle_scraped_out_of_order",
        _p2,
        "cycle 3 scraped",
        frozenset({"P2 cycle_scraped_out_of_order"}),
    ),
    Case(
        "P3 shared_scrape_timestamp",
        _p3,
        "cycles 3,4 share scrape_date",
        frozenset({"P3 shared_scrape_timestamp"}),
    ),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.check}: {c.detail[:40]}")
def test_check_fires_exactly(db: psycopg.Connection, case: Case) -> None:
    rows, expected_key = case.build()

    found = run_checks(db, rows)

    assert fired(found) == case.fires
    hits = [f for f in of_check(found, case.check) if f[1] == expected_key]
    assert hits, f"no {case.check} finding for {expected_key}; got {found}"
    assert any(case.detail in f[2] for f in hits), hits


def test_p2_reports_every_earlier_cycle_scraped_later(db: psycopg.Connection) -> None:
    rows, key = _p2()  # cycle 3 scraped before cycles 1 and 2

    p2 = of_check(run_checks(db, rows), "P2 cycle_scraped_out_of_order")

    assert len(p2) == 2 and {f[1] for f in p2} == {key}


# --- near misses: things that must NOT fire ------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"operationally_available": 600.0005}, id="R1 diff within tolerance"),
        pytest.param(
            # 0.3 - 0.1 = 0.19999999999999998 in binary floating point.
            {"operating_capacity": 0.3, "scheduled_quantity": 0.1, "operationally_available": 0.2},
            id="R1 float rounding is not a mismatch",
        ),
        pytest.param(
            {"scheduled_quantity": 1000.0, "operationally_available": 0.0},
            id="R2 scheduled equal to capacity",
        ),
        pytest.param({"loc_qti_id": None}, id="C2 unpublished column is not a disagreement"),
        pytest.param({"loc_name": "Location  1"}, id="C3 inner whitespace is not untrimmed"),
    ],
)
def test_near_miss_does_not_fire(db: psycopg.Connection, changes: dict[str, Any]) -> None:
    rows, _ = _mutate(changes)

    assert run_checks(db, rows) == []


def test_two_null_nomination_ids_are_not_a_duplicate(db: psycopg.Connection) -> None:
    rows = complete_day(DAY1)
    find(rows, "RPQ", 3)["nomination_id"] = None
    find(rows, "DPQ", 3)["nomination_id"] = None

    found = run_checks(db, rows)

    assert fired(found) == {"R4 missing_key_value"}
    assert len(of_check(found, "R4 missing_key_value")) == 2


def test_whitespace_variant_is_not_an_exact_duplicate(db: psycopg.Connection) -> None:
    rows = complete_day(DAY1)
    find(rows, "RPQ", 3)["nomination_id"] = find(rows, "DPQ", 3)["nomination_id"] + " "

    assert fired(run_checks(db, rows)) == {"C3 untrimmed_text"}


# --- R4: every key column, NULL and blank ---------------------------------------

TEXT_KEYS = ["tsp", "loc", "loc_qti", "nomination_id"]
NON_TEXT_KEYS = [
    "eff_gas_day",
    "cycle_id",
    "operating_capacity",
    "scheduled_quantity",
    "operationally_available",
]
R4_CASES = (
    [pytest.param(c, None, "is NULL", id=f"{c}=NULL") for c in TEXT_KEYS + NON_TEXT_KEYS]
    + [pytest.param(c, "", "is blank", id=f"{c}=''") for c in TEXT_KEYS]
    + [pytest.param(c, "  ", "is blank", id=f"{c}='  '") for c in TEXT_KEYS]
)


@pytest.mark.parametrize(("column", "value", "suffix"), R4_CASES)
def test_r4_missing_key_value(db: psycopg.Connection, column: str, value: Any, suffix: str) -> None:
    rows, key = _mutate({column: value})

    r4 = of_check(run_checks(db, rows), "R4 missing_key_value")

    assert ("R4 missing_key_value", key, f"{column} {suffix}") in r4


# --- R5: expected-set semantics ---------------------------------------------------


def test_r5_missing_middle_gas_day_is_generated_not_read(db: psycopg.Connection) -> None:
    # Day 2 has no rows at all: it can only be found by generating the expected days.
    found = run_checks(db, complete_day(DAY1) + complete_day(DAY3))

    detail = "no pipeline cycle posted for this direction and gas day (no estimate either)"
    assert found == [
        ("R5 missing_direction", group_key("DPQ", DAY2), detail),
        ("R5 missing_direction", group_key("RPQ", DAY2), detail),
    ]


def test_r5_mixed_flow_short_is_not_checked(db: psycopg.Connection) -> None:
    rows = _without("DPQ", cycle=2)  # would be a missing cycle for a 'BD' location
    rows[0]["flow_short"] = None

    found = run_checks(db, rows)

    assert fired(found) == {"R5 direction_expectation_unknown"}
    # Both values are listed; their order follows the database collation, so not asserted.
    listed = found[0][2].split("flow_short values {", 1)[1].split("}", 1)[0]
    assert sorted(listed.split(",")) == ["(null)", "BD"]


def test_r5_range_is_per_pipeline(db: psycopg.Connection) -> None:
    # Regression: pipeline B posts only day 3, so days 1-2 are outside B's range.
    rows = [r for day in (DAY1, DAY2, DAY3) for r in complete_day(day, tsp="TSP_A")]
    rows += complete_day(DAY3, tsp="TSP_B")

    assert run_checks(db, rows) == []


def test_r5_location_gap_inside_its_pipeline_range(db: psycopg.Connection) -> None:
    # L2 belongs to the same pipeline as L1 but stops after day 1.
    rows = [r for day in (DAY1, DAY2, DAY3) for r in complete_day(day, loc="L1")]
    rows += complete_day(DAY1, loc="L2")

    found = run_checks(db, rows)

    assert fired(found) == {"R5 missing_direction"}
    assert {f[1] for f in found} == {
        group_key(d, day, loc="L2") for d in ("RPQ", "DPQ") for day in (DAY2, DAY3)
    }


# --- output contract ---------------------------------------------------------------


def _column_types(db: psycopg.Connection) -> list[tuple[str, str]]:
    return db.execute(
        """
        SELECT attname, format_type(atttypid, atttypmod)
        FROM pg_attribute
        WHERE attrelid = 'pg_temp.qc_findings'::regclass AND attnum > 0 AND NOT attisdropped
        ORDER BY attnum
        """
    ).fetchall()


EXPECTED_COLUMNS = [("check_name", "text"), ("record_key", "text"), ("detail", "text")]


def test_findings_columns_are_text(db: psycopg.Connection) -> None:
    run_checks(db, complete_day(DAY1))

    assert _column_types(db) == EXPECTED_COLUMNS


@pytest.mark.parametrize("new_type", ["uuid", "bigint"])
def test_checks_survive_non_text_nomination_id(db: psycopg.Connection, new_type: str) -> None:
    # Regression: if nomination_id stops being varchar, the UNION ALL must still
    # type-check. The ALTER is rolled back with the test transaction.
    # new_type comes only from the fixed parametrize list above.
    db.execute(
        sql.SQL(
            "ALTER TABLE pipeline.flow_raw ALTER COLUMN nomination_id TYPE {} USING NULL"
        ).format(sql.SQL(new_type))
    )

    found = run_checks(db, [row(eff_gas_day=DAY1, nomination_id=None)])

    assert _column_types(db) == EXPECTED_COLUMNS
    assert "R4 missing_key_value" in fired(found)


def test_catalog_has_18_unique_checks(db: psycopg.Connection) -> None:
    run_checks(db, [])
    names = catalog(db)

    assert len(names) == 18 and len(set(names)) == 18


def test_every_catalogued_check_has_a_positive_test(db: psycopg.Connection) -> None:
    run_checks(db, [])
    covered = {c.check for c in CASES} | {"R4 missing_key_value"}

    assert covered == set(catalog(db))
