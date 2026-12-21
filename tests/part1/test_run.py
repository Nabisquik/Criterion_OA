"""Run orchestration (requirements 1, 2, 4, 8; D-018), with fake sites and no database.

A fake adapter stands in for a site, and load.upsert is replaced by a recorder,
so these tests cover what the runner itself decides: which units exist, that raw
is saved first, how failures are contained, the exit code and the log lines.
"""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, ClassVar, Self

import psycopg
import pytest

from criterion_pipeline import load
from criterion_pipeline import run as run_module
from criterion_pipeline.adapters.base import SchemaDriftError, SiteSpec
from criterion_pipeline.config import ConfigError, Settings
from criterion_pipeline.model import (
    Cycle,
    Direction,
    FetchRequest,
    LoadCounts,
    RawResponse,
    SourceRecord,
)

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)  # 21:00 Central on 12/20
DAYS = [date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20)]

Body = Callable[[FetchRequest], bytes]


def rows_for(req: FetchRequest, count: int = 5) -> list[dict[str, Any]]:
    return [
        {
            "tsp": "T1",
            "loc": f"L{i}",
            "day": req.gas_day.isoformat(),
            "cyc": str(req.cycle.value),
            "dir": req.direction.value,
            "cap": 100,
            "sched": 40,
            "avail": 60,
        }
        for i in range(count)
    ]


def good_body(req: FetchRequest) -> bytes:
    return json.dumps(rows_for(req)).encode()


def make_adapter(key: str, body: Body = good_body, open_error: Exception | None = None) -> type:
    """A fake site: `body` decides what each request returns (or raises)."""

    class FakeAdapter:
        spec: ClassVar[SiteSpec] = SiteSpec(
            key=key,
            raw_ext="json",
            cycle_codes={c: str(c.value) for c in Cycle},
            cycle_field="cyc",
            direction_field="dir",
            field_map={
                "tsp": "tsp",
                "loc": "loc",
                "eff_gas_day": "day",
                "operating_capacity": "cap",
                "scheduled_quantity": "sched",
                "operationally_available": "avail",
            },
            converters={"eff_gas_day": date.fromisoformat},
        )
        fetched: ClassVar[list[FetchRequest]] = []

        def __init__(self, settings: Settings) -> None:
            pass

        def __enter__(self) -> Self:
            if open_error:
                raise open_error
            return self

        def __exit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            pass

        def fetch(self, request: FetchRequest) -> RawResponse:
            self.fetched.append(request)
            return RawResponse(request, body(request), "https://fake", 200, NOW)

        def parse(self, body: bytes) -> list[SourceRecord]:
            if body.startswith(b"<"):
                raise SchemaDriftError("not the expected layout")
            return [SourceRecord(row, i) for i, row in enumerate(json.loads(body), start=1)]

    FakeAdapter.fetched = []
    return FakeAdapter


class FakeConnection:
    closed = False

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(pg_user="u", pg_password="secret-pw", pg_db="d", data_dir=tmp_path)


@pytest.fixture
def loaded(monkeypatch: pytest.MonkeyPatch) -> list[list[dict[str, Any]]]:
    """Replace the database: record each upsert call, report every row as inserted."""
    calls: list[list[dict[str, Any]]] = []

    def fake_upsert(conn: object, rows: list[dict[str, Any]]) -> LoadCounts:
        calls.append(rows)
        return LoadCounts(inserted=len(rows))

    monkeypatch.setattr(load, "upsert", fake_upsert)
    monkeypatch.setattr(load, "check_ready", lambda conn: None)
    return calls


def do_run(settings: Settings, registry: dict[str, type]) -> tuple[int, dict[str, Any], Path]:
    code = run_module.run(settings, registry=registry, connect=lambda s: FakeConnection(), now=NOW)  # type: ignore[arg-type]
    (run_dir,) = (settings.data_dir / "runs").iterdir()
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    return code, manifest, run_dir


def units(manifest: dict[str, Any], **where: str) -> list[dict[str, Any]]:
    return [u for u in manifest["units"] if all(u[k] == v for k, v in where.items())]


# --- requirement 1: every cycle, 3 gas days, both directions --------------------------


def test_build_requests_covers_days_cycles_and_directions() -> None:
    requests = run_module.build_requests("site", DAYS)
    assert len(requests) == 3 * 5 * 2
    assert {r.gas_day for r in requests} == set(DAYS)
    assert {r.cycle for r in requests} == {Cycle.TIM, Cycle.EVE, Cycle.ID1, Cycle.ID2, Cycle.ID3}
    assert {r.direction for r in requests} == {Direction.RECEIPT, Direction.DELIVERY}
    assert len(set(requests)) == 30


def test_full_run_loads_every_unit(settings: Settings, loaded: list) -> None:
    adapter = make_adapter("site")
    code, manifest, run_dir = do_run(settings, {"site": adapter})
    assert code == 0
    assert manifest["gas_days"] == ["2026-12-18", "2026-12-19", "2026-12-20"]
    assert manifest["totals"] == {
        "units": 30,
        "loaded": 30,
        "not_available": 0,
        "failed": 0,
        "rows_parsed": 150,
        "inserted": 150,
        "updated": 0,
        "unchanged": 0,
        "rejected": 0,
        "flagged": 0,
    }
    assert len(adapter.fetched) == 30
    assert len(loaded) == 30


# --- requirement 2: raw saved first, one file per unit ---------------------------------


def test_one_raw_file_per_unit_with_the_documented_name(settings: Settings, loaded: list) -> None:
    _, manifest, run_dir = do_run(settings, {"site": make_adapter("site")})
    raw_files = sorted(p.relative_to(run_dir).as_posix() for p in run_dir.rglob("raw/**/*.json"))
    assert len(raw_files) == 30
    assert "raw/site/2026-12-19/5-ID3_delivery.json" in raw_files
    assert "raw/site/2026-12-18/1-TIM_receipt.json" in raw_files
    # flow_raw.file_name is the path relative to the data directory.
    assert (
        loaded[0][0]["file_name"] == f"runs/{run_dir.name}/raw/site/2026-12-18/1-TIM_receipt.json"
    )


def test_raw_file_exists_even_when_parsing_fails(settings: Settings, loaded: list) -> None:
    def body(req: FetchRequest) -> bytes:
        if (req.cycle, req.direction) == (Cycle.EVE, Direction.RECEIPT):
            return b"<html>new layout</html>"
        return good_body(req)

    code, manifest, run_dir = do_run(settings, {"site": make_adapter("site", body)})
    assert code == 1
    failed = units(manifest, status="failed")
    assert len(failed) == 3  # EVE receipt on each of the 3 gas days
    assert failed[0]["error"] == "SchemaDriftError: not the expected layout"
    saved = settings.data_dir / failed[0]["raw_file"]
    assert saved.read_bytes() == b"<html>new layout</html>"
    assert manifest["totals"]["loaded"] == 27  # the other units still loaded


# --- not available vs failed --------------------------------------------------------------


def test_unposted_intraday_cycle_is_not_available_and_not_an_error(
    settings: Settings, loaded: list
) -> None:
    def body(req: FetchRequest) -> bytes:
        if req.gas_day == DAYS[-1] and req.cycle is Cycle.ID3:
            return b"[]"
        return good_body(req)

    code, manifest, _ = do_run(settings, {"site": make_adapter("site", body)})
    assert code == 0
    not_available = units(manifest, status="not_available")
    assert [(u["gas_day"], u["cycle"], u["direction"]) for u in not_available] == [
        ("2026-12-20", "ID3", "receipt"),
        ("2026-12-20", "ID3", "delivery"),
    ]
    assert all(u["raw_file"] for u in not_available)  # the empty response is kept too
    assert manifest["totals"]["failed"] == 0


def test_missing_timely_cycle_is_a_failure(settings: Settings, loaded: list) -> None:
    def body(req: FetchRequest) -> bytes:
        if req.gas_day == DAYS[0] and req.cycle is Cycle.TIM:
            return b"[]"
        return good_body(req)

    code, manifest, _ = do_run(settings, {"site": make_adapter("site", body)})
    assert code == 1
    failed = units(manifest, status="failed")
    assert len(failed) == 2
    assert failed[0]["error"] == "Timely cycle has no rows"


# --- rejects --------------------------------------------------------------------------------


def _with_bad_rows(bad: int, total: int) -> Body:
    def body(req: FetchRequest) -> bytes:
        rows = rows_for(req, total)
        if (req.gas_day, req.cycle, req.direction) == (DAYS[0], Cycle.TIM, Direction.RECEIPT):
            for row in rows[:bad]:
                row["cap"] = -1
        return json.dumps(rows).encode()

    return body


def test_rejects_go_to_the_reject_file_and_the_rest_loads(settings: Settings, loaded: list) -> None:
    code, manifest, run_dir = do_run(settings, {"site": make_adapter("site", _with_bad_rows(1, 5))})
    assert code == 0  # 1 of 5 = 20 %, not over the limit: rejects never stop the run
    unit = units(manifest, gas_day="2026-12-18", cycle="TIM", direction="receipt")[0]
    assert (unit["status"], unit["rejected"], unit["inserted"]) == ("loaded", 1, 4)
    with (run_dir / "rejects.csv").open(newline="", encoding="utf-8") as handle:
        rejects = list(csv.DictReader(handle))
    assert len(rejects) == 1
    assert rejects[0]["pipeline"] == "site"
    assert rejects[0]["gas_day"] == "2026-12-18"
    assert rejects[0]["cycle"] == "TIM"
    assert rejects[0]["direction"] == "receipt"
    assert rejects[0]["source_file"] == unit["raw_file"]
    assert rejects[0]["line_no"] == "1"
    assert rejects[0]["reasons"] == "negative operating_capacity: -1"
    assert json.loads(rejects[0]["row_json"])["loc"] == "L0"  # the row as the site sent it
    assert all(row["operating_capacity"] >= 0 for call in loaded for row in call)


def test_unit_over_the_reject_limit_fails_and_loads_nothing(
    settings: Settings, loaded: list
) -> None:
    code, manifest, _ = do_run(settings, {"site": make_adapter("site", _with_bad_rows(2, 5))})
    assert code == 1
    unit = units(manifest, gas_day="2026-12-18", cycle="TIM", direction="receipt")[0]
    assert unit["status"] == "failed"
    assert unit["error"] == "40% of rows rejected (limit 20%); nothing loaded"
    assert (unit["rejected"], unit["inserted"]) == (2, 0)
    assert len(loaded) == 29


def test_scheduled_above_capacity_is_loaded_and_flagged(settings: Settings, loaded: list) -> None:
    def body(req: FetchRequest) -> bytes:
        rows = rows_for(req, 5)
        if (req.gas_day, req.cycle, req.direction) == (DAYS[0], Cycle.TIM, Direction.RECEIPT):
            for row in rows[:2]:  # 2 of 5 = 40%: over the 20% limit if they were rejects
                row.update(sched=150, avail=0)  # cap 100, available floored at 0 as AlaTenn does
        return json.dumps(rows).encode()

    code, manifest, run_dir = do_run(settings, {"site": make_adapter("site", body)})
    assert code == 0
    unit = units(manifest, gas_day="2026-12-18", cycle="TIM", direction="receipt")[0]
    assert (unit["status"], unit["rejected"], unit["flagged"], unit["inserted"]) == (
        "loaded",
        0,
        2,
        5,
    )
    with (run_dir / "flags.csv").open(newline="", encoding="utf-8") as handle:
        reasons = [row["reasons"] for row in csv.DictReader(handle)]
    expected = (
        "scheduled_quantity 150 exceeds operating_capacity 100; "
        "operationally_available 0 != operating_capacity 100 - scheduled_quantity 150"
    )
    assert reasons == [expected, expected]
    rows = [row for call in loaded for row in call]
    over = [row for row in rows if row["scheduled_quantity"] > row["operating_capacity"]]
    assert [(row["loc"], row["operationally_available"]) for row in over] == [("L0", 0), ("L1", 0)]


def test_reject_file_exists_with_only_a_header_when_nothing_is_rejected(
    settings: Settings, loaded: list
) -> None:
    _, _, run_dir = do_run(settings, {"site": make_adapter("site")})
    lines = (run_dir / "rejects.csv").read_text(encoding="utf-8").splitlines()
    assert lines == ["run_id,pipeline,gas_day,cycle,direction,source_file,line_no,reasons,row_json"]


# --- stale responses (D-019) ------------------------------------------------------------------


def test_response_identical_to_an_earlier_one_is_failed(settings: Settings, loaded: list) -> None:
    def body(req: FetchRequest) -> bytes:
        # The site answers the delivery request with the receipt file it just sent.
        if (req.gas_day, req.cycle) == (DAYS[1], Cycle.ID1):
            return good_body(FetchRequest(req.pipeline, req.gas_day, req.cycle, Direction.RECEIPT))
        return good_body(req)

    code, manifest, _ = do_run(settings, {"site": make_adapter("site", body)})
    assert code == 1
    (failed,) = units(manifest, status="failed")
    assert (failed["cycle"], failed["direction"]) == ("ID1", "delivery")
    assert failed["error"].startswith("response is byte-identical to the one for pipeline=site")
    assert failed["inserted"] == 0


# --- partial failure (D-018) --------------------------------------------------------------------


def test_one_site_down_the_other_still_loads(settings: Settings, loaded: list) -> None:
    registry = {
        "down": make_adapter("down", open_error=ConnectionError("site unreachable")),
        "up": make_adapter("up"),
    }
    code, manifest, _ = do_run(settings, registry)
    assert code == 1
    assert len(units(manifest, pipeline="down", status="failed")) == 30
    assert units(manifest, pipeline="down")[0]["error"] == (
        "pipeline failed: ConnectionError: site unreachable"
    )
    assert len(units(manifest, pipeline="up", status="loaded")) == 30


def test_one_failed_request_does_not_stop_later_units(settings: Settings, loaded: list) -> None:
    def body(req: FetchRequest) -> bytes:
        if (req.gas_day, req.cycle, req.direction) == (DAYS[0], Cycle.TIM, Direction.RECEIPT):
            raise TimeoutError("read timed out")
        return good_body(req)

    code, manifest, _ = do_run(settings, {"site": make_adapter("site", body)})
    assert code == 1
    (failed,) = units(manifest, status="failed")
    assert failed["error"] == "TimeoutError: read timed out"
    assert failed["raw_file"] is None
    assert manifest["totals"]["loaded"] == 29


def test_database_down_stops_before_any_request(settings: Settings, loaded: list) -> None:
    adapter = make_adapter("site")

    def refuse(_: Settings) -> psycopg.Connection:
        raise psycopg.OperationalError("connection refused")

    code = run_module.run(settings, registry={"site": adapter}, connect=refuse, now=NOW)
    assert code == 2
    assert adapter.fetched == []


def test_unknown_pipeline_name_is_a_config_error(settings: Settings, loaded: list) -> None:
    from dataclasses import replace

    with pytest.raises(ConfigError, match="Unknown pipelines"):
        run_module.run(
            replace(settings, pipelines=("nope",)),
            registry={"site": make_adapter("site")},
            connect=lambda s: FakeConnection(),  # type: ignore[arg-type]
            now=NOW,
        )


# --- requirement 8: logging -----------------------------------------------------------------------


def test_log_has_one_line_per_unit_and_a_summary(
    settings: Settings, loaded: list, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="criterion_pipeline")
    _, _, run_dir = do_run(settings, {"site": make_adapter("site", _with_bad_rows(1, 5))})
    messages = [record.getMessage() for record in caplog.records]
    unit_lines = [m for m in messages if m.startswith("unit ")]
    assert len(unit_lines) == 30
    assert unit_lines[0] == (
        "unit pipeline=site gas_day=2026-12-18 cycle=TIM direction=receipt status=loaded "
        "rows_parsed=5 inserted=4 updated=0 unchanged=0 rejected=1 flagged=0 "
        f"raw_file=runs/{run_dir.name}/raw/site/2026-12-18/1-TIM_receipt.json"
    )
    assert (
        "summary pipeline=site cycle=TIM units=6 loaded=6 not_available=0 failed=0 "
        "rows_parsed=30 inserted=29 updated=0 unchanged=0 rejected=1 flagged=0"
    ) in messages
    assert any(m.startswith("run finished exit_code=0 units=30 loaded=30") for m in messages)
    # The same lines are in the run's log file, each tagged with the run id.
    log_text = (run_dir / "run.log").read_text(encoding="utf-8")
    assert log_text.count(f"run_id={run_dir.name} unit ") == 30
    assert "secret-pw" not in log_text and "secret-pw" not in caplog.text


# --- replay --------------------------------------------------------------------------------


def test_replay_reloads_saved_raw_files_without_fetching(settings: Settings, loaded: list) -> None:
    adapter = make_adapter("site")
    _, first, first_dir = do_run(settings, {"site": adapter})
    fetched_before = len(adapter.fetched)
    loaded.clear()

    code = run_module.replay(
        settings,
        first_dir.name,
        registry={"site": adapter},
        connect=lambda s: FakeConnection(),  # type: ignore[arg-type]
    )
    assert code == 0
    assert len(adapter.fetched) == fetched_before  # no network
    assert len(loaded) == 30
    # Rows still point at the original raw files, with the original fetch time.
    assert loaded[0][0]["file_name"] == first["units"][0]["raw_file"]
    assert loaded[0][0]["scrape_date"] == NOW.replace(tzinfo=None)
