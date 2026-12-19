"""Synthetic flow_raw rows and runners for the Part 2 SQL files.

``row()`` builds a valid, fully consistent row: every quality check passes on
it. Tests then break exactly one thing, so each assertion isolates one rule.
Expected values in the tests are derived from the rules in CLAUDE.md and
docs/ASSIGNMENT.md, never from the SQL's own output.
"""

import itertools
import uuid
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from tests.sqlutil import PART2_DIR, load_sql

# Every column of pipeline.flow_raw (Reference schema, db/init/01_flow_raw.sql).
FLOW_RAW_COLUMNS = frozenset(
    """
    flow_uuid date_cycle_id nomination_id metadata_id tsp tsp_short tsp_name cycle_id
    hourly_cycle_id cycle_num cycle_desc eff_gas_day eff_gas_day_time end_eff_gas_day
    end_eff_gas_day_time post_date post_time cap_type_desc loc loc_prop loc_name
    loc_segment loc_zone flow_id flow_short loc_purp_desc loc_qti_id loc_qti_short loc_qti
    loc_qti_desc meas_basis_desc it_id it_num it_desc design_capacity operating_capacity
    scheduled_quantity operationally_available unsubscribed_capacity no_notice_quantity
    storage_capacity storage_quantity storage_pct_full design_description bidirectional
    source_type_id scrape_date loc_key file_name tsq_sign load_date
    """.split()
)

# Cycle codes as published in the sample (cycle_id -> cycle_desc).
CYCLE_DESC = {0: "Criterion Estimate", 1: "TIM", 2: "EVE", 3: "ID1", 4: "ID2", 5: "ID3"}
PIPELINE_CYCLES = (1, 2, 3, 4, 5)

# Direction columns that agree with loc_qti (values as published in the sample).
DIRECTION = {
    "RPQ": {"loc_qti_id": 1, "loc_qti_short": "RPQ", "loc_purp_desc": "Receipt Location"},
    "DPQ": {"loc_qti_id": 2, "loc_qti_short": "DPQ", "loc_purp_desc": "Delivery Location"},
}

DAY1 = date(2022, 12, 27)
DAY2 = date(2022, 12, 28)
DAY3 = date(2022, 12, 29)

_seq = itertools.count(1)


def default_scrape(day: date | None, cycle_id: int | None) -> datetime:
    """A scrape time that increases with posting order: day-1 08:00 + cycle hours."""
    base_day = (day or DAY1) - timedelta(days=1)
    hours = cycle_id if isinstance(cycle_id, int) and 0 <= cycle_id <= 23 else 0
    return datetime.combine(base_day, time(8)) + timedelta(hours=hours)


def row(**overrides: Any) -> dict[str, Any]:
    """Return a valid flow_raw row; keyword arguments override any column."""
    unknown = set(overrides) - FLOW_RAW_COLUMNS
    if unknown:
        raise ValueError(f"not flow_raw columns: {sorted(unknown)}")
    n = next(_seq)
    cycle_id = overrides.get("cycle_id", 1)
    loc_qti = overrides.get("loc_qti", "RPQ")
    day = overrides.get("eff_gas_day", DAY1)
    scraped = default_scrape(day, cycle_id)
    values: dict[str, Any] = {
        "flow_uuid": uuid.uuid4(),
        "tsp": "TSP1",
        "tsp_short": "T01",
        "tsp_name": "Test Pipeline",
        "loc": "L1",
        "loc_name": "Location 1",
        "loc_zone": "Z1",
        "flow_short": "BD",
        "loc_qti": loc_qti,
        **DIRECTION.get(loc_qti, DIRECTION["RPQ"]),
        "eff_gas_day": day,
        "cycle_id": cycle_id,
        "cycle_desc": CYCLE_DESC.get(cycle_id),
        "nomination_id": f"NOM-{n:06d}",
        "operating_capacity": 1000.0,
        "scheduled_quantity": 400.0,
        "operationally_available": 600.0,
        "scrape_date": scraped,
        "load_date": scraped,
    }
    values.update(overrides)
    return values


def complete_day(
    day: date = DAY1, *, tsp: str = "TSP1", loc: str = "L1", **overrides: Any
) -> list[dict[str, Any]]:
    """All 10 clean rows for one location and gas day: cycles 1-5 x RPQ/DPQ."""
    return [
        row(tsp=tsp, loc=loc, eff_gas_day=day, loc_qti=direction, cycle_id=cycle, **overrides)
        for cycle in PIPELINE_CYCLES
        for direction in ("RPQ", "DPQ")
    ]


def find(
    rows: Iterable[dict[str, Any]], loc_qti: str, cycle_id: int, day: date | None = None
) -> dict[str, Any]:
    """The single row with this direction and cycle (and day, if given)."""
    matches = [
        r
        for r in rows
        if r["loc_qti"] == loc_qti
        and r["cycle_id"] == cycle_id
        and (day is None or r["eff_gas_day"] == day)
    ]
    if len(matches) != 1:
        raise LookupError(f"expected 1 row for {loc_qti}/{cycle_id}/{day}, found {len(matches)}")
    return matches[0]


def insert_rows(conn: psycopg.Connection, rows: Iterable[dict[str, Any]]) -> None:
    """Insert rows with parameterized SQL; column names come from the allow-list."""
    with conn.cursor() as cur:
        for r in rows:
            columns = list(r)
            unknown = set(columns) - FLOW_RAW_COLUMNS
            if unknown:
                raise ValueError(f"not flow_raw columns: {sorted(unknown)}")
            query = sql.SQL("INSERT INTO pipeline.flow_raw ({}) VALUES ({})").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() * len(columns)),
            )
            cur.execute(query, [r[c] for c in columns])


def run_sql_file(conn: psycopg.Connection, filename: str) -> list[dict[str, Any]]:
    """Execute a sql/part2 file; return the rows of its result, if it has one."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(load_sql(PART2_DIR / filename))
        return cur.fetchall() if cur.description else []


def latest_values(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Run 02_latest_value.sql and return its rows."""
    return run_sql_file(conn, "02_latest_value.sql")


Finding = tuple[str, str, str]


def findings(conn: psycopg.Connection) -> list[Finding]:
    """Run 03_quality_checks.sql and return every finding (check, key, detail)."""
    run_sql_file(conn, "03_quality_checks.sql")
    return conn.execute(
        "SELECT check_name, record_key, detail FROM qc_findings ORDER BY 1, 2, 3"
    ).fetchall()


def catalog(conn: psycopg.Connection) -> list[str]:
    """Check names in qc_catalog (03 must have been run on this connection)."""
    return [r[0] for r in conn.execute("SELECT check_name FROM qc_catalog ORDER BY ord")]


def fired(found: Iterable[Finding]) -> set[str]:
    """The set of check names that produced at least one finding."""
    return {f[0] for f in found}


def of_check(found: Iterable[Finding], check_name: str) -> list[Finding]:
    """Findings of one check."""
    return [f for f in found if f[0] == check_name]
