"""The adapter contract. An adapter knows one site: how to fetch and how to parse.

It returns the site's rows under the site's own field names. It does not map to
flow_raw (normalize.py), judge the data (validate.py) or touch the database.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, ClassVar, Protocol, Self

from criterion_pipeline.config import Settings
from criterion_pipeline.model import Cycle, Direction, FetchRequest, RawResponse, SourceRecord


class AdapterError(Exception):
    """Base class for site problems."""


class SchemaDriftError(AdapterError):
    """The site no longer looks like what this adapter was written for."""


class BlockedError(AdapterError):
    """The site served a bot challenge or block page instead of data."""


class TruncatedError(AdapterError):
    """The response holds fewer rows than the site says exist."""


@dataclass(frozen=True)
class SiteSpec:
    """Everything the shared normalizer needs to know about a site, as data."""

    key: str  # short name used in paths, logs and PIPELINES
    raw_ext: str  # extension of the saved raw file
    cycle_codes: Mapping[Cycle, str]  # our cycle -> the code the site uses for it
    cycle_field: str  # site field holding the site's cycle code
    field_map: Mapping[str, str]  # flow_raw column -> site field
    # Site-format converters, keyed by flow_raw column (e.g. a date string -> date).
    # They raise ValueError on bad input; the normalizer turns that into a reject reason.
    converters: Mapping[str, Callable[[Any], Any]] = field(default_factory=dict)
    # Site field holding RPQ/DPQ. None: the site's rows carry no direction, so it
    # is taken from the request that produced the file.
    direction_field: str | None = None
    # True: loc_purp_desc is not published per row and is derived from the request.
    purpose_from_request: bool = False
    # Values the site prints once on its page instead of in each row, per requested
    # direction: flow_raw column -> value. The adapter's layout check must confirm
    # the page still says so, because the rows cannot.
    page_values: Mapping[Direction, Mapping[str, str]] = field(default_factory=dict)

    @property
    def required_fields(self) -> frozenset[str]:
        """Site fields that must be present in every response (layout check)."""
        fields = set(self.field_map.values()) | {self.cycle_field}
        if self.direction_field:
            fields.add(self.direction_field)
        return frozenset(fields)

    def cycle_for(self, site_code: str) -> Cycle | None:
        for cycle, code in self.cycle_codes.items():
            if code == site_code:
                return cycle
        return None


class Adapter(Protocol):
    """Implement this and add the class to REGISTRY to support a new pipeline."""

    spec: ClassVar[SiteSpec]

    def __init__(self, settings: Settings) -> None: ...

    def __enter__(self) -> Self:
        """Open the session or browser and check the site still matches `spec`."""
        ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    def fetch(self, request: FetchRequest) -> RawResponse:
        """Network only. Returns the body untouched."""
        ...

    def parse(self, body: bytes) -> list[SourceRecord]:
        """Pure. An empty list means the cycle is not posted."""
        ...
