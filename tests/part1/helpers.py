"""Shared helpers for the Part 1 tests.

Fixtures under tests/fixtures/ are real responses captured once from the live
sites by scripts/capture_fixtures.py (see tests/fixtures/README.md). Expected
values in the tests were read from those files by eye, not from the parser.
Edge cases are made in the test itself by changing one thing in a real
response, so each test shows exactly what was broken.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from criterion_pipeline.adapters.base import SiteSpec
from criterion_pipeline.model import (
    Cycle,
    Direction,
    FetchRequest,
    NormalizedRow,
    SourceRecord,
)
from criterion_pipeline.normalize import normalize

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

# Gas day of the captured Timely fixtures (tests/fixtures/capture.json).
FIXTURE_DAY = date(2026, 12, 19)
SCRAPED_AT = datetime(2026, 12, 21, 3, 7, 27, tzinfo=UTC)
FILE_NAME = "runs/test-run/raw/site/2026-12-19/1-TIM_receipt.json"


def fixture_bytes(relative: str) -> bytes:
    return (FIXTURES / relative).read_bytes()


def request(
    pipeline: str = "alatenn",
    gas_day: date = FIXTURE_DAY,
    cycle: Cycle = Cycle.TIM,
    direction: Direction = Direction.RECEIPT,
) -> FetchRequest:
    return FetchRequest(pipeline, gas_day, cycle, direction)


def alatenn_body(rows: list[dict[str, Any]], total: int | None = None) -> bytes:
    """A GetOpAvailPostings response holding `rows`."""
    payload = {
        "Data": rows,
        "Total": len(rows) if total is None else total,
        "AggregateResults": None,
        "Errors": None,
    }
    return json.dumps(payload).encode()


def alatenn_rows(name: str = "alatenn/timely_receipt.json") -> list[dict[str, Any]]:
    return json.loads(fixture_bytes(name))["Data"]


def normalize_all(
    records: list[SourceRecord], spec: SiteSpec, req: FetchRequest
) -> list[NormalizedRow]:
    return [normalize(record, spec, req, FILE_NAME, SCRAPED_AT) for record in records]
