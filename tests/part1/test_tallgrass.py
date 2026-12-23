"""Tallgrass adapter: parsing and layout checks against captured responses.

Expected values were read from tests/fixtures/tallgrass/*.tsv (gas day
2026-12-19, Timely), e.g. the delivery row for LOC_ID 12001:
  BHE/TIGT GOODLAND TBS SHERMAN | BI_DI N | CAP_QTY 13000 | SCHD_QTY 0 |
  UNSUB_QTY 3924 | NET_SCHD_QTY 4417 | OP_CAP_QTY 13000 | OPER_AVAIL_CAP_QTY 8583 |
  POST_DT 12/18/2026 | POST_TM 17:17:21
"""

from datetime import date

import pytest

from criterion_pipeline.adapters.base import BlockedError, SchemaDriftError
from criterion_pipeline.adapters.tallgrass import SPEC, check_form, parse_download
from criterion_pipeline.model import Cycle, Direction
from tests.part1.helpers import FILE_NAME, SCRAPED_AT, fixture_bytes, normalize_all, request

RECEIPT = "tallgrass/timely_receipt.tsv"
DELIVERY = "tallgrass/timely_delivery.tsv"


def _delivery_request() -> object:
    return request("tallgrass", direction=Direction.DELIVERY)


# --- parse ---------------------------------------------------------------------


def test_receipt_file_has_73_rows() -> None:
    # The file has 74 lines: the header and 73 data rows.
    records = parse_download(fixture_bytes(RECEIPT))
    assert len(records) == 73
    assert records[0].fields["LOC_ID"] == "19350"
    assert records[0].fields["LOC_NM"] == "CIG/TIGT GLENROCK CONVERSE"
    assert all(r.parse_error is None for r in records)


def test_delivery_file_has_246_rows() -> None:
    assert len(parse_download(fixture_bytes(DELIVERY))) == 246  # 247 lines


def test_header_only_file_means_not_posted() -> None:
    assert parse_download(fixture_bytes("tallgrass/not_posted.tsv")) == []


def test_incapsula_challenge_page_is_blocked_not_parsed() -> None:
    # blocked.html is what the site sends to a client that has not passed the challenge.
    with pytest.raises(BlockedError):
        parse_download(fixture_bytes("tallgrass/blocked.html"))


def test_unknown_content_is_schema_drift() -> None:
    with pytest.raises(SchemaDriftError, match="unexpected start"):
        parse_download(b"GasDay,Cycle,Location\n2026-12-19,1,12001\n")


def test_renamed_column_is_schema_drift() -> None:
    body = fixture_bytes(RECEIPT).replace(b"\tOP_CAP_QTY\t", b"\tOPERATING_CAPACITY\t", 1)
    with pytest.raises(SchemaDriftError, match=r"lacks columns \['OP_CAP_QTY'\]"):
        parse_download(body)


def test_row_with_missing_cells_is_kept_for_rejection() -> None:
    lines = fixture_bytes(RECEIPT).split(b"\r\n")
    lines[1] = b"\t".join(lines[1].split(b"\t")[:10])  # cut the first data row short
    records = parse_download(b"\r\n".join(lines))
    assert len(records) == 73
    assert records[0].parse_error == "row has 10 cells, header has 23"
    assert records[1].parse_error is None


def test_utf8_bom_is_tolerated() -> None:
    assert len(parse_download(b"\xef\xbb\xbf" + fixture_bytes(RECEIPT))) == 73


# --- layout check ----------------------------------------------------------------


def test_page_form_from_the_site_matches_the_adapter() -> None:
    check_form(fixture_bytes("tallgrass/contract.html").decode("utf-8"))  # does not raise


def test_removed_cycle_option_fails_loudly() -> None:
    html = fixture_bytes("tallgrass/contract.html").decode("utf-8")
    assert '<option value="6">Intra-Day 3</option>' in html
    changed = html.replace('<option value="6">Intra-Day 3</option>', "")
    with pytest.raises(SchemaDriftError, match="cycle options changed"):
        check_form(changed)


def test_missing_download_button_fails_loudly() -> None:
    html = fixture_bytes("tallgrass/contract.html").decode("utf-8")
    with pytest.raises(SchemaDriftError, match="no Download button"):
        check_form(html.replace('id="mainContent_btnDownload"', 'id="mainContent_btnExport"'))


def test_renamed_direction_radio_fails_loudly() -> None:
    html = fixture_bytes("tallgrass/contract.html").decode("utf-8")
    with pytest.raises(SchemaDriftError, match="location options changed"):
        check_form(html.replace('value="rbReceipt"', 'value="rbReceipts"'))


@pytest.mark.parametrize(
    ("published", "changed"),
    [
        # The published texts were read by eye from contract.html.
        ("Million BTU's (displayed as Dth)", "Thousand Cubic Feet (Mcf)"),
        (">Receipt/Receipt Location/Receipt point(s) quantity<", ">Receipt<"),
        (">Delivery/Delivery Location/Delivery point(s) quantity<", ">Segment(s) quantity<"),
    ],
)
def test_changed_page_label_fails_loudly(published: str, changed: str) -> None:
    # Rows get their unit and quantity type from these labels, so a change must stop the run.
    html = fixture_bytes("tallgrass/contract.html").decode("utf-8")
    assert html.count(published) == 1
    with pytest.raises(SchemaDriftError, match="page label .* changed"):
        check_form(html.replace(published, changed))


def test_missing_unit_label_fails_loudly() -> None:
    html = fixture_bytes("tallgrass/contract.html").decode("utf-8")
    with pytest.raises(SchemaDriftError, match="lblMeasBas changed: page has ''"):
        check_form(html.replace('id="mainContent_lblMeasBas"', 'id="mainContent_lblUnit"'))


def test_challenge_page_fails_the_layout_check() -> None:
    with pytest.raises(SchemaDriftError):
        check_form(fixture_bytes("tallgrass/blocked.html").decode("utf-8"))


# --- mapping to flow_raw (D-007) ---------------------------------------------------


def test_delivery_row_12001_maps_to_flow_raw() -> None:
    records = parse_download(fixture_bytes(DELIVERY))
    rows = normalize_all(records, SPEC, _delivery_request())
    row = next(r for r in rows if r.values["loc"] == "12001")
    assert row.errors == []
    assert row.values == {
        "tsp": "828257431",
        "tsp_name": "TALLGRASS INTERSTATE GAS TRANSMISSION, LLC",
        "cycle_id": 1,
        "cycle_desc": "TIM",
        "eff_gas_day": date(2026, 12, 19),
        "eff_gas_day_time": None,  # not published by Tallgrass
        "end_eff_gas_day": None,  # not published by Tallgrass
        "post_date": date(2026, 12, 18),
        "post_time": "17:17:21",
        "loc": "12001",
        "loc_name": "BHE/TIGT GOODLAND TBS SHERMAN",
        "loc_segment": "180",  # LOC_GRP_ID
        "loc_zone": None,
        "loc_purp_desc": "Delivery Location",  # from the request (open question 5)
        "loc_qti": "DPQ",  # from the request: the file has no direction column
        "loc_qti_desc": "Delivery point(s) quantity",  # page label, not in the file
        "meas_basis_desc": "MMBtu",  # page label "Million BTU's (displayed as Dth)"
        "it_desc": "No",  # IT_IND N
        "design_capacity": 13000.0,  # CAP_QTY (D-007)
        "operating_capacity": 13000.0,
        "scheduled_quantity": 4417.0,  # NET_SCHD_QTY, not SCHD_QTY (0) (D-015)
        "operationally_available": 8583.0,
        "unsubscribed_capacity": 3924.0,
        "bidirectional": "N",
        "scrape_date": SCRAPED_AT.replace(tzinfo=None),
        "file_name": FILE_NAME,
    }


@pytest.mark.parametrize(
    ("fixture", "direction", "loc", "design", "operating"),
    [
        # CAP_QTY and OP_CAP_QTY read by eye from each LOC_ID's line. They differ in
        # every row here, so mapping the wrong one of the two fails.
        (RECEIPT, Direction.RECEIPT, "60495", 1950.0, 2000.0),
        (RECEIPT, Direction.RECEIPT, "19350", 29520.0, 0.0),
        (DELIVERY, Direction.DELIVERY, "15141", 1355.0, 2097.0),
        # A posted 0 is loaded as 0, not NULL.
        (DELIVERY, Direction.DELIVERY, "9673", 0.0, 75000.0),
    ],
)
def test_design_capacity_is_cap_qty_not_operating_capacity(
    fixture: str, direction: Direction, loc: str, design: float, operating: float
) -> None:
    records = parse_download(fixture_bytes(fixture))
    rows = normalize_all(records, SPEC, request("tallgrass", direction=direction))
    row = next(r for r in rows if r.values["loc"] == loc)
    assert row.errors == []
    assert row.values["design_capacity"] == design
    assert row.values["operating_capacity"] == operating


@pytest.mark.parametrize(
    ("fixture", "direction", "loc", "it_desc"),
    [
        # IT_IND read by eye from each LOC_ID's line: Y, N, Y, N.
        (RECEIPT, Direction.RECEIPT, "44619", "Yes"),
        (RECEIPT, Direction.RECEIPT, "19350", "No"),
        (DELIVERY, Direction.DELIVERY, "15000", "Yes"),
        (DELIVERY, Direction.DELIVERY, "12001", "No"),
    ],
)
def test_it_indicator_becomes_its_naesb_description(
    fixture: str, direction: Direction, loc: str, it_desc: str
) -> None:
    records = parse_download(fixture_bytes(fixture))
    rows = normalize_all(records, SPEC, request("tallgrass", direction=direction))
    row = next(r for r in rows if r.values["loc"] == loc)
    assert row.errors == []
    assert row.values["it_desc"] == it_desc


@pytest.mark.parametrize(
    ("code", "errors"),
    [("X", ["it_desc (IT_IND): unknown IT indicator: 'X'"]), ("", [])],
)
def test_unknown_it_indicator_is_an_error_and_blank_is_null(code: str, errors: list[str]) -> None:
    body = fixture_bytes(RECEIPT)
    first = body.split(b"\r\n")[1]
    changed = first.replace(b"\tN\t12/18/2026\t", b"\t" + code.encode() + b"\t12/18/2026\t")
    assert changed != first
    records = parse_download(body.replace(first, changed))
    row = normalize_all(records, SPEC, request("tallgrass", direction=Direction.RECEIPT))[0]
    assert row.errors == errors
    assert row.values["it_desc"] is None


@pytest.mark.parametrize(
    ("fixture", "direction", "loc", "segment"),
    [
        # LOC_GRP_ID read by eye from each LOC_ID's line.
        (RECEIPT, Direction.RECEIPT, "60495", "790"),
        (RECEIPT, Direction.RECEIPT, "19350", "50"),
        (DELIVERY, Direction.DELIVERY, "19350", "50"),
        (DELIVERY, Direction.DELIVERY, "15141", "420"),
    ],
)
def test_loc_segment_is_loc_grp_id(
    fixture: str, direction: Direction, loc: str, segment: str
) -> None:
    records = parse_download(fixture_bytes(fixture))
    rows = normalize_all(records, SPEC, request("tallgrass", direction=direction))
    row = next(r for r in rows if r.values["loc"] == loc)
    assert row.errors == []
    assert row.values["loc_segment"] == segment


@pytest.mark.parametrize(
    ("fixture", "direction", "loc_qti_desc"),
    [
        (RECEIPT, Direction.RECEIPT, "Receipt point(s) quantity"),
        (DELIVERY, Direction.DELIVERY, "Delivery point(s) quantity"),
    ],
)
def test_page_labels_fill_every_row(fixture: str, direction: Direction, loc_qti_desc: str) -> None:
    records = parse_download(fixture_bytes(fixture))
    rows = normalize_all(records, SPEC, request("tallgrass", direction=direction))
    assert {(r.values["meas_basis_desc"], r.values["loc_qti_desc"]) for r in rows} == {
        ("MMBtu", loc_qti_desc)
    }


def test_direction_comes_from_the_request() -> None:
    records = parse_download(fixture_bytes(RECEIPT))
    rows = normalize_all(records, SPEC, request("tallgrass", direction=Direction.RECEIPT))
    assert {(r.values["loc_qti"], r.values["loc_purp_desc"]) for r in rows} == {
        ("RPQ", "Receipt Location")
    }
    assert all(r.errors == [] for r in rows)


def test_site_cycle_6_becomes_cycle_id_5_and_0_is_unknown() -> None:
    body = fixture_bytes(RECEIPT)
    as_id3 = body.replace(b"\t1\tTimely\t", b"\t6\tIntra-Day 3\t")
    row = normalize_all(parse_download(as_id3), SPEC, request("tallgrass", cycle=Cycle.ID3))[0]
    assert (row.values["cycle_id"], row.values["cycle_desc"]) == (5, "ID3")

    as_zero = body.replace(b"\t1\tTimely\t", b"\t0\tBest Available\t")
    row = normalize_all(parse_download(as_zero), SPEC, request("tallgrass"))[0]
    assert row.values["cycle_id"] is None
    assert row.errors == ["unknown cycle code (CYCLE_ID): '0'"]
