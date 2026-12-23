"""AlaTenn (Quorum posting): Capacity > Operationally Available.

The page's grid is empty in the HTML. Its script fills it from a JSON endpoint
(GetOpAvailPostings), sending the filter fields of the page's GetFilters()
function. This adapter calls that endpoint directly with plain HTTP (D-006).
Everything below was read from the live site on 2026-12-20.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import TracebackType
from typing import Any, ClassVar, Self

import requests

from criterion_pipeline.adapters.base import SchemaDriftError, SiteSpec, TruncatedError
from criterion_pipeline.config import Settings
from criterion_pipeline.fetch import Throttle, http_session
from criterion_pipeline.model import Cycle, Direction, FetchRequest, RawResponse, SourceRecord

BASE_URL = "https://web-prd.myquorumcloud.com/BBTPA1IPWS/OpAvailPosting"
PAGE_URL = f"{BASE_URL}?tspno=3"
DATA_URL = f"{BASE_URL}/GetOpAvailPostings?tspno=3"
CYCLES_URL = f"{BASE_URL}/GetCodeTable?codeTableId=52008"  # source of the Cycle dropdown
XHR = {"X-Requested-With": "XMLHttpRequest"}

# Largest observed result for one gas day + cycle + direction is 62 rows.
PAGE_SIZE = 1000

# LocPurpCode filter values, as published in the rows: M2 rows are all RPQ, MQ all DPQ.
LOC_PURP_CODE = {Direction.RECEIPT: "M2", Direction.DELIVERY: "MQ"}


def _iso(value: Any) -> datetime:  # noqa: ANN401
    """Parse the site's timestamps, e.g. '2026-12-21T09:00:00'."""
    if not isinstance(value, str):
        raise ValueError(f"not a timestamp: {value!r}")
    return datetime.fromisoformat(value)


def _iso_date(value: Any) -> date:  # noqa: ANN401
    return _iso(value).date()


def _iso_time(value: Any) -> str:  # noqa: ANN401
    return _iso(value).strftime("%H:%M:%S")


def _iso_hour(value: Any) -> str:  # noqa: ANN401
    """'2026-12-21T09:00:00' -> '9', the form eff_gas_day_time has in the Part 2 sample."""
    stamp = _iso(value)
    return str(stamp.hour) if stamp.minute == 0 else stamp.strftime("%H:%M")


SPEC = SiteSpec(
    key="alatenn",
    raw_ext="json",
    # The site numbers Intraday 3 as 6. There is no code 5.
    cycle_codes={Cycle.TIM: "1", Cycle.EVE: "2", Cycle.ID1: "3", Cycle.ID2: "4", Cycle.ID3: "6"},
    cycle_field="CycleId",
    direction_field="LocQtyTypeCode",
    field_map={
        "tsp": "TspDunsNo",
        "tsp_name": "TspNm",
        "eff_gas_day": "GasDay",
        "eff_gas_day_time": "EffDate",
        "end_eff_gas_day": "EffDateTo",
        "post_date": "PostDate",
        "post_time": "PostDate",
        "loc": "LocId",
        "loc_name": "LocNm",
        "loc_zone": "ZoneNm",
        "loc_purp_desc": "LocPurpDescr",
        "loc_qti_desc": "LocQtyTypeDescr",
        "meas_basis_desc": "MeasBasisDescr",
        "it_desc": "ItIndDescr",
        "design_capacity": "DesignCapQty",
        "operating_capacity": "OprCapQty",
        "scheduled_quantity": "TotalSchdQty",
        "operationally_available": "OprAvailCapQty",
    },
    converters={
        "eff_gas_day": _iso_date,
        "eff_gas_day_time": _iso_hour,
        "end_eff_gas_day": _iso_date,
        "post_date": _iso_date,
        "post_time": _iso_time,
    },
)


def check_cycle_table(body: bytes) -> None:
    """Fail if the site's cycle list is not the one this adapter was written for."""
    try:
        codes = {str(item["Q_CODE_"]) for item in json.loads(body)}
    except (ValueError, TypeError, KeyError) as exc:
        raise SchemaDriftError(f"AlaTenn cycle table is not the expected JSON: {exc!r}") from exc
    expected = set(SPEC.cycle_codes.values())
    if codes != expected:
        raise SchemaDriftError(
            f"AlaTenn cycle codes changed: site has {sorted(codes)}, expected {sorted(expected)}"
        )


def parse_postings(body: bytes) -> list[SourceRecord]:
    """Parse a GetOpAvailPostings response. An empty list means nothing is posted."""
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise SchemaDriftError(f"AlaTenn response is not JSON: {body[:80]!r}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("Data"), list):
        raise SchemaDriftError("AlaTenn response has no 'Data' list")
    if payload.get("Errors"):
        raise SchemaDriftError(f"AlaTenn returned errors: {payload['Errors']!r}")
    rows = payload["Data"]
    total = payload.get("Total")
    if total != len(rows):
        raise TruncatedError(f"AlaTenn says Total={total!r} but sent {len(rows)} rows")
    for index, row in enumerate(rows, start=1):
        missing = (
            SPEC.required_fields - row.keys() if isinstance(row, dict) else {"<not an object>"}
        )
        if missing:
            raise SchemaDriftError(f"AlaTenn row {index} lacks fields {sorted(missing)}")
    return [SourceRecord(fields=row, line_no=index) for index, row in enumerate(rows, start=1)]


class AlaTennAdapter:
    spec: ClassVar[SiteSpec] = SPEC

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._throttle = Throttle(settings.request_delay_s)
        self._session: requests.Session | None = None
        self.contract_body: bytes | None = None  # what the layout check looked at

    def __enter__(self) -> Self:
        self._session = http_session(self._settings.http_timeout_s, self._settings.max_retries)
        self._throttle.wait()
        self._session.get(PAGE_URL).raise_for_status()  # sets the session cookies
        self._throttle.wait()
        cycles = self._session.get(CYCLES_URL, headers=XHR)
        cycles.raise_for_status()
        self.contract_body = cycles.content
        check_cycle_table(cycles.content)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None

    def fetch(self, request: FetchRequest) -> RawResponse:
        if self._session is None:
            raise RuntimeError("AlaTennAdapter must be used as a context manager")
        form = {
            # Kendo grid paging fields, as the page sends them.
            "sort": "",
            "page": 1,
            "pageSize": PAGE_SIZE,
            "group": "",
            "filter": "",
            # GetFilters() fields. GasDay uses the page datepicker's M/d/yyyy format.
            "CycleId": SPEC.cycle_codes[request.cycle],
            "GasDay": f"{request.gas_day.month}/{request.gas_day.day}/{request.gas_day.year}",
            "LocId": "",
            "LocPurpCode": LOC_PURP_CODE[request.direction],
        }
        self._throttle.wait()
        response = self._session.post(DATA_URL, data=form, headers=XHR)
        response.raise_for_status()
        return RawResponse(
            request=request,
            body=response.content,
            url=DATA_URL,
            status=response.status_code,
            fetched_at=datetime.now(UTC),
        )

    def parse(self, body: bytes) -> list[SourceRecord]:
        return parse_postings(body)
