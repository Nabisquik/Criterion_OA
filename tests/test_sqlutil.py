"""The SQL loader removes psql meta-commands and nothing else. No database needed."""

from tests.sqlutil import strip_psql_meta


def test_strips_only_meta_command_lines() -> None:
    text = "\\echo '== header'\n  \\pset null x\nSELECT 1;\n"

    assert strip_psql_meta(text) == "SELECT 1;\n"


def test_keeps_backslashes_inside_sql() -> None:
    line = "    WHERE t.val ~ '^\\s|\\s$'"

    assert strip_psql_meta(line) == line + "\n"


def test_keeps_comments_and_blank_lines() -> None:
    text = "-- comment\n\nSELECT 1;"

    assert strip_psql_meta(text) == text + "\n"
