"""Shared fixtures: a connection to the throwaway test database.

Isolation model
  * Tests use a dedicated database, ``criterion_test``. It is created once if
    missing and never dropped. ``criterion`` and ``criterion_sample`` are never
    touched.
  * Each test gets its own connection and transaction. The real DDL
    (db/init/01_flow_raw.sql) is applied inside that transaction, the test
    inserts its rows and runs the SQL under test, and the transaction is
    always rolled back. Postgres DDL is transactional, so every test starts
    from a fresh, empty schema built from the production DDL, and nothing
    persists.

Credentials come only from environment variables (``make test`` exports them
from .env at runtime). Missing variables or an unreachable server fail the
run loudly; tests are never skipped silently. Passwords never appear in
messages.
"""

import os
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

from tests.sqlutil import DDL_PATH, KEY_DDL_PATH, TRACKING_DDL_PATH, load_sql

TEST_DB = "criterion_test"
REQUIRED_ENV = ("POSTGRES_USER", "POSTGRES_PASSWORD")


def _connect(dbname: str, *, autocommit: bool = False) -> psycopg.Connection:
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        pytest.fail(
            f"Missing environment variables {missing}. Run the tests with `make test`, "
            "which exports them from .env.",
            pytrace=False,
        )
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ["POSTGRES_USER"]
    try:
        return psycopg.connect(
            host=host,
            port=port,
            user=user,
            password=os.environ["POSTGRES_PASSWORD"],
            dbname=dbname,
            autocommit=autocommit,
            connect_timeout=5,
        )
    except psycopg.OperationalError as exc:
        pytest.fail(
            f"Cannot connect to Postgres database {dbname!r} at {host}:{port} as {user!r} "
            f"(is `make up` running?): {exc}",
            pytrace=False,
        )


@pytest.fixture(scope="session")
def test_dbname() -> str:
    """Create the test database once if it does not exist. Never dropped."""
    admin_db = os.environ.get("POSTGRES_DB", "postgres")
    with _connect(admin_db, autocommit=True) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)
        ).fetchone()
        if exists is None:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB)))
    return TEST_DB


@pytest.fixture
def db(test_dbname: str) -> Iterator[psycopg.Connection]:
    """A connection inside an open transaction with a fresh flow_raw schema.

    Always rolled back, whether the test passes, fails or errors.
    """
    conn = _connect(test_dbname)
    try:
        conn.execute(load_sql(DDL_PATH))
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def db_keyed(db: psycopg.Connection) -> psycopg.Connection:
    """`db` plus scripts 02 and 03: the schema the Part 1 load runs against.

    Part 2 tests use plain `db`, because they insert duplicate keys on purpose.
    """
    db.execute(load_sql(KEY_DDL_PATH))
    db.execute(load_sql(TRACKING_DDL_PATH))
    return db
