"""Start the server over stdio: `uv run --env-file .env.mcp python -m mcp_server`."""

from __future__ import annotations

import sys
from functools import partial

from criterion_pipeline.config import ConfigError
from criterion_pipeline.log import setup_logging
from mcp_server.db import McpSettings, read_only
from mcp_server.server import build_server


def main() -> int:
    try:
        settings = McpSettings.from_env()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging("mcp", "INFO", log_file=None)
    build_server(partial(read_only, settings)).run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
