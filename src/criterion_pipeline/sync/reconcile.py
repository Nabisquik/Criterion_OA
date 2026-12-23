"""Compare Postgres and Snowflake row by row (D-024).

`compare` is a pure function over two lists of rows; `reconcile` reads them, logs the
report and returns the exit code: 0 match, 1 differences or stale, 2 not comparable.
"""

from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from criterion_pipeline import load
from criterion_pipeline.config import Settings, SnowflakeSettings
from criterion_pipeline.log import LOGGER_NAME, kv, setup_logging
from criterion_pipeline.run import EXIT_NOT_STARTED, EXIT_OK, EXIT_PARTIAL_FAILURE, make_run_id
from criterion_pipeline.sync import source
from criterion_pipeline.sync.columns import (
    BOOKKEEPING,
    KEY_COLUMNS,
    SOURCE_COLUMNS,
    VALUE_COLUMNS,
    VERSION_COLUMN,
)
from criterion_pipeline.sync.run import ConnectPostgres, OpenWarehouse
from criterion_pipeline.sync.warehouse import SnowflakeError, Warehouse

log = logging.getLogger(LOGGER_NAME)

TOTALS = ("operating_capacity", "scheduled_quantity", "operationally_available")
MAX_LINES_PER_GROUP = 20  # differences printed per pipeline and gas day; all are counted

Row = dict[str, Any]
Key = tuple[Any, ...]
Group = tuple[str, str]  # tsp, gas day


@dataclass
class GroupReport:
    """One pipeline and gas day. Pending rows are left out of every figure."""

    postgres_rows: int = 0
    snowflake_rows: int = 0
    postgres_totals: dict[str, float] = field(default_factory=lambda: dict.fromkeys(TOTALS, 0.0))
    snowflake_totals: dict[str, float] = field(default_factory=lambda: dict.fromkeys(TOTALS, 0.0))
    differences: list[str] = field(default_factory=list)


@dataclass
class Report:
    groups: dict[Group, GroupReport] = field(default_factory=lambda: defaultdict(GroupReport))
    pending: int = 0
    oldest_pending: datetime | None = None
    bookkeeping_differences: int = 0

    @property
    def differences(self) -> int:
        return sum(len(g.differences) for g in self.groups.values())


def same(a: Any, b: Any) -> bool:  # noqa: ANN401 - any column value
    """NULL equals only NULL. Doubles may differ by rounding noise, nothing else may."""
    if a is None or b is None:
        return a is b
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)
    return a == b


def _key(row: Row) -> Key:
    return tuple(row[c] for c in KEY_COLUMNS)


def _group(row: Row) -> Group:
    return str(row["tsp"]), str(row["eff_gas_day"])


def _describe(row: Row) -> dict[str, Any]:
    return {c: row[c] for c in ("loc", "loc_qti", "cycle_id")}


def _add(totals: dict[str, float], row: Row) -> None:
    for column in TOTALS:
        totals[column] += row[column] or 0.0


def compare(postgres: Iterable[Row], snowflake: list[Row], watermark: datetime) -> Report:
    """Compare what should be in Snowflake at `watermark` with what is there."""
    report = Report()
    remaining = {_key(row): row for row in snowflake}
    copies = Counter(_key(row) for row in snowflake)
    pending: set[Key] = set()

    for row in postgres:
        key = _key(row)
        other = remaining.pop(key, None)
        if row[VERSION_COLUMN] > watermark:
            # Changed since the last sync: Snowflake rightly has the old version or none.
            pending.add(key)
            report.pending += 1
            stamp = row[VERSION_COLUMN]
            report.oldest_pending = min(report.oldest_pending or stamp, stamp)
            continue
        group = report.groups[_group(row)]
        group.postgres_rows += 1
        _add(group.postgres_totals, row)
        if other is None:
            group.differences.append(kv(problem="missing_in_snowflake", **_describe(row)))
            continue
        for column in VALUE_COLUMNS:
            if not same(row[column], other[column]):
                group.differences.append(
                    kv(
                        problem="value_differs",
                        **_describe(row),
                        column=column,
                        postgres=repr(row[column]),
                        snowflake=repr(other[column]),
                    )
                )
        if any(not same(row[c], other[c]) for c in BOOKKEEPING):
            report.bookkeeping_differences += 1

    for row in remaining.values():
        report.groups[_group(row)].differences.append(
            kv(problem="only_in_snowflake", **_describe(row))
        )
    seen: set[Key] = set()
    for row in snowflake:
        key = _key(row)
        if key not in pending:
            group = report.groups[_group(row)]
            group.snowflake_rows += 1
            _add(group.snowflake_totals, row)
        if copies[key] > 1 and key not in seen:  # wrong even for a pending key
            seen.add(key)
            report.groups[_group(row)].differences.append(
                kv(problem="duplicate_in_snowflake", **_describe(row), copies=copies[key])
            )
    return report


def _log_report(report: Report) -> None:
    for (tsp, gas_day), group in sorted(report.groups.items()):
        figures: dict[str, Any] = {
            "pg_rows": group.postgres_rows,
            "sf_rows": group.snowflake_rows,
        }
        for column in TOTALS:
            figures[f"pg_{column}"] = group.postgres_totals[column]
            figures[f"sf_{column}"] = group.snowflake_totals[column]
        bad = bool(group.differences)
        log.log(
            logging.ERROR if bad else logging.INFO,
            "gas_day %s",
            kv(
                tsp=tsp,
                gas_day=gas_day,
                result="DIFFERENT" if bad else "match",
                differences=len(group.differences),
                **figures,
            ),
        )
        for line in group.differences[:MAX_LINES_PER_GROUP]:
            log.error("difference %s %s", kv(tsp=tsp, gas_day=gas_day), line)
        hidden = len(group.differences) - MAX_LINES_PER_GROUP
        if hidden > 0:
            log.error("difference %s", kv(tsp=tsp, gas_day=gas_day, more_not_shown=hidden))
    if report.bookkeeping_differences:
        log.warning(
            "same values, different bookkeeping (not a failure) %s",
            kv(rows=report.bookkeeping_differences, columns=",".join(BOOKKEEPING)),
        )


def _as_rows(rows: Iterable[tuple[Any, ...]]) -> list[Row]:
    return [dict(zip(SOURCE_COLUMNS, row, strict=True)) for row in rows]


def reconcile(
    settings: Settings,
    snowflake: SnowflakeSettings,
    *,
    connect: ConnectPostgres = load.connect,
    open_warehouse: OpenWarehouse = Warehouse.open,
) -> int:
    run_id = make_run_id(datetime.now(UTC))
    directory = settings.data_dir / "sync" / run_id
    directory.mkdir(parents=True)
    teardown = setup_logging(run_id, settings.log_level, directory / "reconcile.log")
    pg = warehouse = None
    try:
        try:
            pg = connect(settings)
            source.check_ready(pg)
            warehouse = open_warehouse(snowflake, run_id)
            # Snowflake first: anything Postgres changes after this is past the watermark.
            watermark, production = warehouse.production()
            if watermark is None:
                log.error("nothing to compare: Snowflake has never been synced")
                return EXIT_NOT_STARTED
            # flow_uuid is uuid in Postgres and text in Snowflake.
            rows = [
                {**row, "flow_uuid": str(row["flow_uuid"])} for row in _as_rows(source.read_all(pg))
            ]
            now = source.now(pg)
        except (psycopg.Error, load.NotReadyError, SnowflakeError) as exc:
            log.error("cannot compare %s", kv(error=f"{type(exc).__name__}: {exc}"))
            return EXIT_NOT_STARTED

        report = compare(rows, _as_rows(production), watermark)
        _log_report(report)
        waited = now - report.oldest_pending if report.oldest_pending else timedelta(0)
        stale = report.pending > 0 and waited > timedelta(minutes=settings.sync_max_lag_minutes)
        failed = stale or report.differences > 0
        log.log(
            logging.ERROR if failed else logging.INFO,
            "reconcile finished %s",
            kv(
                result="DIFFERENT" if report.differences else "STALE" if stale else "match",
                watermark=watermark,
                postgres_rows=len(rows),
                snowflake_rows=len(production),
                differences=report.differences,
                pending=report.pending,
                oldest_pending_minutes=int(waited.total_seconds() // 60),
                max_lag_minutes=settings.sync_max_lag_minutes,
            ),
        )
        return EXIT_PARTIAL_FAILURE if failed else EXIT_OK
    finally:
        for resource in (pg, warehouse):
            if resource is not None:
                resource.close()
        teardown()
