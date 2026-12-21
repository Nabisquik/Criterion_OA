"""Idempotent load into pipeline.flow_raw (D-002, D-003).

One row per natural key. Loading the same data again writes nothing; a changed
re-post updates the existing row in place and keeps its flow_uuid.
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg import sql

from criterion_pipeline.config import Settings
from criterion_pipeline.model import LoadCounts
from criterion_pipeline.normalize import COLUMNS, NATURAL_KEY

CONSTRAINT = "uq_flow_raw_natural_key"  # db/init/02_flow_raw_natural_key.sql
BOOKKEEPING = ("scrape_date", "file_name")  # change every run; never a reason to update
VALUE_COLUMNS = tuple(c for c in COLUMNS if c not in NATURAL_KEY and c not in BOOKKEEPING)


class NotReadyError(Exception):
    """The database is reachable but not prepared for the pipeline."""


def connect(settings: Settings) -> psycopg.Connection:
    """Connect in autocommit mode; each unit opens its own explicit transaction."""
    return psycopg.connect(
        host=settings.pg_host,
        port=settings.pg_port,
        user=settings.pg_user,
        password=settings.pg_password,
        dbname=settings.pg_db,
        connect_timeout=10,
        application_name="criterion_pipeline",
        autocommit=True,
    )


def check_ready(conn: psycopg.Connection) -> None:
    """Fail early if the natural-key constraint is missing (run `make migrate`)."""
    found = conn.execute(
        "SELECT 1 FROM pg_constraint WHERE conname = %s AND conrelid = to_regclass(%s)",
        (CONSTRAINT, "pipeline.flow_raw"),
    ).fetchone()
    if found is None:
        raise NotReadyError(
            f"Constraint {CONSTRAINT} is missing on pipeline.flow_raw. Run `make migrate`."
        )


def _upsert_statement() -> sql.Composed:
    """Build the upsert. Only fixed column names are composed in; values are parameters."""
    columns = tuple(COLUMNS)
    updated = VALUE_COLUMNS + BOOKKEEPING
    return sql.SQL(
        "INSERT INTO pipeline.flow_raw AS t ({columns}) VALUES ({values}) "
        "ON CONFLICT ON CONSTRAINT {constraint} DO UPDATE SET {assignments}, load_date = now() "
        "WHERE ({current}) IS DISTINCT FROM ({incoming}) "
        "RETURNING (t.xmax = 0) AS inserted"
    ).format(
        columns=sql.SQL(", ").join(map(sql.Identifier, columns)),
        values=sql.SQL(", ").join(map(sql.Placeholder, columns)),
        constraint=sql.Identifier(CONSTRAINT),
        assignments=sql.SQL(", ").join(
            sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in updated
        ),
        current=sql.SQL(", ").join(sql.Identifier("t", c) for c in VALUE_COLUMNS),
        incoming=sql.SQL(", ").join(sql.Identifier("excluded", c) for c in VALUE_COLUMNS),
    )


def upsert(conn: psycopg.Connection, rows: list[dict[str, Any]]) -> LoadCounts:
    """Load rows in one transaction. Returns how many were inserted, updated, unchanged."""
    if not rows:
        return LoadCounts()
    inserted = updated = 0
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(_upsert_statement(), rows, returning=True)
        # One result set per row. It is empty when the row already existed with
        # the same values (the WHERE clause skipped the update).
        while True:
            outcome = cur.fetchone()
            if outcome is not None:
                if outcome[0]:
                    inserted += 1
                else:
                    updated += 1
            if not cur.nextset():
                break
    return LoadCounts(inserted=inserted, updated=updated, unchanged=len(rows) - inserted - updated)
