"""The export file keeps every value exact (D-023). Expected text is written by hand."""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from criterion_pipeline.sync.export import write_export


def written(tmp_path: Path, *rows: tuple) -> str:
    path = tmp_path / "x.csv.gz"
    assert write_export(path, "S1", rows) == len(rows)
    return gzip.decompress(path.read_bytes()).decode("utf-8")


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, ""),  # NULL: empty and unquoted
        ("", '""'),  # empty string: quoted
        (" padded ", '" padded "'),
        ('6" MAIN, NORTH', '"6"" MAIN, NORTH"'),
        ("back\\slash \\N", '"back\\slash \\N"'),
        ("two\nlines", '"two\nlines"'),
        ("Peña", '"Peña"'),
        (0.1 + 0.2, '"0.30000000000000004"'),
        (65000.0, '"65000.0"'),
        (Decimal("0.50"), '"0.50"'),
        (9223372036854775807, '"9223372036854775807"'),
        (date(2026, 12, 19), '"2026-12-19"'),
        (datetime(2026, 12, 21, 3, 7, 27), '"2026-12-21 03:07:27.000000"'),
        (datetime(2026, 12, 21, 3, 7, 27, 42), '"2026-12-21 03:07:27.000042"'),
        (
            UUID("00000000-0000-0000-0000-000000000001"),
            '"00000000-0000-0000-0000-000000000001"',
        ),
    ],
)
def test_values_are_written_exactly(tmp_path: Path, value: object, text: str) -> None:
    assert written(tmp_path, (value, "end")) == f'"S1","1",{text},"end"\n'


def test_rows_are_numbered(tmp_path: Path) -> None:
    assert written(tmp_path, ("a",), ("b",)) == '"S1","1","a"\n"S1","2","b"\n'


def test_a_zoned_timestamp_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="time zone"):
        written(tmp_path, (datetime(2026, 12, 21, tzinfo=UTC),))
