"""Reconciliation (D-024): finds what totals hide, and raises no false alarms."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from criterion_pipeline import load
from criterion_pipeline.config import Settings
from criterion_pipeline.sync import source
from criterion_pipeline.sync.columns import SOURCE_COLUMNS
from criterion_pipeline.sync.reconcile import compare, reconcile, same
from tests.part1.test_load import fixture_rows

WATERMARK = datetime(2026, 12, 21, 12, 0)


def row(loc: str = "L1", **changes: Any) -> dict[str, Any]:
    base = dict.fromkeys(SOURCE_COLUMNS)
    base.update(
        tsp="T1",
        loc=loc,
        loc_qti="RPQ",
        eff_gas_day=date(2026, 12, 19),
        cycle_id=1,
        operating_capacity=100.0,
        scheduled_quantity=40.0,
        operationally_available=60.0,
        updated_at=WATERMARK - timedelta(hours=1),
    )
    return {**base, **changes}


def problems(postgres: list[dict], snowflake: list[dict]) -> list[str]:
    report = compare(postgres, snowflake, WATERMARK)
    return [line for group in report.groups.values() for line in group.differences]


def test_equal_tables_match() -> None:
    assert problems([row("L1"), row("L2")], [row("L2"), row("L1")]) == []


def test_errors_that_cancel_out_in_the_totals_are_found() -> None:
    postgres = [row("L1", scheduled_quantity=40.0), row("L2", scheduled_quantity=50.0)]
    snowflake = [row("L1", scheduled_quantity=50.0), row("L2", scheduled_quantity=40.0)]
    report = compare(postgres, snowflake, WATERMARK)
    ((group, figures),) = report.groups.items()
    assert group == ("T1", "2026-12-19")
    assert figures.postgres_totals == figures.snowflake_totals  # a totals check would pass
    assert report.differences == 2
    assert "column=scheduled_quantity postgres=40.0 snowflake=50.0" in figures.differences[0]


def test_each_kind_of_difference_is_named() -> None:
    assert "missing_in_snowflake" in problems([row()], [])[0]
    assert "only_in_snowflake" in problems([], [row()])[0]
    assert "duplicate_in_snowflake" in problems([row()], [row(), row()])[0]


@pytest.mark.parametrize(
    ("a", "b", "equal"),
    [
        (None, None, True),
        (None, "", False),
        (None, 0.0, False),
        (0.0, None, False),
        (0.1 + 0.2, 0.3, True),  # rounding noise
        (328000.0, 328000.5, False),
        ("a", "a ", False),
        (datetime(2026, 12, 21, 3), datetime(2026, 12, 21, 9), False),
    ],
)
def test_value_comparison(a: object, b: object, equal: bool) -> None:
    assert same(a, b) is equal


def test_rows_changed_after_the_watermark_are_pending_on_both_sides() -> None:
    later = WATERMARK + timedelta(minutes=5)
    postgres = [
        row("L1"),
        row("L2", scheduled_quantity=99.0, updated_at=later),  # changed, old version there
        row("L3", updated_at=later + timedelta(minutes=1)),  # new, not there yet
    ]
    report = compare(postgres, [row("L1"), row("L2")], WATERMARK)
    assert (report.differences, report.pending, report.oldest_pending) == (0, 2, later)
    (group,) = report.groups.values()
    assert (group.postgres_rows, group.snowflake_rows) == (1, 1)


def test_bookkeeping_differences_are_counted_but_are_not_failures() -> None:
    report = compare([row(file_name="a")], [row(file_name="b")], WATERMARK)
    assert (report.differences, report.bookkeeping_differences) == (0, 1)


class CannedSnowflake:
    def __init__(self, watermark: datetime | None, rows: list[tuple]) -> None:
        self.answer = (watermark, rows)

    def open(self, settings: object, run_id: str) -> CannedSnowflake:
        return self

    def production(self) -> tuple[datetime | None, list[tuple]]:
        return self.answer

    def close(self) -> None:
        pass


def synced_copy(pg: psycopg.Connection) -> CannedSnowflake:
    """Snowflake right after a correct sync: the same rows, with flow_uuid as text."""
    high = source.upper_bound(pg)
    return CannedSnowflake(high, [(str(r[0]), *r[1:]) for r in source.read_all(pg)])


def run(settings: Settings, snow: CannedSnowflake) -> int:
    return reconcile(settings, None, open_warehouse=snow.open)  # type: ignore[arg-type]


@pytest.mark.db
def test_exit_codes(settings: Settings, pg: psycopg.Connection) -> None:
    load.upsert(pg, fixture_rows())
    snow = synced_copy(pg)
    assert run(settings, snow) == 0
    assert run(settings, CannedSnowflake(None, [])) == 2  # never synced
    snow.answer[1].pop()
    assert run(settings, snow) == 1


@pytest.mark.db
def test_a_fresh_change_is_pending_and_an_old_one_is_stale(
    settings: Settings, pg: psycopg.Connection, tmp_path: Path
) -> None:
    from dataclasses import replace

    load.upsert(pg, fixture_rows())
    snow = synced_copy(pg)
    pg.execute("UPDATE pipeline.flow_raw SET scheduled_quantity = 600 WHERE loc = '010137'")
    assert run(settings, snow) == 0
    assert run(replace(settings, sync_max_lag_minutes=0), snow) == 1
