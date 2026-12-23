"""Load repo SQL files so psycopg can execute them unchanged.

The SQL files are written for psql and may contain psql meta-commands
(\\echo, \\pset). psycopg sends SQL to the server, which does not understand
those, so the loader drops lines whose first non-blank character is a
backslash. Nothing else in the file is altered: the SQL under test is the SQL
that ships.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DDL_PATH = REPO_ROOT / "db" / "init" / "01_flow_raw.sql"
KEY_DDL_PATH = REPO_ROOT / "db" / "init" / "02_flow_raw_natural_key.sql"
TRACKING_DDL_PATH = REPO_ROOT / "db" / "init" / "03_flow_raw_change_tracking.sql"
PART2_DIR = REPO_ROOT / "sql" / "part2"


def strip_psql_meta(text: str) -> str:
    """Remove psql meta-command lines (first non-blank char is a backslash)."""
    kept = [line for line in text.splitlines() if not line.lstrip().startswith("\\")]
    return "\n".join(kept) + "\n"


def load_sql(path: Path) -> str:
    """Read a SQL file and strip psql meta-commands."""
    return strip_psql_meta(path.read_text(encoding="utf-8"))
