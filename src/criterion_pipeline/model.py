"""Shared types passed between the pipeline stages. No I/O here."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum, IntEnum
from typing import Any


class Cycle(IntEnum):
    """Pipeline posting cycles in posting order. The value is flow_raw.cycle_id.

    The name is flow_raw.cycle_desc (the convention of the Part 2 sample).
    cycle_id 0 (Criterion Estimate) is not a pipeline posting and is never scraped.
    """

    TIM = 1
    EVE = 2
    ID1 = 3
    ID2 = 4
    ID3 = 5


class Direction(Enum):
    """Receipt or delivery. The value is flow_raw.loc_qti."""

    RECEIPT = "RPQ"
    DELIVERY = "DPQ"

    @property
    def label(self) -> str:
        return self.name.lower()

    @property
    def purpose_desc(self) -> str:
        return f"{self.name.capitalize()} Location"


@dataclass(frozen=True)
class FetchRequest:
    """One unit of work: a single raw file and a single load transaction."""

    pipeline: str
    gas_day: date
    cycle: Cycle
    direction: Direction


@dataclass(frozen=True)
class RawResponse:
    """A response body exactly as the site returned it."""

    request: FetchRequest
    body: bytes
    url: str
    status: int
    fetched_at: datetime  # timezone-aware UTC


@dataclass(frozen=True)
class SourceRecord:
    """One row as published by a site, keyed by the site's own field names."""

    fields: dict[str, Any]
    line_no: int  # 1-based position in the raw file's data rows
    parse_error: str | None = None  # row-level problem found while parsing


@dataclass
class NormalizedRow:
    """A source record mapped to flow_raw columns, plus any mapping errors."""

    values: dict[str, Any]
    errors: list[str]
    source: SourceRecord
    # Columns whose value was present but could not be mapped (already in `errors`).
    failed_columns: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Reject:
    """A row kept out of the table, with every reason it failed.

    counts_toward_limit is False when the only reason is a condition the site
    really posts (negative capacity, D-014), so it cannot fail the unit.
    """

    row: NormalizedRow
    reasons: tuple[str, ...]
    counts_toward_limit: bool = True


@dataclass(frozen=True)
class Flag:
    """A row that was loaded but breaks a soft quality rule."""

    row: NormalizedRow
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class LoadCounts:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0


class UnitStatus(Enum):
    LOADED = "loaded"
    NOT_AVAILABLE = "not_available"
    FAILED = "failed"


@dataclass
class UnitResult:
    """What happened to one FetchRequest. Written to the log and the manifest."""

    request: FetchRequest
    status: UnitStatus
    raw_file: str | None = None
    sha256: str | None = None
    url: str | None = None
    fetched_at: datetime | None = None
    rows_parsed: int = 0
    rejected: int = 0
    flagged: int = 0
    counts: LoadCounts = field(default_factory=LoadCounts)
    error: str | None = None
