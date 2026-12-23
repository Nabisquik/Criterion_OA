"""The one shared mapping from a site's records to flow_raw columns.

Site differences live in each adapter's SiteSpec (data). The logic here is the
same for every pipeline. Problems are collected as error strings, never raised,
so one bad row cannot stop a file.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from criterion_pipeline.adapters.base import SiteSpec
from criterion_pipeline.model import Direction, FetchRequest, NormalizedRow, SourceRecord

# flow_raw columns this pipeline writes: column -> (python type, varchar length).
# Types and lengths are those of db/init/01_flow_raw.sql. Every other column
# stays NULL because neither site publishes it (CLAUDE.md: never fill with guesses).
COLUMNS: dict[str, tuple[type, int | None]] = {
    "tsp": (str, 15),
    "tsp_name": (str, 100),
    "cycle_id": (int, None),
    "cycle_desc": (str, 30),
    "eff_gas_day": (date, None),
    "eff_gas_day_time": (str, 15),
    "end_eff_gas_day": (date, None),
    "post_date": (date, None),
    "post_time": (str, 25),
    "loc": (str, 15),
    "loc_name": (str, 150),
    "loc_segment": (str, 25),
    "loc_zone": (str, 25),
    "loc_purp_desc": (str, 50),
    "loc_qti": (str, 10),
    "loc_qti_desc": (str, 75),
    "meas_basis_desc": (str, 75),
    "it_desc": (str, 75),
    "design_capacity": (float, None),
    "operating_capacity": (float, None),
    "scheduled_quantity": (float, None),
    "operationally_available": (float, None),
    "unsubscribed_capacity": (float, None),
    "bidirectional": (str, 25),
    "scrape_date": (datetime, None),
    "file_name": (str, 255),
}

NATURAL_KEY = ("tsp", "loc", "loc_qti", "eff_gas_day", "cycle_id")  # D-002
_DIRECTIONS = {d.value for d in Direction}


def _blank(value: Any) -> bool:  # noqa: ANN401
    return value is None or (isinstance(value, str) and not value.strip())


def _coerce(column: str, value: Any) -> Any:  # noqa: ANN401 - values come from JSON or text
    """Convert a non-blank value to the column's type, or raise ValueError."""
    kind, max_len = COLUMNS[column]
    if kind is float:
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            raise ValueError(f"not a number: {value!r}")
        try:
            number = float(value)
        except ValueError:
            raise ValueError(f"not a number: {value!r}") from None
        if not math.isfinite(number):
            raise ValueError(f"not a finite number: {value!r}")
        return number
    if kind is date:
        if isinstance(value, datetime) or not isinstance(value, date):
            raise ValueError(f"not a date: {value!r}")
        return value
    if kind is str:
        text = str(value).strip()
        if max_len is not None and len(text) > max_len:
            raise ValueError(f"longer than {max_len} characters: {text!r}")
        return text
    raise ValueError(f"unsupported type for {column}")  # pragma: no cover


def normalize(
    record: SourceRecord,
    spec: SiteSpec,
    request: FetchRequest,
    file_name: str,
    scraped_at: datetime,
) -> NormalizedRow:
    """Map one source record to flow_raw columns."""
    fields = record.fields
    values: dict[str, Any] = dict.fromkeys(COLUMNS)
    errors: list[str] = []
    failed: set[str] = set()
    if record.parse_error:
        errors.append(record.parse_error)

    for column, site_field in spec.field_map.items():
        raw = fields.get(site_field)
        if _blank(raw):
            continue
        try:
            converter = spec.converters.get(column)
            values[column] = _coerce(column, converter(raw) if converter else raw)
        except ValueError as exc:
            errors.append(f"{column} ({site_field}): {exc}")
            failed.add(column)

    site_cycle = fields.get(spec.cycle_field)
    cycle = None if _blank(site_cycle) else spec.cycle_for(str(site_cycle).strip())
    if cycle is None:
        errors.append(f"unknown cycle code ({spec.cycle_field}): {site_cycle!r}")
        failed.add("cycle_id")
    else:
        values["cycle_id"] = cycle.value
        values["cycle_desc"] = cycle.name

    if spec.direction_field is None:
        values["loc_qti"] = request.direction.value
    else:
        code = fields.get(spec.direction_field)
        if isinstance(code, str) and code.strip() in _DIRECTIONS:
            values["loc_qti"] = code.strip()
        else:
            errors.append(f"unknown direction ({spec.direction_field}): {code!r}")
            failed.add("loc_qti")
    if spec.purpose_from_request:
        values["loc_purp_desc"] = request.direction.purpose_desc
    values.update(spec.page_values.get(request.direction, {}))

    # flow_raw.scrape_date is `timestamp` (no zone): store UTC wall time.
    values["scrape_date"] = scraped_at.replace(tzinfo=None)
    values["file_name"] = file_name
    return NormalizedRow(values=values, errors=errors, source=record, failed_columns=failed)
