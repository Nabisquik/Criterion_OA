"""Integration: the real Blue Lake sample through 01, 02 and 03.

The sample (sql/part2/00_sample_flow_records.sql) is loaded inside the test's
rolled-back transaction in criterion_test, so criterion_sample is untouched.

Expected values below were derived by hand from the INSERT rows in
00_sample_flow_records.sql and the rules in CLAUDE.md, not from query output,
and were confirmed by the user before this test was written.
"""

import uuid
from datetime import date

import psycopg
import pytest

from tests.part2.helpers import findings, fired, latest_values, of_check, run_sql_file
from tests.sqlutil import PART2_DIR, load_sql

pytestmark = pytest.mark.db

D27, D28 = date(2022, 12, 27), date(2022, 12, 28)
BLUE_LAKE = "tsp=830186383|loc=542526"


@pytest.fixture
def sample(db: psycopg.Connection) -> psycopg.Connection:
    db.execute(load_sql(PART2_DIR / "00_sample_flow_records.sql"))
    return db


def test_sample_loads_15_rows(sample: psycopg.Connection) -> None:
    assert sample.execute("SELECT count(*) FROM pipeline.flow_raw").fetchone() == (15,)


def test_profile_runs(sample: psycopg.Connection) -> None:
    run_sql_file(sample, "01_profile.sql")


def test_latest_value_on_sample(sample: psycopg.Connection) -> None:
    # (direction, gas day) -> (cycle_id, source row, scheduled, available)
    expected = {
        ("RPQ", D27): (5, "bdb79b0a-f6ba-46af-b024-68a271e01930", 0.0, 1_000_000.0),
        ("DPQ", D27): (5, "5b10a533-9f41-4d14-b38b-9713d1211458", 520_417.0, 479_583.0),
        ("RPQ", D28): (3, "6d3ebd92-956d-4a1b-b6ac-d70513217848", 0.0, 1_000_000.0),
        ("DPQ", D28): (3, "d6bfa7cc-eebc-49d6-84c6-90178c3fbab5", 312_328.0, 687_672.0),
    }

    picks = latest_values(sample)

    assert {
        (p["direction"], p["eff_gas_day"]): (
            p["cycle_id"],
            p["source_flow_uuid"],
            p["scheduled_quantity"],
            p["operationally_available"],
        )
        for p in picks
    } == {k: (c, uuid.UUID(u), s, a) for k, (c, u, s, a) in expected.items()}
    assert len(picks) == 4
    assert not any(p["used_estimate"] for p in picks)


def test_quality_checks_on_sample(sample: psycopg.Connection) -> None:
    found = findings(sample)

    assert fired(found) == {
        "R5 missing_cycle",
        "C3 untrimmed_text",
        "P3 shared_scrape_timestamp",
    }

    assert {f[1] for f in of_check(found, "R5 missing_cycle")} == {
        f"{BLUE_LAKE}|dir=RPQ|day=2022-12-27|cycle=1",
        f"{BLUE_LAKE}|dir=DPQ|day=2022-12-27|cycle=1",
        f"{BLUE_LAKE}|dir=DPQ|day=2022-12-27|cycle=2",
        f"{BLUE_LAKE}|dir=RPQ|day=2022-12-28|cycle=4",
        f"{BLUE_LAKE}|dir=RPQ|day=2022-12-28|cycle=5",
        f"{BLUE_LAKE}|dir=DPQ|day=2022-12-28|cycle=4",
        f"{BLUE_LAKE}|dir=DPQ|day=2022-12-28|cycle=5",
    }

    c3 = of_check(found, "C3 untrimmed_text")
    assert len(c3) == 15
    assert {f[2] for f in c3} == {"loc_zone='FS ' has leading or trailing whitespace"}

    p3 = of_check(found, "P3 shared_scrape_timestamp")
    assert {f[1] for f in p3} == {
        f"{BLUE_LAKE}|dir=RPQ|day=2022-12-27",
        f"{BLUE_LAKE}|dir=DPQ|day=2022-12-27",
    }
    assert all(f[2].startswith("cycles 4,5 share scrape_date 2022-12-27 21:42:54") for f in p3)
