"""The sync run (D-020, D-022) against real Postgres and an in-memory Snowflake.

FakeSnowflake only stands in for the account: it stores files, staging rows and the
watermark, and applies a batch all at once. It does not prove the procedure; that is
what `make verify-sync` does. These tests prove what the Python side decides: what is
exported, in which order, and what a crash leaves behind.
"""

from __future__ import annotations

import csv
import gzip
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest

from criterion_pipeline import load
from criterion_pipeline.config import Settings
from criterion_pipeline.sync import source
from criterion_pipeline.sync.columns import EXPORT_COLUMNS
from criterion_pipeline.sync.run import sync
from criterion_pipeline.sync.warehouse import MergeResult, SnowflakeError
from tests.part1.test_load import fixture_rows

pytestmark = pytest.mark.db

LOC = EXPORT_COLUMNS.index("loc")


class Killed(BaseException):
    """Like a killed process: `except Exception` handlers do not get to run."""


class FakeSnowflake:
    def __init__(self) -> None:
        self.saved_watermark: datetime | None = None
        self.staging: list[list[str]] = []
        self.production: dict[str, list[str]] = {}  # loc -> row; one row per loc in the fixture
        self.batches: list[tuple[str, list[str]]] = []  # mode, locs merged
        self.failures: list[dict[str, Any]] = []
        self.removed: list[str] = []
        self.break_at: str | None = None
        self.files: dict[str, bytes] = {}

    def open(self, settings: object, sync_id: str) -> FakeSnowflake:
        return self

    def close(self) -> None:
        pass

    def _maybe_break(self, step: str) -> None:
        if self.break_at == step:
            raise SnowflakeError(f"{step} refused")

    def watermark(self) -> datetime | None:
        return self.saved_watermark

    def put(self, path: Path, sync_id: str) -> str:
        self._maybe_break("put")
        self.files[sync_id] = path.read_bytes()
        return "UPLOADED"

    def copy(self, sync_id: str) -> int:
        self._maybe_break("copy")
        text = gzip.decompress(self.files[sync_id]).decode()
        self.staging += list(csv.reader(text.splitlines()))
        return sum(row[0] == sync_id for row in self.staging)

    def merge(
        self, sync_id: str, expected: datetime | None, new: datetime, rows: int, mode: str
    ) -> MergeResult:
        self._maybe_break("merge")
        assert expected == self.saved_watermark
        batch = {row[LOC]: row[2:] for row in self.staging if row[0] == sync_id}
        assert len(batch) == rows
        inserted = len(batch.keys() - self.production.keys())
        self.production |= batch
        self.saved_watermark = new
        self.staging = []
        self.batches.append((mode, sorted(batch)))
        return MergeResult("merged", rows, 0, inserted, rows - inserted, 0, 0, 0)

    def remove_staged_file(self, sync_id: str) -> None:
        self._maybe_break("clean_up")
        self.removed.append(sync_id)

    def record_failure(self, *args: Any) -> None:
        names = ("sync_id", "mode", "low", "high", "rows_exported", "step", "error")
        self.failures.append(dict(zip(names, args, strict=True)))


@pytest.fixture
def snow() -> FakeSnowflake:
    return FakeSnowflake()


def run(settings: Settings, snow: FakeSnowflake, **options: Any) -> int:
    return sync(settings, None, open_warehouse=snow.open, **options)  # type: ignore[arg-type]


def all_locs() -> list[str]:
    return sorted(row["loc"] for row in fixture_rows())


def test_first_run_sends_everything_and_the_second_nothing(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    load.upsert(pg, fixture_rows())
    assert run(settings, snow) == 0
    first = snow.saved_watermark
    load.upsert(pg, fixture_rows())  # an identical re-scrape
    assert run(settings, snow) == 0
    assert snow.batches == [("incremental", all_locs()), ("incremental", [])]
    assert len(snow.files) == 1  # nothing to send: no PUT, no COPY
    assert snow.saved_watermark > first  # but the watermark moved and the run was recorded


def test_only_the_changed_row_is_sent(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    load.upsert(pg, fixture_rows())
    run(settings, snow)
    revised = fixture_rows()
    next(r for r in revised if r["loc"] == "010137")["scheduled_quantity"] = 600.0
    load.upsert(pg, revised)
    run(settings, snow)
    assert snow.batches[-1] == ("incremental", ["010137"])


@pytest.mark.parametrize("step", ["watermark", "upper_bound", "export", "put", "copy"])
def test_killed_before_the_merge_loses_nothing(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake, step: str
) -> None:
    load.upsert(pg, fixture_rows())

    def kill(finished: str) -> None:
        if finished == step:
            raise Killed

    with pytest.raises(Killed):
        run(settings, snow, after_step=kill)
    assert snow.saved_watermark is None
    assert snow.production == {}

    assert run(settings, snow) == 0
    assert snow.batches == [("incremental", all_locs())]


def test_killed_after_the_merge_sends_nothing_again(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    load.upsert(pg, fixture_rows())

    def kill(finished: str) -> None:
        if finished == "merge":
            raise Killed

    with pytest.raises(Killed):
        run(settings, snow, after_step=kill)
    assert run(settings, snow) == 0
    assert snow.batches == [("incremental", all_locs()), ("incremental", [])]


@pytest.mark.parametrize("step", ["put", "copy", "merge"])
def test_a_failed_step_is_reported_and_the_next_run_recovers(
    settings: Settings,
    pg: psycopg.Connection,
    snow: FakeSnowflake,
    step: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    load.upsert(pg, fixture_rows())
    snow.break_at = step
    with caplog.at_level(logging.INFO):
        assert run(settings, snow) == 1
    (failure,) = snow.failures
    assert (failure["step"], failure["rows_exported"]) == (step, 8)
    assert f"{step} refused" in failure["error"]
    assert f"failed_step={step}" in caplog.text
    assert snow.saved_watermark is None

    snow.break_at = None
    assert run(settings, snow) == 0
    assert sorted(snow.production) == all_locs()


def test_a_leftover_stage_file_does_not_fail_the_run(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    load.upsert(pg, fixture_rows())
    snow.break_at = "clean_up"
    assert run(settings, snow) == 0
    assert snow.failures == []


def test_a_full_run_sends_a_row_edited_after_the_bound(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    load.upsert(pg, fixture_rows())
    run(settings, snow)

    def edit(finished: str) -> None:
        if finished == "upper_bound":
            pg.execute("UPDATE pipeline.flow_raw SET loc_name = 'edited' WHERE loc = '010137'")

    assert run(settings, snow, full=True, after_step=edit) == 0
    assert snow.batches[-1] == ("full", all_locs())  # else it would be marked deleted
    run(settings, snow)
    assert snow.batches[-1] == ("incremental", ["010137"])  # and it is not lost afterwards


def test_a_busy_table_fails_the_run_and_moves_nothing(
    settings: Settings,
    pg: psycopg.Connection,
    snow: FakeSnowflake,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def busy(conn: psycopg.Connection) -> datetime:
        raise source.LockUnavailableError("a writer is holding a long transaction")

    monkeypatch.setattr(source, "upper_bound", busy)
    assert run(settings, snow) == 1
    assert snow.saved_watermark is None
    assert snow.failures[0]["step"] == "upper_bound"


def test_a_watermark_in_the_future_stops_the_run(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    snow.saved_watermark = datetime(2999, 1, 1)
    assert run(settings, snow) == 1
    assert "ClockError" in snow.failures[0]["error"]
    assert snow.batches == []


def test_snowflake_unreachable_is_not_started(settings: Settings, pg: psycopg.Connection) -> None:
    def refuse(settings: object, sync_id: str) -> None:
        raise SnowflakeError("cannot log in")

    assert sync(settings, None, open_warehouse=refuse) == 2  # type: ignore[arg-type]


def test_the_final_line_has_the_window_and_the_counts(
    settings: Settings, pg: psycopg.Connection, snow: FakeSnowflake
) -> None:
    load.upsert(pg, fixture_rows())
    run(settings, snow)
    (log_file,) = settings.data_dir.glob("sync/*/sync.log")
    last = log_file.read_text(encoding="utf-8").splitlines()[-1]
    for part in (
        "status=succeeded",
        'window_low=""',
        "window_high=",
        "exported=8",
        "staged=8",
        "inserted=8",
        "updated=0",
    ):
        assert part in last
