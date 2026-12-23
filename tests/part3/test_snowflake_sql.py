"""sql/part3 spells out the columns; these tests stop them drifting from columns.py.

They read text only. What the SQL does is proved on a real account by `make verify-sync`.
"""

from __future__ import annotations

import re

from criterion_pipeline.sync.columns import (
    BOOKKEEPING,
    EXPORT_COLUMNS,
    KEY_COLUMNS,
    SOURCE_COLUMNS,
    VALUE_COLUMNS,
)
from criterion_pipeline.sync.warehouse import SQL_DIR

TABLES = (SQL_DIR / "01_tables.sql").read_text(encoding="utf-8")
PROCEDURE = (SQL_DIR / "02_merge_procedure.sql").read_text(encoding="utf-8")
MERGE = PROCEDURE.split("MERGE INTO FLOW_RAW t")[1].split(";")[0]


def table_columns(create: str) -> list[str]:
    body = TABLES.split(create)[1].split(";")[0]
    return [name.lower() for name in re.findall(r"^    ([A-Z_]+) ", body, re.MULTILINE)]


def test_tables_have_every_column_in_order() -> None:
    production = table_columns("CREATE TABLE IF NOT EXISTS FLOW_RAW (")
    assert production == [*SOURCE_COLUMNS, "is_deleted", "deleted_at"]
    staging = table_columns("CREATE TRANSIENT TABLE IF NOT EXISTS FLOW_RAW_STAGING (")
    assert staging == list(EXPORT_COLUMNS)


def test_the_customer_view_has_every_column() -> None:
    view = TABLES.split("CREATE OR REPLACE VIEW FLOW_RAW_CURRENT")[1].split("FROM FLOW_RAW")[0]
    assert re.findall(r"^    ([A-Z_]+),?$", view, re.MULTILINE) == [
        c.upper() for c in SOURCE_COLUMNS
    ]


def test_the_merge_compares_exactly_the_value_columns() -> None:
    compared = re.findall(r"OR s\.(\w+) IS DISTINCT FROM t\.(\w+)", MERGE)
    assert compared == [(c.upper(), c.upper()) for c in VALUE_COLUMNS]


def test_the_merge_updates_every_column_that_is_not_in_the_key() -> None:
    updated = re.findall(r"^        (\w+) = s\.(\w+),$", MERGE, re.MULTILINE)
    assert all(target == origin for target, origin in updated)
    expected = {*VALUE_COLUMNS, *BOOKKEEPING, "updated_at"}
    assert sorted(target.lower() for target, _ in updated) == sorted(expected)


def test_the_merge_inserts_every_column_in_the_same_order() -> None:
    targets, values = MERGE.split("THEN INSERT (")[1].split(") VALUES (")
    expected = [c.upper() for c in SOURCE_COLUMNS]
    assert re.findall(r"\b([A-Z_]+)\b", targets) == expected
    assert re.findall(r"s\.([A-Z_]+)", values) == expected


def test_the_merge_matches_on_the_whole_key() -> None:
    on = MERGE.split(") s\n")[1].split("WHEN MATCHED")[0]
    matched = re.findall(r"t\.(\w+) IS NOT DISTINCT FROM s\.(\w+)", on)
    assert matched == [(c.upper(), c.upper()) for c in KEY_COLUMNS]
