"""Runs the pipeline: fetch -> save raw -> parse -> normalize -> validate -> load.

The unit of work is one (pipeline, gas day, cycle, direction): one request, one
raw file, one database transaction, one log line. A failure is contained to its
unit, and a site that cannot be opened is contained to its pipeline (D-018).
"""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path

import psycopg

from criterion_pipeline import load
from criterion_pipeline.adapters import REGISTRY
from criterion_pipeline.adapters.base import Adapter
from criterion_pipeline.config import ConfigError, Settings
from criterion_pipeline.gasday import gas_day_window
from criterion_pipeline.log import LOGGER_NAME, kv, setup_logging
from criterion_pipeline.model import (
    Cycle,
    Direction,
    FetchRequest,
    UnitResult,
    UnitStatus,
)
from criterion_pipeline.normalize import normalize
from criterion_pipeline.storage import RunDir
from criterion_pipeline.validate import validate

log = logging.getLogger(LOGGER_NAME)

EXIT_OK = 0
EXIT_PARTIAL_FAILURE = 1  # at least one unit or pipeline failed
EXIT_NOT_STARTED = 2  # bad configuration or database not usable; nothing was fetched

Connect = Callable[[Settings], psycopg.Connection]
Registry = Mapping[str, type[Adapter]]


def make_run_id(now: datetime) -> str:
    return f"{now.astimezone(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}"


def build_requests(pipeline: str, gas_days: list[date]) -> list[FetchRequest]:
    """Every cycle and both directions for each gas day, in posting order."""
    return [
        FetchRequest(pipeline, gas_day, cycle, direction)
        for gas_day in gas_days
        for cycle in Cycle
        for direction in Direction
    ]


def _unit_fields(request: FetchRequest) -> dict[str, str]:
    return {
        "pipeline": request.pipeline,
        "gas_day": request.gas_day.isoformat(),
        "cycle": request.cycle.name,
        "direction": request.direction.label,
    }


def _parse_and_load(
    adapter: Adapter,
    body: bytes,
    result: UnitResult,
    conn: psycopg.Connection,
    run_dir: RunDir,
    settings: Settings,
    seen: dict[str, FetchRequest],
) -> None:
    """Everything after the raw file is on disk. Fills in `result`.

    `seen` maps the sha256 of each non-empty body of this pipeline to the request
    that produced it.
    """
    request = result.request
    assert result.raw_file is not None and result.fetched_at is not None
    assert result.sha256 is not None
    records = adapter.parse(body)
    result.rows_parsed = len(records)
    if records:
        # Rows name their gas day and cycle, and receipt and delivery list
        # different points, so two requests can never truly get the same bytes.
        # Tallgrass has been seen re-sending its previous download (D-019); its
        # rows carry no direction, so this is the only way to catch a delivery
        # file arriving for a receipt request.
        earlier = seen.setdefault(result.sha256, request)
        if earlier != request:
            result.status = UnitStatus.FAILED
            result.error = (
                "response is byte-identical to the one for "
                f"{kv(**_unit_fields(earlier))}; nothing loaded"
            )
            return
    if not records:
        if request.cycle is Cycle.TIM:
            # Timely is posted the day before the gas day, so for any day in the
            # window it must exist. Its absence means the site or filter is broken.
            result.status = UnitStatus.FAILED
            result.error = "Timely cycle has no rows"
        else:
            result.status = UnitStatus.NOT_AVAILABLE  # not posted (yet): not an error
        return

    rows = [
        normalize(record, adapter.spec, request, result.raw_file, result.fetched_at)
        for record in records
    ]
    valid, rejects, flags = validate(rows, request)
    run_dir.append_rejects(request, result.raw_file, rejects)
    run_dir.append_flags(request, result.raw_file, flags)
    result.rejected, result.flagged = len(rejects), len(flags)

    # Negative-capacity rows are rejected but are a real source condition, not a
    # sign of a broken file, so they don't count toward the limit (D-014).
    reject_share = sum(r.counts_toward_limit for r in rejects) / len(rows)
    if reject_share > settings.reject_threshold:
        # So many bad rows points at a layout change, not at bad data: load nothing.
        result.status = UnitStatus.FAILED
        result.error = (
            f"{reject_share:.0%} of rows rejected (limit {settings.reject_threshold:.0%}); "
            "nothing loaded"
        )
        return
    result.counts = load.upsert(conn, [row.values for row in valid])
    result.status = UnitStatus.LOADED


def _log_unit(result: UnitResult) -> None:
    line = kv(
        **_unit_fields(result.request),
        status=result.status.value,
        rows_parsed=result.rows_parsed,
        inserted=result.counts.inserted,
        updated=result.counts.updated,
        unchanged=result.counts.unchanged,
        rejected=result.rejected,
        flagged=result.flagged,
        raw_file=result.raw_file,
        **({"error": result.error} if result.error else {}),
    )
    if result.status is UnitStatus.FAILED:
        log.error("unit %s", line)
    elif result.rejected:
        log.warning("unit %s", line)
    else:
        log.info("unit %s", line)


def _run_unit(
    adapter: Adapter,
    request: FetchRequest,
    conn: psycopg.Connection,
    run_dir: RunDir,
    settings: Settings,
    seen: dict[str, FetchRequest],
) -> UnitResult:
    result = UnitResult(request=request, status=UnitStatus.FAILED)
    try:
        raw = adapter.fetch(request)
        # The raw file is written before anything tries to understand the body.
        path, result.sha256 = run_dir.write_raw(raw, adapter.spec.raw_ext)
        result.raw_file = run_dir.relative(path)
        result.url, result.fetched_at = raw.url, raw.fetched_at
        _parse_and_load(adapter, raw.body, result, conn, run_dir, settings, seen)
    except Exception as exc:  # contained to this unit; logged with its context
        result.status = UnitStatus.FAILED
        result.error = f"{type(exc).__name__}: {exc}"
        log.exception("unit raised %s", kv(**_unit_fields(request)))
    _log_unit(result)
    return result


def _run_pipeline(
    name: str,
    adapter_cls: type[Adapter],
    gas_days: list[date],
    conn: psycopg.Connection,
    run_dir: RunDir,
    settings: Settings,
) -> list[UnitResult]:
    requests = build_requests(name, gas_days)
    results: list[UnitResult] = []
    seen: dict[str, FetchRequest] = {}
    try:
        with adapter_cls(settings) as adapter:
            for request in requests:
                results.append(_run_unit(adapter, request, conn, run_dir, settings, seen))
    except Exception as exc:  # the site could not be opened, or no longer matches the adapter
        log.exception("pipeline failed %s", kv(pipeline=name))
        done = {result.request for result in results}
        error = f"pipeline failed: {type(exc).__name__}: {exc}"
        for request in requests:
            if request not in done:
                results.append(UnitResult(request, UnitStatus.FAILED, error=error))
    return results


def _totals(results: list[UnitResult]) -> dict[str, int]:
    return {
        "units": len(results),
        "loaded": sum(r.status is UnitStatus.LOADED for r in results),
        "not_available": sum(r.status is UnitStatus.NOT_AVAILABLE for r in results),
        "failed": sum(r.status is UnitStatus.FAILED for r in results),
        "rows_parsed": sum(r.rows_parsed for r in results),
        "inserted": sum(r.counts.inserted for r in results),
        "updated": sum(r.counts.updated for r in results),
        "unchanged": sum(r.counts.unchanged for r in results),
        "rejected": sum(r.rejected for r in results),
        "flagged": sum(r.flagged for r in results),
    }


def _finish(run_dir: RunDir, results: list[UnitResult], context: dict[str, object]) -> int:
    """Log the summary, write the manifest and return the exit code."""

    def by_cycle(result: UnitResult) -> tuple[str, int]:
        return result.request.pipeline, result.request.cycle.value

    for (pipeline, cycle_id), group in groupby(sorted(results, key=by_cycle), key=by_cycle):
        log.info(
            "summary %s", kv(pipeline=pipeline, cycle=Cycle(cycle_id).name, **_totals(list(group)))
        )
    totals = _totals(results)
    exit_code = EXIT_PARTIAL_FAILURE if totals["failed"] else EXIT_OK
    run_dir.write_manifest({**context, "exit_code": exit_code, "totals": totals}, results)
    log.log(
        logging.ERROR if exit_code else logging.INFO,
        "run finished %s",
        kv(exit_code=exit_code, **totals, run_dir=run_dir.root.as_posix()),
    )
    return exit_code


def _open_database(settings: Settings, connect: Connect) -> psycopg.Connection | None:
    try:
        conn = connect(settings)
        load.check_ready(conn)
        return conn
    except (psycopg.Error, load.NotReadyError) as exc:
        # str(exc) of a psycopg error never contains the password.
        log.error("database not usable %s", kv(error=f"{type(exc).__name__}: {exc}"))
        return None


def run(
    settings: Settings,
    *,
    registry: Registry = REGISTRY,
    connect: Connect = load.connect,
    now: datetime | None = None,
) -> int:
    """Scrape and load every selected pipeline. Returns the process exit code."""
    now = now or settings.run_as_of or datetime.now(UTC)
    names = list(settings.pipelines or registry)
    unknown = [name for name in names if name not in registry]
    if unknown:
        raise ConfigError(f"Unknown pipelines {unknown}; registered: {sorted(registry)}")

    run_dir = RunDir(settings.data_dir, make_run_id(datetime.now(UTC)))
    teardown = setup_logging(run_dir.run_id, settings.log_level, run_dir.log_path)
    try:
        gas_days = gas_day_window(now, settings.gas_days)
        context: dict[str, object] = {
            "run_id": run_dir.run_id,
            "mode": "run",
            "as_of": now.isoformat(),
            "gas_days": [day.isoformat() for day in gas_days],
            "pipelines": names,
        }
        log.info(
            "run started %s",
            kv(pipelines=",".join(names), gas_days=",".join(context["gas_days"])),  # type: ignore[arg-type]
        )
        conn = _open_database(settings, connect)
        if conn is None:
            return EXIT_NOT_STARTED
        results: list[UnitResult] = []
        try:
            for name in names:
                results += _run_pipeline(name, registry[name], gas_days, conn, run_dir, settings)
        finally:
            conn.close()
        return _finish(run_dir, results, context)
    finally:
        teardown()


def replay(
    settings: Settings,
    source_run_id: str,
    *,
    registry: Registry = REGISTRY,
    connect: Connect = load.connect,
) -> int:
    """Re-parse and re-load the saved raw files of an earlier run. No network.

    Used after fixing a parser or mapping: the site is not asked again, and
    rows keep pointing at the original raw files.
    """
    source_manifest = settings.data_dir / "runs" / source_run_id / "manifest.json"
    if not source_manifest.is_file():
        raise ConfigError(f"No manifest for run {source_run_id!r} at {source_manifest}")
    units = json.loads(source_manifest.read_text(encoding="utf-8"))["units"]

    run_dir = RunDir(settings.data_dir, make_run_id(datetime.now(UTC)))
    teardown = setup_logging(run_dir.run_id, settings.log_level, run_dir.log_path)
    try:
        log.info("replay started %s", kv(source_run=source_run_id, units=len(units)))
        conn = _open_database(settings, connect)
        if conn is None:
            return EXIT_NOT_STARTED
        results: list[UnitResult] = []
        seen: dict[str, FetchRequest] = {}
        try:
            for unit in units:
                if not unit["raw_file"] or unit["pipeline"] not in registry:
                    continue  # nothing was saved for it, or the pipeline is gone
                request = FetchRequest(
                    unit["pipeline"],
                    date.fromisoformat(unit["gas_day"]),
                    Cycle[unit["cycle"]],
                    Direction[unit["direction"].upper()],
                )
                result = UnitResult(
                    request=request,
                    status=UnitStatus.FAILED,
                    raw_file=unit["raw_file"],
                    sha256=unit["sha256"],
                    url=unit["url"],
                    fetched_at=datetime.fromisoformat(unit["fetched_at"]),
                )
                try:
                    body = Path(settings.data_dir, unit["raw_file"]).read_bytes()
                    adapter = registry[request.pipeline](settings)  # not opened: parse only
                    _parse_and_load(adapter, body, result, conn, run_dir, settings, seen)
                except Exception as exc:  # contained to this unit; logged with its context
                    result.status = UnitStatus.FAILED
                    result.error = f"{type(exc).__name__}: {exc}"
                    log.exception("unit raised %s", kv(**_unit_fields(request)))
                _log_unit(result)
                results.append(result)
        finally:
            conn.close()
        context = {"run_id": run_dir.run_id, "mode": "replay", "source_run": source_run_id}
        return _finish(run_dir, results, context)
    finally:
        teardown()
