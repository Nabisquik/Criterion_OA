"""The Snowflake side of the sync. Each method is one step and is safe to repeat.

Values are bound as parameters. PUT, COPY and REMOVE cannot bind a stage path, so the
sync id is the one value placed in SQL text, after a check against a strict pattern.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Self

import snowflake.connector
from snowflake.connector.errors import Error as SnowflakeError

from criterion_pipeline.config import SnowflakeSettings
from criterion_pipeline.sync.columns import EXPORT_COLUMNS, SOURCE_COLUMNS

SQL_DIR = Path(__file__).resolve().parents[3] / "sql" / "part3"
TABLE = "FLOW_RAW"
_SYNC_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{4}")

__all__ = ["MergeResult", "SnowflakeError", "Warehouse"]


@dataclass(frozen=True)
class MergeResult:
    """What MERGE_FLOW_RAW returned."""

    status: str  # merged, or already_applied when this sync id was merged before
    staged: int
    duplicates: int
    inserted: int
    updated: int
    deleted: int
    unchanged: int
    stale_skipped: int


def _checked(sync_id: str) -> str:
    if not _SYNC_ID.fullmatch(sync_id):
        raise ValueError(f"not a sync id: {sync_id!r}")
    return sync_id


def _text(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat(sep=" ", timespec="microseconds")


class Warehouse:
    def __init__(self, conn: Any) -> None:  # noqa: ANN401 - a Snowflake connection
        self._conn = conn

    @classmethod
    def open(cls, settings: SnowflakeSettings, sync_id: str) -> Self:
        conn = snowflake.connector.connect(
            account=settings.account,
            user=settings.user,
            private_key=settings.private_key,
            role=settings.role,
            warehouse=settings.warehouse,
            database=settings.database,
            schema=settings.schema,
            login_timeout=30,
            enable_server_session_keep_alive_auto_detection=False,  # always log out on close
            paramstyle="qmark",  # bound by the server, never pasted into the SQL
            # QUERY_TAG finds every statement of a run in Snowflake's query history.
            session_parameters={"QUERY_TAG": f"criterion_sync:{sync_id}", "TIMEZONE": "UTC"},
        )
        return cls(conn)

    def close(self) -> None:
        self._conn.close()

    def query(self, statement: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._conn.cursor() as cur:
            cur.execute(statement, params or None)
            return cur.fetchall()

    def run_file(self, path: Path) -> None:
        """Run every statement of a SQL file, in order. Stops at the first error."""
        self._conn.execute_string(path.read_text(encoding="utf-8"), return_cursors=False)

    def create_schema(self, schema: str) -> None:
        """Create and use the schema. Connecting works before it exists; queries do not."""
        self.query("CREATE SCHEMA IF NOT EXISTS IDENTIFIER(?)", (schema,))
        self.query("USE SCHEMA IDENTIFIER(?)", (schema,))

    def deploy(self) -> None:
        """Create the tables, stage, view and procedure in the current schema."""
        for name in ("01_tables.sql", "02_merge_procedure.sql"):
            self.run_file(SQL_DIR / name)

    def watermark(self) -> datetime | None:
        rows = self.query("SELECT WATERMARK FROM SYNC_STATE WHERE TABLE_NAME = ?", (TABLE,))
        if len(rows) != 1:
            raise RuntimeError(f"SYNC_STATE has {len(rows)} rows for {TABLE}, expected 1")
        return rows[0][0]

    def put(self, path: Path, sync_id: str) -> str:
        """Upload the export to this run's own stage folder. Returns UPLOADED or SKIPPED."""
        local = path.resolve().as_posix().replace("'", "\\'")
        rows = self.query(
            f"PUT 'file://{local}' @SYNC_STAGE/{_checked(sync_id)}/ "
            "SOURCE_COMPRESSION = GZIP AUTO_COMPRESS = FALSE OVERWRITE = FALSE"
        )
        status = str(rows[0][6])
        if status not in ("UPLOADED", "SKIPPED"):
            raise RuntimeError(f"PUT returned status {status}")
        return status

    def copy(self, sync_id: str) -> int:
        """Load the run's file into staging. Returns how many rows the run has there.

        Snowflake remembers loaded files, so a second COPY of the same file loads nothing.
        """
        columns = ", ".join(c.upper() for c in EXPORT_COLUMNS)
        self.query(
            f"COPY INTO FLOW_RAW_STAGING ({columns}) FROM @SYNC_STAGE/{_checked(sync_id)}/ "
            "FILE_FORMAT = (FORMAT_NAME = 'FLOW_RAW_CSV') ON_ERROR = ABORT_STATEMENT"
        )
        rows = self.query("SELECT COUNT(*) FROM FLOW_RAW_STAGING WHERE SYNC_ID = ?", (sync_id,))
        return int(rows[0][0])

    def merge(
        self,
        sync_id: str,
        expected_watermark: datetime | None,
        new_watermark: datetime,
        expected_rows: int,
        mode: str,
    ) -> MergeResult:
        rows = self.query(
            "CALL MERGE_FLOW_RAW(?, ?::TIMESTAMP_NTZ, ?::TIMESTAMP_NTZ, ?, ?)",
            (sync_id, _text(expected_watermark), _text(new_watermark), expected_rows, mode),
        )
        result = json.loads(rows[0][0])
        return MergeResult(**{f.name: result[f.name] for f in fields(MergeResult)})

    def remove_staged_file(self, sync_id: str) -> None:
        self.query(f"REMOVE @SYNC_STAGE/{_checked(sync_id)}/")

    def record_failure(
        self,
        sync_id: str,
        mode: str,
        low: datetime | None,
        high: datetime | None,
        rows_exported: int | None,
        step: str,
        error: str,
    ) -> None:
        """Add a `failed` row, unless the merge did commit and only its reply was lost."""
        self.query(
            "INSERT INTO SYNC_RUNS (SYNC_ID, MODE, STATUS, WINDOW_LOW, WINDOW_HIGH, "
            "ROWS_EXPORTED, FAILED_STEP, ERROR, FINISHED_AT) "
            "SELECT ?, ?, 'failed', ?::TIMESTAMP_NTZ, ?::TIMESTAMP_NTZ, ?, ?, ?, SYSDATE() "
            "WHERE NOT EXISTS (SELECT 1 FROM SYNC_RUNS WHERE SYNC_ID = ?)",
            (sync_id, mode, _text(low), _text(high), rows_exported, step, error[:2000], sync_id),
        )

    def production(self) -> tuple[datetime | None, list[tuple[Any, ...]]]:
        """The watermark and every live row (SOURCE_COLUMNS), from one statement.

        One statement sees one state of the database, so a sync that commits meanwhile
        cannot make the rows and the watermark disagree. With no rows, the watermark
        read just before is used: at worst it is older, which only means "pending".
        """
        before = self.watermark()
        columns = ", ".join(f"f.{c.upper()}" for c in SOURCE_COLUMNS)
        rows = self.query(
            "SELECT (SELECT MAX(WATERMARK) FROM SYNC_STATE WHERE TABLE_NAME = ?), "
            f"{columns} FROM FLOW_RAW f WHERE NOT f.IS_DELETED",
            (TABLE,),
        )
        return (rows[0][0] if rows else before), [row[1:] for row in rows]
