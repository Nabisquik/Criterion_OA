"""The read-only guarantee is the database role, so it is tested without the server's help.

The role script runs inside the test's rolled-back transaction, which is read-write. A
refused statement is therefore refused by the privileges, not by a read-only session.
"""

from __future__ import annotations

import os

import psycopg
import pytest
from psycopg import errors

from criterion_pipeline.config import ConfigError
from mcp_server import db as mcp_db
from mcp_server.db import ROLE, McpSettings, UnsafeRoleError, read_only, refuse_writer
from tests.sqlutil import REPO_ROOT, load_sql

ROLE_SQL = REPO_ROOT / "sql" / "part4" / "01_reader_role.sql"


@pytest.fixture
def as_reader(db_keyed: psycopg.Connection) -> psycopg.Connection:
    db_keyed.execute("CREATE TABLE pipeline.other_table (secret text)")
    db_keyed.execute(load_sql(ROLE_SQL))
    db_keyed.execute("SET LOCAL ROLE criterion_mcp")
    return db_keyed


def test_reader_can_select_flow_raw(as_reader: psycopg.Connection) -> None:
    assert as_reader.execute("SELECT count(*) FROM pipeline.flow_raw").fetchone() == (0,)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO pipeline.flow_raw (loc) VALUES ('1')",
        "UPDATE pipeline.flow_raw SET scheduled_quantity = 0",
        "DELETE FROM pipeline.flow_raw",
        "TRUNCATE pipeline.flow_raw",
        "DROP TABLE pipeline.flow_raw",
        "ALTER TABLE pipeline.flow_raw DISABLE TRIGGER ALL",
        "CREATE TABLE pipeline.mine (a int)",
        "SELECT * FROM pipeline.other_table",
        "SELECT rolpassword FROM pg_authid",
        "SELECT pg_read_file('/etc/passwd')",
        "COPY pipeline.flow_raw TO PROGRAM 'cat'",
        "CREATE ROLE another",
    ],
)
def test_reader_is_refused_everything_else(as_reader: psycopg.Connection, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege), as_reader.transaction():
        as_reader.execute(statement)


def test_script_removes_privileges_granted_by_hand(db_keyed: psycopg.Connection) -> None:
    db_keyed.execute(load_sql(ROLE_SQL))
    db_keyed.execute("GRANT INSERT, DELETE ON pipeline.flow_raw TO criterion_mcp")
    db_keyed.execute(load_sql(ROLE_SQL))
    db_keyed.execute("SET LOCAL ROLE criterion_mcp")
    refuse_writer(db_keyed)  # does not raise


def test_server_accepts_the_reader(as_reader: psycopg.Connection) -> None:
    refuse_writer(as_reader)


@pytest.mark.parametrize("privilege", ["INSERT", "UPDATE", "DELETE", "TRUNCATE"])
def test_server_refuses_a_login_that_can_write(
    db_keyed: psycopg.Connection, privilege: str
) -> None:
    db_keyed.execute(load_sql(ROLE_SQL))
    db_keyed.execute(f"GRANT {privilege} ON pipeline.flow_raw TO criterion_mcp")
    db_keyed.execute("SET LOCAL ROLE criterion_mcp")
    with pytest.raises(UnsafeRoleError):
        refuse_writer(db_keyed)


def test_server_refuses_the_admin_login(db_keyed: psycopg.Connection) -> None:
    with pytest.raises(UnsafeRoleError):
        refuse_writer(db_keyed)


def test_every_transaction_is_read_only(test_dbname: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second layer alone: with the role check off, even the admin login cannot write."""
    monkeypatch.setattr(mcp_db, "refuse_writer", lambda conn: None)
    admin = McpSettings(
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=test_dbname,
        user=os.environ["POSTGRES_USER"],
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
    )
    with pytest.raises(errors.ReadOnlySqlTransaction), read_only(admin) as conn:
        conn.execute("CREATE TABLE should_not_exist (a int)")


def test_settings_need_their_own_variables_and_hide_the_password() -> None:
    with pytest.raises(ConfigError, match="MCP_PG_PASSWORD"):
        McpSettings.from_env({"POSTGRES_USER": "admin", "POSTGRES_PASSWORD": "admin-secret"})
    settings = McpSettings.from_env({"MCP_PG_PASSWORD": "s3cret", "MCP_PG_DB": "criterion"})
    assert settings.user == ROLE
    assert "s3cret" not in repr(settings)
