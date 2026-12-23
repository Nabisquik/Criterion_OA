"""The server's only way into Postgres: one short, read-only transaction per tool call.

The read-only guarantee is the role's privileges (sql/part4/01_reader_role.sql). This
module adds two things: every transaction is opened READ ONLY, and a login that could
write is refused, so pointing the server at the admin user by mistake does not work.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

import psycopg

from criterion_pipeline.config import ConfigError

ROLE = "criterion_mcp"


class UnsafeRoleError(Exception):
    """The configured login could change data."""


@dataclass(frozen=True)
class McpSettings:
    """Own variables (MCP_PG_*), so this process never needs the admin password."""

    password: str = field(repr=False)
    dbname: str
    user: str = ROLE
    host: str = "127.0.0.1"
    port: int = 5432

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> McpSettings:
        env = os.environ if env is None else env
        missing = [name for name in ("MCP_PG_PASSWORD", "MCP_PG_DB") if not env.get(name)]
        if missing:
            raise ConfigError(
                f"Missing environment variables {missing}. Run `make mcp-setup`, and start the "
                "server with `uv run --env-file .env.mcp python -m mcp_server`."
            )
        try:
            port = int(env.get("MCP_PG_PORT", "5432"))
        except ValueError as exc:
            raise ConfigError("MCP_PG_PORT must be a number") from exc
        return cls(
            password=env["MCP_PG_PASSWORD"],
            dbname=env["MCP_PG_DB"],
            user=env.get("MCP_PG_USER", ROLE),
            host=env.get("MCP_PG_HOST", "127.0.0.1"),
            port=port,
        )


def refuse_writer(conn: psycopg.Connection) -> None:
    """Raise if the current user is a superuser or holds any write privilege on flow_raw."""
    row = conn.execute(
        "SELECT r.rolsuper OR has_table_privilege(current_user, 'pipeline.flow_raw', "
        "'INSERT, UPDATE, DELETE, TRUNCATE') FROM pg_roles r WHERE r.rolname = current_user"
    ).fetchone()
    if row is None or row[0]:
        raise UnsafeRoleError(
            "the database login of the MCP server can write to flow_raw; use the role created "
            "by `make mcp-setup`"
        )


@contextmanager
def read_only(settings: McpSettings) -> Iterator[psycopg.Connection]:
    """A new connection in one READ ONLY transaction: every query sees the same snapshot.

    Connecting per call costs milliseconds locally, and the server keeps working after
    Postgres restarts.
    """
    with psycopg.connect(
        host=settings.host,
        port=settings.port,
        user=settings.user,
        password=settings.password,
        dbname=settings.dbname,
        connect_timeout=5,
        application_name="criterion_mcp",
    ) as conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        refuse_writer(conn)
        yield conn
