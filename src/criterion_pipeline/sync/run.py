"""The sync run: watermark -> bound -> export -> PUT -> COPY -> merge -> clean up.

There is no resume logic (D-022). Until the merge commits, nothing a run does is
visible to the next one, which starts from the same watermark and exports again. The
merge saves the rows and the watermark together, so after it there is nothing to redo.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from criterion_pipeline import load
from criterion_pipeline.config import Settings, SnowflakeSettings
from criterion_pipeline.log import LOGGER_NAME, kv, setup_logging
from criterion_pipeline.run import EXIT_NOT_STARTED, EXIT_OK, EXIT_PARTIAL_FAILURE, make_run_id
from criterion_pipeline.sync import source
from criterion_pipeline.sync.export import write_export
from criterion_pipeline.sync.warehouse import MergeResult, SnowflakeError, Warehouse

log = logging.getLogger(LOGGER_NAME)

EXPORT_NAME = "flow_raw.csv.gz"

ConnectPostgres = Callable[[Settings], psycopg.Connection]
OpenWarehouse = Callable[[SnowflakeSettings, str], Warehouse]


class ClockError(Exception):
    """The Postgres clock is not past the watermark."""


class _Run:
    """One sync run. Holds what the final log line and a failure record need."""

    def __init__(
        self,
        sync_id: str,
        directory: Path,
        full: bool,
        pg: psycopg.Connection,
        warehouse: Warehouse,
        after_step: Callable[[str], None],
    ) -> None:
        self.sync_id = sync_id
        self.path = directory / EXPORT_NAME
        self.full = full
        self.mode = "full" if full else "incremental"
        self.pg = pg
        self.warehouse = warehouse
        self.after_step = after_step
        self.step = "watermark"
        self.low: datetime | None = None
        self.high: datetime | None = None
        self.exported: int | None = None
        self.result: MergeResult | None = None

    def _done(self, **fields: object) -> None:
        log.info("step %s", kv(step=self.step, **fields))
        self.after_step(self.step)

    def execute(self) -> None:
        watermark = self.warehouse.watermark()
        self.low = None if self.full else watermark
        self._done(watermark=watermark)

        self.step = "upper_bound"
        self.high = source.upper_bound(self.pg)
        if watermark is not None and self.high <= watermark:
            raise ClockError(
                f"Postgres time {self.high} is not after the watermark {watermark}: the clock "
                "moved back, or Snowflake was synced from another database. Nothing was synced."
            )
        self._done(window_low=self.low, window_high=self.high)

        self.step = "export"
        rows = (
            source.read_all(self.pg)
            if self.full
            else source.read_window(self.pg, self.low, self.high)
        )
        self.exported = write_export(self.path, self.sync_id, rows)
        self._done(rows=self.exported, file=self.path.as_posix())

        if self.exported:
            self.step = "put"
            self._done(status=self.warehouse.put(self.path, self.sync_id))
            self.step = "copy"
            self._done(rows_staged=self.warehouse.copy(self.sync_id))

        # Also with nothing to merge: the run is recorded and the watermark moves.
        self.step = "merge"
        self.result = self.warehouse.merge(
            self.sync_id, watermark, self.high, self.exported, self.mode
        )
        self._done(status=self.result.status)
        if self.result.stale_skipped:
            log.warning(
                "staged rows older than production were skipped %s",
                kv(rows=self.result.stale_skipped),
            )

        self.step = "clean_up"
        if self.exported:
            try:
                self.warehouse.remove_staged_file(self.sync_id)
            except SnowflakeError as exc:  # the data is already correct; only a file is left
                log.warning("staged file not removed %s", kv(error=exc))

    def finish(self, status: str) -> None:
        r = self.result
        log.log(
            logging.INFO if status == "succeeded" else logging.ERROR,
            "sync finished %s",
            kv(
                status=status,
                mode=self.mode,
                window_low=self.low,
                window_high=self.high,
                exported=self.exported,
                staged=r.staged if r else None,
                inserted=r.inserted if r else None,
                updated=r.updated if r else None,
                deleted=r.deleted if r else None,
                unchanged=r.unchanged if r else None,
                **({} if status == "succeeded" else {"failed_step": self.step}),
            ),
        )

    def record_failure(self, error: str) -> None:
        try:
            self.warehouse.record_failure(
                self.sync_id, self.mode, self.low, self.high, self.exported, self.step, error
            )
        except Exception:  # the run has failed already; the log and exit code still say so
            log.exception("failure not recorded in SYNC_RUNS")


def sync(
    settings: Settings,
    snowflake: SnowflakeSettings,
    *,
    full: bool = False,
    connect: ConnectPostgres = load.connect,
    open_warehouse: OpenWarehouse = Warehouse.open,
    after_step: Callable[[str], None] = lambda step: None,
) -> int:
    """Run one sync and return the exit code (D-018).

    `after_step` is called with the name of each finished step. The crash tests use it
    to stop a run at an exact point.
    """
    sync_id = make_run_id(datetime.now(UTC))
    directory = settings.data_dir / "sync" / sync_id
    directory.mkdir(parents=True)
    teardown = setup_logging(sync_id, settings.log_level, directory / "sync.log")
    pg = warehouse = None
    try:
        log.info("sync started %s", kv(mode="full" if full else "incremental"))
        try:
            pg = connect(settings)
            source.check_ready(pg)
            warehouse = open_warehouse(snowflake, sync_id)
        except (psycopg.Error, load.NotReadyError, SnowflakeError) as exc:
            # Neither driver puts the password or key in its messages.
            log.error("sync not started %s", kv(error=f"{type(exc).__name__}: {exc}"))
            return EXIT_NOT_STARTED
        run = _Run(sync_id, directory, full, pg, warehouse, after_step)
        try:
            run.execute()
        except Exception as exc:  # logged with its step; production is as it was
            log.exception("sync failed %s", kv(step=run.step))
            run.record_failure(f"{type(exc).__name__}: {exc}")
            run.finish("failed")
            return EXIT_PARTIAL_FAILURE
        run.finish("succeeded")
        return EXIT_OK
    finally:
        for resource in (pg, warehouse):
            if resource is not None:
                resource.close()
        teardown()


def deploy(
    settings: Settings,
    snowflake: SnowflakeSettings,
    *,
    open_warehouse: OpenWarehouse = Warehouse.open,
) -> int:
    """Create the Snowflake schema and objects (sql/part3/01 and 02)."""
    run_id = make_run_id(datetime.now(UTC))
    teardown = setup_logging(run_id, settings.log_level, None)
    try:
        try:
            warehouse = open_warehouse(snowflake, run_id)
        except SnowflakeError as exc:
            log.error("cannot connect to Snowflake %s", kv(error=exc))
            return EXIT_NOT_STARTED
        try:
            warehouse.create_schema(snowflake.schema)
            warehouse.deploy()
        except SnowflakeError as exc:
            log.error("snowflake setup failed %s", kv(error=exc))
            return EXIT_PARTIAL_FAILURE
        finally:
            warehouse.close()
        log.info(
            "snowflake setup done %s", kv(database=snowflake.database, schema=snowflake.schema)
        )
        return EXIT_OK
    finally:
        teardown()
