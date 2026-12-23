"""Prove the Part 3 sync end to end on a real Snowflake account: `make verify-sync`.

The checks are split into independent parts that run at the same time, one process each.
Every part works only in its own throwaway Postgres database (criterion_verify_<part>)
and Snowflake schema (PIPELINE_VERIFY_<PART>), which it drops and creates again on every
run. The names are fixed here, so the real data cannot be touched.

The data is the saved AlaTenn Timely posting: 8 receipt and 62 delivery rows (the
"Total" of each file). Prints one line per check, in Markdown, and exits 1 if any fails.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from psycopg import sql

from criterion_pipeline import load
from criterion_pipeline.adapters.alatenn import SPEC, parse_postings
from criterion_pipeline.config import ConfigError, Settings, SnowflakeSettings
from criterion_pipeline.model import Cycle, Direction, FetchRequest
from criterion_pipeline.normalize import normalize
from criterion_pipeline.sync.columns import EXPORT_COLUMNS, SOURCE_COLUMNS
from criterion_pipeline.sync.reconcile import reconcile
from criterion_pipeline.sync.run import EXPORT_NAME, sync
from criterion_pipeline.sync.warehouse import SnowflakeError, Warehouse

ROOT = Path(__file__).resolve().parents[1]
LOC = "010137"  # receipt point in the fixture: capacity 65000, scheduled 504
SESSION = "20990101T000000Z-0000"  # sync id of this script's own connection
ONE_UPDATE = "succeeded: exported 1, inserted 0, updated 1, deleted 0"


class Killed(BaseException):
    """Stops a run like a killed process: its error handling does not get to run."""


class Verifier:
    def __init__(self, settings: Settings, snowflake: SnowflakeSettings) -> None:
        self.settings, self.snowflake = settings, snowflake
        self.failed = 0
        self.log = ""
        self.pg = load.connect(settings)
        self.sf = Warehouse.open(snowflake, SESSION)
        self.batch_no = 0

    # --- setup ---------------------------------------------------------------------

    def reset(self) -> None:
        self.pg.execute("DROP SCHEMA IF EXISTS pipeline CASCADE")
        for path in sorted((ROOT / "db" / "init").glob("0*.sql")):
            self.pg.execute(path.read_text(encoding="utf-8"))
        self.sf.query(f"DROP SCHEMA IF EXISTS {self.snowflake.schema}")
        self.sf.create_schema(self.snowflake.schema)
        self.sf.deploy()

    def scrape(self) -> None:
        """Load the fixture the way Part 1 does. Every call is a new scrape of the same data."""
        for direction in Direction:
            path = ROOT / "tests" / "fixtures" / "alatenn" / f"timely_{direction.label}.json"
            request = FetchRequest("alatenn", date(2026, 12, 19), Cycle.TIM, direction)
            rows = [
                normalize(r, SPEC, request, f"runs/{direction.label}.json", datetime.now(UTC))
                for r in parse_postings(path.read_bytes())
            ]
            load.upsert(self.pg, [row.values for row in rows])

    # --- actions -------------------------------------------------------------------

    def _quietly(self, action: Callable[[], int]) -> int:
        """Run it with its log captured, to quote from or to show if a check fails."""
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stderr(buffer):
                return action()
        finally:
            self.log = buffer.getvalue()

    def sync(self, **options: Any) -> int:  # noqa: ANN401 - sync() options
        return self._quietly(lambda: sync(self.settings, self.snowflake, **options))

    def reconcile(self, settings: Settings | None = None) -> int:
        return self._quietly(lambda: reconcile(settings or self.settings, self.snowflake))

    def stop_after(self, step: str, error: BaseException) -> Callable[[str], None]:
        def hook(finished: str) -> None:
            if finished == step:
                raise error

        return hook

    def edit(self, assignment: str, loc: str = LOC) -> None:
        self.pg.execute(f"UPDATE pipeline.flow_raw SET {assignment} WHERE loc = %s", (loc,))

    # --- looking at the result -----------------------------------------------------

    def last_run(self) -> str:
        row = self.sf.query(
            "SELECT STATUS, ROWS_EXPORTED, INSERTED, UPDATED, DELETED FROM SYNC_RUNS "
            "ORDER BY FINISHED_AT DESC LIMIT 1"
        )[0]
        return "{}: exported {}, inserted {}, updated {}, deleted {}".format(*row)

    def one(self, statement: str, *params: Any) -> Any:  # noqa: ANN401 - any value
        return self.sf.query(statement, params)[0][0]

    def scheduled(self) -> float:
        return self.one("SELECT SCHEDULED_QUANTITY FROM FLOW_RAW WHERE LOC = ?", LOC)

    def fingerprint(self) -> Any:  # noqa: ANN401
        return self.one("SELECT HASH_AGG(*) FROM FLOW_RAW")

    def check(self, scenario: str, expected: object, actual: object) -> None:
        ok = expected == actual
        self.failed += not ok
        print(f"| {'PASS' if ok else 'FAIL'} | {scenario} | {actual} |", flush=True)
        if not ok:
            print(f"\nexpected: {expected}\n{self.log}", flush=True)

    # --- hand-made batches -----------------------------------------------------------

    def stage(self, *versions: dict[str, str]) -> str:
        """Stage versions of the LOC row: its production values, with some SQL overrides."""
        self.batch_no += 1
        sync_id = f"20990101T000000Z-{self.batch_no:04x}"
        for row_no, overrides in enumerate(versions, start=1):
            values = {c: c.upper() for c in SOURCE_COLUMNS}
            values |= {"sync_id": f"'{sync_id}'", "row_no": str(row_no), **overrides}
            self.sf.query(
                f"INSERT INTO FLOW_RAW_STAGING ({', '.join(EXPORT_COLUMNS)}) "
                f"SELECT {', '.join(values[c] for c in EXPORT_COLUMNS)} FROM FLOW_RAW "
                f"WHERE LOC = '{LOC}'"
            )
        return sync_id

    def refused(self, *args: Any) -> str:  # noqa: ANN401 - merge() arguments
        before = self.fingerprint(), self.sf.watermark()
        try:
            self.sf.merge(*args)
        except SnowflakeError as exc:
            same = (self.fingerprint(), self.sf.watermark()) == before
            # Snowflake reports the name the procedure gave the exception.
            names = ("WRONG_WATERMARK", "WRONG_COUNT", "EMPTY_FULL")
            name = next((n for n in names if f"'{n}'" in str(exc)), str(exc))
            return f"refused ({name}), {'nothing changed' if same else 'DATA CHANGED'}"
        return "accepted"


def start(v: Verifier) -> None:
    """A synced pair of databases, for the parts that are not about the first run."""
    v.scrape()
    if v.sync() != 0:
        raise RuntimeError(f"first sync failed\n{v.log}")


def verify_changes(v: Verifier) -> None:
    v.sf.deploy()  # running the setup twice must be harmless
    v.scrape()
    code = v.sync()
    v.check(
        "Clean first run",
        "exit 0, succeeded: exported 70, inserted 70, updated 0, deleted 0",
        f"exit {code}, {v.last_run()}",
    )
    v.check("Reconcile after it", 0, v.reconcile())

    v.scrape()
    v.sync()
    v.check(
        "Same data scraped again, second sync",
        "succeeded: exported 0, inserted 0, updated 0, deleted 0",
        v.last_run(),
    )

    v.edit("scheduled_quantity = 600")
    v.sync()
    v.check("One value changed, 504 to 600", ONE_UPDATE, v.last_run())
    v.check("The new value is in Snowflake", 600.0, v.scheduled())
    v.edit("design_capacity = NULL")
    v.sync()
    v.check("Value changed to NULL", ONE_UPDATE, v.last_run())
    v.edit("design_capacity = 65000")
    v.sync()
    v.check("Value changed from NULL", ONE_UPDATE, v.last_run())

    # Types and text
    tricky = 'a "quoted", \\N \\ name\nline two é '
    v.pg.execute(
        "UPDATE pipeline.flow_raw SET loc_zone = '', loc_name = %s, storage_pct_full = 0.07, "
        "no_notice_quantity = 0.1::float8 + 0.2::float8, date_cycle_id = 9223372036854775807 "
        "WHERE loc = %s",
        (tricky, LOC),
    )
    v.sync()
    v.check(
        "Empty string stays an empty string, NULL stays NULL",
        ("", None),
        v.sf.query("SELECT LOC_ZONE, LOC_SEGMENT FROM FLOW_RAW WHERE LOC = ?", (LOC,))[0],
    )
    v.check(
        "Quotes, comma, backslash, newline, accent, trailing space survive",
        True,
        v.one("SELECT LOC_NAME FROM FLOW_RAW WHERE LOC = ?", LOC) == tricky,
    )
    exact = v.sf.query(
        "SELECT STORAGE_PCT_FULL::VARCHAR, NO_NOTICE_QUANTITY = 0.1::FLOAT + 0.2::FLOAT, "
        "DATE_CYCLE_ID::VARCHAR FROM FLOW_RAW WHERE LOC = ?",
        (LOC,),
    )[0]
    v.check("Numbers keep their precision", ("0.07", True, "9223372036854775807"), exact)
    stamps = "scrape_date, load_date, updated_at AT TIME ZONE 'UTC'"
    postgres = v.pg.execute(
        f"SELECT {stamps} FROM pipeline.flow_raw WHERE loc = %s", (LOC,)
    ).fetchone()
    v.sf.query("ALTER SESSION SET TIMEZONE = 'America/Chicago'")
    there = v.sf.query(
        "SELECT SCRAPE_DATE, LOAD_DATE, UPDATED_AT FROM FLOW_RAW WHERE LOC = ?", (LOC,)
    )
    v.sf.query("ALTER SESSION SET TIMEZONE = 'UTC'")
    v.check("Timestamps are identical, read from another time zone", True, postgres == there[0])


def verify_procedure(v: Verifier) -> None:
    start(v)
    # The procedure on hand-made batches. Production is first set back to an old version, and
    # the right answer is always the current Postgres row, so both sides match afterwards.
    truth = v.scheduled()
    older = {"scheduled_quantity": "1", "updated_at": "DATEADD(minute, 30, UPDATED_AT)"}
    tie = {
        "scheduled_quantity": "2",
        "updated_at": "DATEADD(hour, 1, UPDATED_AT)",
        "load_date": "DATEADD(hour, -1, LOAD_DATE)",
    }
    latest = {"scheduled_quantity": str(truth), "updated_at": "DATEADD(hour, 1, UPDATED_AT)"}
    for order, versions in (("first", (latest, tie, older)), ("last", (older, tie, latest))):
        v.sf.query(
            "UPDATE FLOW_RAW SET SCHEDULED_QUANTITY = 0, "
            "UPDATED_AT = DATEADD(hour, -1, UPDATED_AT) WHERE LOC = ?",
            (LOC,),
        )
        mark = v.sf.watermark()
        r = v.sf.merge(v.stage(*versions), mark, mark, 1, "incremental")
        v.check(
            f"Three versions of a key in staging, with a tie, latest listed {order}",
            (truth, "staged 3, duplicates 2, updated 1"),
            (v.scheduled(), f"staged {r.staged}, duplicates {r.duplicates}, updated {r.updated}"),
        )
    mark = v.sf.watermark()
    old = {"scheduled_quantity": "1", "updated_at": "DATEADD(hour, -1, UPDATED_AT)"}
    r = v.sf.merge(v.stage(old), mark, mark, 1, "incremental")
    v.check(
        "Staged version older than production",
        (truth, "updated 0, stale_skipped 1"),
        (v.scheduled(), f"updated {r.updated}, stale_skipped {r.stale_skipped}"),
    )
    v.check(
        "Batch that starts at an outdated watermark",
        "refused (WRONG_WATERMARK), nothing changed",
        v.refused(v.stage(latest), mark - timedelta(days=1), mark, 1, "incremental"),
    )
    v.check(
        "Batch with rows missing from staging",
        "refused (WRONG_COUNT), nothing changed",
        v.refused(v.stage(latest), mark, mark, 2, "incremental"),
    )
    v.check(
        "Full batch with no rows",
        "refused (EMPTY_FULL), nothing changed",
        v.refused("20990101T000000Z-ffff", mark, mark, 0, "full"),
    )
    v.check("Reconcile after all of these", 0, v.reconcile())


def verify_crashes(v: Verifier) -> None:
    start(v)
    # Repeating steps: stop a run right after its merge, then do every step again.
    v.edit("scheduled_quantity = 700")
    known = set(v.settings.data_dir.glob("sync/*"))
    with contextlib.suppress(Killed):
        v.sync(after_step=v.stop_after("merge", Killed()))
    (folder,) = set(v.settings.data_dir.glob("sync/*")) - known
    before = v.fingerprint()
    put = v.sf.put(folder / EXPORT_NAME, folder.name)
    staged = v.sf.copy(folder.name)
    r = v.sf.merge(folder.name, None, datetime.now(UTC).replace(tzinfo=None), 1, "incremental")
    v.check(
        "Same file PUT and COPY again, same CALL again",
        ("SKIPPED", 0, "already_applied", "unchanged"),
        (put, staged, r.status, "unchanged" if v.fingerprint() == before else "CHANGED"),
    )

    # Crash between COPY and merge
    v.edit("scheduled_quantity = 800")
    mark = v.sf.watermark()
    with contextlib.suppress(Killed):
        v.sync(after_step=v.stop_after("copy", Killed()))
    v.check(
        "Killed between COPY and merge",
        ("watermark unmoved", 700.0, "1 row left in staging"),
        (
            "watermark unmoved" if v.sf.watermark() == mark else "WATERMARK MOVED",
            v.scheduled(),
            f"{v.one('SELECT COUNT(*) FROM FLOW_RAW_STAGING')} row left in staging",
        ),
    )
    v.sync()
    v.check("Next run after the kill", ONE_UPDATE, v.last_run())
    v.check(
        "Reconcile after the kill, staging empty",
        (0, 0),
        (v.reconcile(), v.one("SELECT COUNT(*) FROM FLOW_RAW_STAGING")),
    )
    v.edit("scheduled_quantity = 900")
    code = v.sync(after_step=v.stop_after("copy", RuntimeError("simulated failure")))
    row = v.sf.query("SELECT STATUS, FAILED_STEP FROM SYNC_RUNS ORDER BY FINISHED_AT DESC LIMIT 1")
    v.check("Failed run is in SYNC_RUNS", (1, "failed", "copy"), (code, *row[0]))


def verify_reconciliation(v: Verifier) -> None:
    start(v)
    v.sf.query(
        "UPDATE FLOW_RAW SET SCHEDULED_QUANTITY = SCHEDULED_QUANTITY + IFF(LOC = ?, 5, -5) "
        "WHERE LOC_QTI = 'RPQ' AND LOC IN (?, (SELECT MIN(LOC) FROM FLOW_RAW "
        "WHERE LOC_QTI = 'RPQ' AND LOC <> ?))",
        (LOC, LOC, LOC),
    )
    code = v.reconcile()
    v.check(
        "Two Snowflake values altered, day totals still equal",
        (1, 2),
        (code, v.log.count("problem=value_differs")),
    )
    excerpt = [line for line in v.log.splitlines() if " ERROR " in line]
    v.sync(full=True)
    v.check(
        "Full sync repairs them",
        ("succeeded: exported 70, inserted 0, updated 2, deleted 0", 0),
        (v.last_run(), v.reconcile()),
    )
    v.edit("scheduled_quantity = 1000")
    v.check("Changed in Postgres after the sync: pending", 0, v.reconcile())
    strict = replace(v.settings, sync_max_lag_minutes=0)
    v.check("The same with a lag limit of 0 minutes: stale", 1, v.reconcile(strict))

    print("\nReconcile output for the two altered values:\n")
    print("\n".join(excerpt))


def verify_deletes(v: Verifier) -> None:
    start(v)
    v.pg.execute("DELETE FROM pipeline.flow_raw WHERE loc = %s", (LOC,))
    v.sync()
    code = v.reconcile()
    v.check(
        "Deleted in Postgres, incremental sync: reported",
        (1, 1),
        (code, v.log.count("problem=only_in_snowflake")),
    )
    v.sync(full=True)
    v.check(
        "Full sync marks it deleted",
        ("succeeded: exported 69, inserted 0, updated 0, deleted 1", 0),
        (v.last_run(), v.reconcile()),
    )
    counts = "SELECT (SELECT COUNT(*) FROM FLOW_RAW_CURRENT), (SELECT COUNT(*) FROM FLOW_RAW)"
    v.check("Rows in the customer view, rows in the table", (69, 70), v.sf.query(counts)[0])
    v.scrape()  # brings the deleted row back
    v.sync()
    v.check("The row returns to Postgres: un-deleted", (70, 70), v.sf.query(counts)[0])
    v.check("Final reconcile", 0, v.reconcile())


PARTS: dict[str, Callable[[Verifier], None]] = {
    "changes": verify_changes,
    "procedure": verify_procedure,
    "crashes": verify_crashes,
    "reconciliation": verify_reconciliation,
    "deletes": verify_deletes,
}


def run_part(part: str) -> int:
    try:
        settings = Settings.from_env()
        snowflake = replace(SnowflakeSettings.from_env(), schema=f"PIPELINE_VERIFY_{part.upper()}")
    except ConfigError as exc:
        print(f"configuration error: {exc}")
        return 2
    database = f"criterion_verify_{part}"
    with load.connect(settings) as admin:
        found = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,))
        if not found.fetchone():
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    with tempfile.TemporaryDirectory() as tmp:
        settings = replace(settings, pg_db=database, data_dir=Path(tmp))
        try:
            v = Verifier(settings, snowflake)
        except SnowflakeError as exc:
            print(f"cannot connect to Snowflake: {exc}")
            return 2
        try:
            v.reset()
            PARTS[part](v)
        finally:
            v.pg.close()
            v.sf.close()
    return 1 if v.failed else 0


def main() -> int:
    if len(sys.argv) == 2:
        return run_part(sys.argv[1])
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    running = {
        part: subprocess.Popen(
            [sys.executable, __file__, part],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            encoding="utf-8",
        )
        for part in PARTS
    }
    bad = []
    print("| Result | Scenario | Observed |\n|---|---|---|")
    for part, process in running.items():
        output, _ = process.communicate()
        print(output, end="", flush=True)
        if process.returncode:
            bad.append(part)
    print(f"\nFAILED: {', '.join(bad)}" if bad else "\nAll checks passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
