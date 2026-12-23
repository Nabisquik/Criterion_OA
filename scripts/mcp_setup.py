"""Create the MCP server's read-only Postgres role and its login file, .env.mcp.

Run through `make mcp-setup`. The password is generated here, stored only in .env.mcp
(git-ignored) and never printed; Postgres receives its SCRAM hash, not the password.
Running it again resets the privileges and changes the password, so restart the MCP
client afterwards.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from criterion_pipeline import load
from criterion_pipeline.config import ConfigError, Settings
from mcp_server.db import ROLE, McpSettings, read_only

REPO = Path(__file__).resolve().parents[1]
ROLE_SQL = REPO / "sql" / "part4" / "01_reader_role.sql"
ENV_FILE = REPO / ".env.mcp"


def main() -> int:
    try:
        admin = Settings.from_env()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    password = secrets.token_urlsafe(32)
    reader = McpSettings(
        password=password, dbname=admin.pg_db, host=admin.pg_host, port=admin.pg_port
    )
    try:
        with load.connect(admin) as conn, conn.transaction():
            conn.execute(ROLE_SQL.read_text(encoding="utf-8"))
            hashed = conn.pgconn.encrypt_password(
                password.encode(), ROLE.encode(), b"scram-sha-256"
            ).decode()
            conn.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(ROLE), sql.Literal(hashed)
                )
            )
        with read_only(reader) as conn:
            row = conn.execute("SELECT count(*) FROM pipeline.flow_raw").fetchone()
    except psycopg.Error as exc:
        print(f"mcp-setup failed: {exc}", file=sys.stderr)
        return 1

    lines = [
        "# Written by `make mcp-setup`. Login of the read-only MCP role. Never commit it.",
        f"MCP_PG_HOST={reader.host}",
        f"MCP_PG_PORT={reader.port}",
        f"MCP_PG_DB={reader.dbname}",
        f"MCP_PG_USER={reader.user}",
        f"MCP_PG_PASSWORD={password}",
    ]
    descriptor = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
        file.write("\n".join(lines) + "\n")
    print(f"Role {ROLE} is ready: read-only, sees {row[0] if row else 0} rows of flow_raw.")
    print(f"Its login is in {ENV_FILE.name}. Restart any MCP client that is already running.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
