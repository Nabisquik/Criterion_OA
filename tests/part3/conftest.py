"""A committed test database for the sync.

The sync's guarantees are about commits and concurrent connections, which the
rolled-back transaction of the shared `db` fixture cannot show. These tests use their
own throwaway database, `criterion_sync_test`, and rebuild the `pipeline` schema in it
for every test. The name is fixed here, so no other database can be affected.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from criterion_pipeline.config import Settings
from tests.conftest import _connect
from tests.sqlutil import DDL_PATH, KEY_DDL_PATH, TRACKING_DDL_PATH, load_sql

SYNC_DB = "criterion_sync_test"

Connect = Callable[[], psycopg.Connection]


@pytest.fixture(scope="session")
def sync_dbname() -> str:
    with _connect(os.environ.get("POSTGRES_DB", "postgres"), autocommit=True) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (SYNC_DB,)
        ).fetchone()
        if exists is None:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(SYNC_DB)))
    return SYNC_DB


@pytest.fixture
def connect(sync_dbname: str) -> Iterator[Connect]:
    """Opens autocommit connections to a freshly rebuilt schema; closes them after the test."""
    opened: list[psycopg.Connection] = []

    def open_one() -> psycopg.Connection:
        opened.append(_connect(sync_dbname, autocommit=True))
        return opened[-1]

    conn = open_one()
    conn.execute("DROP SCHEMA IF EXISTS pipeline CASCADE")
    for path in (DDL_PATH, KEY_DDL_PATH, TRACKING_DDL_PATH):
        conn.execute(load_sql(path))
    yield open_one
    for conn in opened:
        conn.close()


@pytest.fixture
def pg(connect: Connect) -> psycopg.Connection:
    return connect()


@pytest.fixture
def settings(sync_dbname: str, tmp_path: Path) -> Settings:
    return Settings(
        pg_user=os.environ["POSTGRES_USER"],
        pg_password=os.environ["POSTGRES_PASSWORD"],
        pg_db=sync_dbname,
        pg_host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        pg_port=int(os.environ.get("POSTGRES_PORT", "5432")),
        data_dir=tmp_path,
    )
