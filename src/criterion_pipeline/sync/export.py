"""Write rows to the gzip CSV that Snowflake loads (D-023).

The matching reader is FILE FORMAT FLOW_RAW_CSV in sql/part3/01_tables.sql.
"""

from __future__ import annotations

import csv
import gzip
import os
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any


def _field(value: Any) -> Any:  # noqa: ANN401 - any flow_raw value
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            raise ValueError(f"timestamp with a time zone in the export: {value!r}")
        return value.isoformat(sep=" ", timespec="microseconds")  # always 6 digits
    return value  # csv writes str(value); for a float that is the shortest exact text


def write_export(path: Path, sync_id: str, rows: Iterable[tuple[Any, ...]]) -> int:
    """Write `rows` (in SOURCE_COLUMNS order) and return how many there were.

    QUOTE_NOTNULL keeps NULL and '' apart: NULL is an empty unquoted field, and
    every other value is quoted, so '' is "".
    """
    count = 0
    tmp = path.with_name(path.name + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, quoting=csv.QUOTE_NOTNULL, lineterminator="\n")
        for count, row in enumerate(rows, start=1):
            writer.writerow([sync_id, count, *map(_field, row)])
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written export
    return count
