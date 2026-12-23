"""Tallgrass Interstate Gas Transmission: Capacity > Operationally Available > Point Capacity.

The site sits behind an Incapsula JavaScript challenge, so plain HTTP is blocked
and a real browser is needed to get in. The page is ASP.NET WebForms: there is
no JSON endpoint, the grid is rendered by a form postback. The same form has a
Download button that returns the grid as a tab-separated file with named
columns. This adapter passes the challenge once, then sends that Download
postback for each gas day, cycle and direction from inside the page (D-006).
It never clicks through the UI and never parses the rendered grid.
Everything below was read from the live site on 2026-12-20.
"""

from __future__ import annotations

import base64
import csv
import io
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from types import TracebackType
from typing import Any, ClassVar, Self

from criterion_pipeline.adapters.base import BlockedError, SchemaDriftError, SiteSpec
from criterion_pipeline.config import Settings
from criterion_pipeline.fetch import Throttle, browser_page
from criterion_pipeline.model import Cycle, Direction, FetchRequest, RawResponse, SourceRecord

PAGE_URL = "https://pipeline.tallgrassenergylp.com/Pages/Point.aspx?pipeline=302&type=OA"
DOWNLOAD_BUTTON = "#mainContent_btnDownload"
NAVIGATION_TIMEOUT_MS = 60_000
FORM_TIMEOUT_MS = 20_000

# Form field names and values, as they appear in the page's HTML.
CYCLE_SELECT = "ctl00$mainContent$ddlCycle"
LOCATION_RADIO = "ctl00$mainContent$location"
LOCATION_VALUE = {Direction.RECEIPT: "rbReceipt", Direction.DELIVERY: "rbDelivery"}
# Option 0 of the cycle dropdown is "Best Available": it returns whichever cycle
# is latest, under that cycle's own id. It is not a cycle and is never requested.
BEST_AVAILABLE = "0"

# Text printed once on the page, by element id, exactly as published. The file does
# not repeat it, so SPEC.page_values relies on it and check_form confirms it (D-007).
PAGE_LABELS = {
    "mainContent_lblMeasBas": "Meas Basis Desc: Million BTU's (displayed as Dth)",
    "mainContent_rbReceipt": "Receipt/Receipt Location/Receipt point(s) quantity",
    "mainContent_rbDelivery": "Delivery/Delivery Location/Delivery point(s) quantity",
}
MEAS_BASIS = "MMBtu"  # million BTU, in AlaTenn's spelling so the two can be compared

HEADER_PREFIX = "TSP_NO\t"  # first bytes of every Download response


def _gas_day(value: Any) -> date:  # noqa: ANN401
    """'12/19/2026 12:00:00 AM' -> date."""
    return datetime.strptime(str(value).strip(), "%m/%d/%Y %I:%M:%S %p").date()


def _post_date(value: Any) -> date:  # noqa: ANN401
    """'12/18/2026' -> date."""
    return datetime.strptime(str(value).strip(), "%m/%d/%Y").date()


# NAESB's code table for the IT indicator (D-007). AlaTenn publishes the same words.
IT_DESC = {"Y": "Yes", "N": "No"}


def _it_desc(value: Any) -> str:  # noqa: ANN401
    """'Y' -> 'Yes', 'N' -> 'No'. Any other code has no known meaning."""
    code = str(value).strip()
    if code not in IT_DESC:
        raise ValueError(f"unknown IT indicator: {value!r}")
    return IT_DESC[code]


SPEC = SiteSpec(
    key="tallgrass",
    raw_ext="tsv",
    # Same numbering as AlaTenn: Intra-Day 3 is 6 and there is no 5.
    cycle_codes={Cycle.TIM: "1", Cycle.EVE: "2", Cycle.ID1: "3", Cycle.ID2: "4", Cycle.ID3: "6"},
    cycle_field="CYCLE_ID",
    direction_field=None,  # the file has no direction column: it comes from the request
    purpose_from_request=True,
    page_values={
        Direction.RECEIPT: {
            "meas_basis_desc": MEAS_BASIS,
            "loc_qti_desc": "Receipt point(s) quantity",
        },
        Direction.DELIVERY: {
            "meas_basis_desc": MEAS_BASIS,
            "loc_qti_desc": "Delivery point(s) quantity",
        },
    },
    field_map={
        "tsp": "TSP_DUNS_NO",
        "tsp_name": "TSP_NM",
        "eff_gas_day": "GAS_DAY",
        "post_date": "POST_DT",
        "post_time": "POST_TM",
        "loc": "LOC_ID",
        "loc_name": "LOC_NM",
        # The site's grid shows LOC_GRP_ID under the heading "Loc Segment" (D-007).
        "loc_segment": "LOC_GRP_ID",
        # The site's grid shows CAP_QTY under the heading "Design Capacity" (D-007).
        "design_capacity": "CAP_QTY",
        "operating_capacity": "OP_CAP_QTY",
        # NET_SCHD_QTY, not SCHD_QTY: the site's own OPER_AVAIL_CAP_QTY equals
        # OP_CAP_QTY - NET_SCHD_QTY on every row checked (D-015).
        "scheduled_quantity": "NET_SCHD_QTY",
        "operationally_available": "OPER_AVAIL_CAP_QTY",
        "unsubscribed_capacity": "UNSUB_QTY",
        "bidirectional": "BI_DI",
        "it_desc": "IT_IND",
    },
    converters={"eff_gas_day": _gas_day, "post_date": _post_date, "it_desc": _it_desc},
)


class _FormReader(HTMLParser):
    """Collects the cycle options, location radio values, ids and labels from the page."""

    def __init__(self) -> None:
        super().__init__()
        self.cycle_codes: set[str] = set()
        self.locations: set[str] = set()
        self.ids: set[str] = set()
        self.labels: dict[str, str] = {}  # element id -> its text, for PAGE_LABELS
        self._in_cycle_select = False
        self._label: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if attr.get("id"):
            self.ids.add(str(attr["id"]))
        if tag in ("span", "label"):
            # A <label> names the element it describes in `for`.
            target = attr.get("for") if tag == "label" else attr.get("id")
            self._label = target if target in PAGE_LABELS else None
        if tag == "select":
            self._in_cycle_select = attr.get("name") == CYCLE_SELECT
        elif tag == "option" and self._in_cycle_select and attr.get("value") is not None:
            self.cycle_codes.add(str(attr["value"]))
        elif tag == "input" and attr.get("type") == "radio" and attr.get("name") == LOCATION_RADIO:
            self.locations.add(str(attr.get("value")))

    def handle_data(self, data: str) -> None:
        if self._label is not None:
            self.labels[self._label] = self.labels.get(self._label, "") + data

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self._in_cycle_select = False
        elif tag in ("span", "label"):
            self._label = None


def check_form(html: str) -> None:
    """Fail if the page's form is not the one this adapter was written for."""
    form = _FormReader()
    form.feed(html)
    if DOWNLOAD_BUTTON.lstrip("#") not in form.ids:
        raise SchemaDriftError("Tallgrass page has no Download button")
    expected_cycles = set(SPEC.cycle_codes.values()) | {BEST_AVAILABLE}
    if form.cycle_codes != expected_cycles:
        raise SchemaDriftError(
            f"Tallgrass cycle options changed: page has {sorted(form.cycle_codes)}, "
            f"expected {sorted(expected_cycles)}"
        )
    if form.locations != set(LOCATION_VALUE.values()):
        raise SchemaDriftError(
            f"Tallgrass location options changed: page has {sorted(form.locations)}"
        )
    for element_id, expected in PAGE_LABELS.items():
        found = " ".join(form.labels.get(element_id, "").split())
        if found != expected:
            raise SchemaDriftError(
                f"Tallgrass page label {element_id} changed: page has {found!r}, "
                f"expected {expected!r}"
            )


def is_download(body: bytes) -> bool:
    return body.removeprefix(b"\xef\xbb\xbf").startswith(HEADER_PREFIX.encode())


def parse_download(body: bytes) -> list[SourceRecord]:
    """Parse a PointCapacity download. A header-only file means nothing is posted."""
    if not is_download(body):
        if b"<html" in body[:2000].lower() or b"_Incapsula_" in body:
            raise BlockedError(f"Tallgrass sent an HTML page instead of the file: {body[:80]!r}")
        raise SchemaDriftError(f"Tallgrass download has an unexpected start: {body[:80]!r}")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SchemaDriftError(f"Tallgrass download is not UTF-8: {exc}") from exc
    # QUOTE_NONE: the file is plain tab-separated; a quote in a name is just a character.
    lines = csv.reader(io.StringIO(text, newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = next(lines)
    missing = SPEC.required_fields - set(header)
    if missing:
        raise SchemaDriftError(f"Tallgrass download lacks columns {sorted(missing)}")
    records = []
    for cells in lines:
        if not any(cell.strip() for cell in cells):
            continue  # blank line
        problem = None
        if len(cells) != len(header):
            problem = f"row has {len(cells)} cells, header has {len(header)}"
        fields = dict(zip(header, cells, strict=False))
        records.append(SourceRecord(fields=fields, line_no=len(records) + 1, parse_error=problem))
    return records


# Runs inside the loaded page, so the POST carries the browser's cookies and the
# page's hidden fields (__VIEWSTATE, __EVENTVALIDATION). Returns the body as
# base64 so the saved raw file is byte-for-byte what the site sent.
_POST_FORM_JS = """
async ({url, fields, timeoutMs}) => {
  const form = new URLSearchParams();
  for (const el of document.querySelectorAll('form input[type=hidden]')) {
    form.set(el.name, el.value);
  }
  for (const [name, value] of Object.entries(fields)) form.set(name, value);
  const signal = AbortSignal.timeout(timeoutMs);
  const response = await fetch(url, {method: 'POST', body: form, signal});
  const bytes = new Uint8Array(await response.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return {status: response.status, body: btoa(binary)};
}
"""


class TallgrassAdapter:
    spec: ClassVar[SiteSpec] = SPEC

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._throttle = Throttle(settings.request_delay_s)
        self._browser: AbstractContextManager[Any] | None = None
        self._page: Any = None
        self.contract_body: bytes | None = None  # what the layout check looked at

    def __enter__(self) -> Self:
        self._browser = browser_page()
        self._page = self._browser.__enter__()
        try:
            self._open_form()
            html = self._page.content()
            self.contract_body = html.encode("utf-8")
            check_form(html)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._browser is not None:
            browser, self._browser, self._page = self._browser, None, None
            browser.__exit__(None, None, None)

    def _open_form(self) -> None:
        """Load the page and wait until the challenge has given way to the form."""
        from playwright.sync_api import Error as PlaywrightError

        last: Exception | None = None
        for _attempt in range(2):
            self._throttle.wait()
            try:
                self._page.goto(
                    PAGE_URL, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS
                )
                self._page.wait_for_selector(DOWNLOAD_BUTTON, timeout=FORM_TIMEOUT_MS)
                return
            except PlaywrightError as exc:  # includes timeouts; retried once, then raised
                last = exc
        raise BlockedError(f"Tallgrass form did not appear (challenge not passed?): {last!r}")

    def _post(self, request: FetchRequest) -> tuple[int, bytes]:
        fields = {
            "ctl00$mainContent$tbGasFlow": request.gas_day.strftime("%m/%d/%Y"),
            "ctl00$mainContent$tbgasflowend": "",
            CYCLE_SELECT: SPEC.cycle_codes[request.cycle],
            LOCATION_RADIO: LOCATION_VALUE[request.direction],
            "ctl00$mainContent$tbsegment": "",
            "ctl00$mainContent$tbpoint": "",
            "ctl00$mainContent$tbDRN": "",
            "ctl00$mainContent$btnDownload": "Download",
        }
        self._throttle.wait()
        result = self._page.evaluate(
            _POST_FORM_JS,
            {
                "url": PAGE_URL,
                "fields": fields,
                "timeoutMs": int(self._settings.http_timeout_s * 1000),
            },
        )
        return int(result["status"]), base64.b64decode(result["body"])

    def fetch(self, request: FetchRequest) -> RawResponse:
        if self._page is None:
            raise RuntimeError("TallgrassAdapter must be used as a context manager")
        status, body = self._post(request)
        if status != 200 or not is_download(body):
            # Most likely the challenge came back or the page state expired:
            # reload the form once and try again.
            self._open_form()
            status, body = self._post(request)
        if status != 200:
            raise BlockedError(f"Tallgrass download returned HTTP {status}")
        # A body that still is not the file is returned as-is: the runner saves it
        # as evidence, and parse() then raises BlockedError or SchemaDriftError.
        return RawResponse(
            request=request,
            body=body,
            url=PAGE_URL,
            status=status,
            fetched_at=datetime.now(UTC),
        )

    def parse(self, body: bytes) -> list[SourceRecord]:
        return parse_download(body)
