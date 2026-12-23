"""AlaTenn adapter: parsing and layout checks against captured responses.

Expected values were read from tests/fixtures/alatenn/*.json (gas day
2026-12-19, Timely), e.g. the first receipt row:
  LocId 010137 "TGP to AlaTenn - Corinth", OprCapQty 65000, TotalSchdQty 504,
  OprAvailCapQty 64496, PostDate 2026-12-18T16:48:16, EffDateTo 2026-12-20T09:00:00.
"""

import json
from datetime import date

import pytest

from criterion_pipeline.adapters.alatenn import SPEC, check_cycle_table, parse_postings
from criterion_pipeline.adapters.base import SchemaDriftError, TruncatedError
from criterion_pipeline.model import Cycle, Direction
from tests.part1.helpers import (
    FILE_NAME,
    SCRAPED_AT,
    alatenn_body,
    alatenn_rows,
    fixture_bytes,
    normalize_all,
    request,
)

# --- parse ---------------------------------------------------------------------


def test_receipt_file_has_the_8_rows_the_site_reports() -> None:
    records = parse_postings(fixture_bytes("alatenn/timely_receipt.json"))
    assert len(records) == 8  # "Total":8 in the file
    assert [r.line_no for r in records] == list(range(1, 9))
    assert records[0].fields["LocId"] == "010137"


def test_delivery_file_has_the_62_rows_the_site_reports() -> None:
    assert len(parse_postings(fixture_bytes("alatenn/timely_delivery.json"))) == 62


def test_unposted_cycle_is_an_empty_list_not_an_error() -> None:
    assert parse_postings(fixture_bytes("alatenn/not_posted.json")) == []


def test_html_error_page_is_schema_drift() -> None:
    with pytest.raises(SchemaDriftError, match="not JSON"):
        parse_postings(b"<html><body>Service unavailable</body></html>")


def test_missing_data_list_is_schema_drift() -> None:
    with pytest.raises(SchemaDriftError, match="no 'Data' list"):
        parse_postings(b'{"Rows": [], "Total": 0}')


def test_renamed_field_is_schema_drift() -> None:
    rows = alatenn_rows()
    rows[3]["OperatingCapacity"] = rows[3].pop("OprCapQty")  # the site renames a column
    with pytest.raises(SchemaDriftError, match=r"row 4 lacks fields \['OprCapQty'\]"):
        parse_postings(alatenn_body(rows))


def test_fewer_rows_than_total_is_truncation() -> None:
    rows = alatenn_rows()
    with pytest.raises(TruncatedError, match="Total=9 but sent 8"):
        parse_postings(alatenn_body(rows, total=9))


def test_site_reported_errors_are_not_swallowed() -> None:
    payload = json.loads(fixture_bytes("alatenn/not_posted.json"))
    payload["Errors"] = {"GasDay": "invalid"}
    with pytest.raises(SchemaDriftError, match="returned errors"):
        parse_postings(json.dumps(payload).encode())


# --- layout check ----------------------------------------------------------------


def test_cycle_table_from_the_site_matches_the_adapter() -> None:
    check_cycle_table(fixture_bytes("alatenn/contract.json"))  # does not raise


def test_new_cycle_code_on_the_site_fails_loudly() -> None:
    table = json.loads(fixture_bytes("alatenn/contract.json"))
    table.append({"Q_CODE_": "7", "Q_DECODE_": "Intraday 4"})
    with pytest.raises(SchemaDriftError, match="cycle codes changed"):
        check_cycle_table(json.dumps(table).encode())


def test_intraday_3_is_site_code_6() -> None:
    # contract.json lists: 1 Timely, 2 Evening, 3 Intraday 1, 4 Intraday 2, 6 Intraday 3.
    assert SPEC.cycle_codes[Cycle.ID3] == "6"
    assert SPEC.cycle_for("6") is Cycle.ID3
    assert SPEC.cycle_for("5") is None


# --- mapping to flow_raw (D-007) ---------------------------------------------------


def test_first_receipt_row_maps_to_flow_raw() -> None:
    records = parse_postings(fixture_bytes("alatenn/timely_receipt.json"))
    row = normalize_all(records, SPEC, request())[0]
    assert row.errors == []
    assert row.values == {
        "tsp": "006900773",
        "tsp_name": "BBT (AlaTenn), LLC",
        "cycle_id": 1,
        "cycle_desc": "TIM",
        "eff_gas_day": date(2026, 12, 19),
        "eff_gas_day_time": "9",
        "end_eff_gas_day": date(2026, 12, 20),
        "post_date": date(2026, 12, 18),
        "post_time": "16:48:16",
        "loc": "010137",
        "loc_name": "TGP to AlaTenn - Corinth",
        "loc_segment": None,  # not published by AlaTenn
        "loc_zone": None,  # ZoneNm is null in the source
        "loc_purp_desc": "Receipt Location",
        "loc_qti": "RPQ",
        "loc_qti_desc": "Receipt point(s) quantity",
        "meas_basis_desc": "MMBtu",
        "it_desc": "No",  # ItIndDescr
        "design_capacity": 65000.0,
        "operating_capacity": 65000.0,
        "scheduled_quantity": 504.0,
        "operationally_available": 64496.0,
        "unsubscribed_capacity": None,  # not published by AlaTenn
        "bidirectional": None,  # not published by AlaTenn
        "scrape_date": SCRAPED_AT.replace(tzinfo=None),
        "file_name": FILE_NAME,
    }


def test_it_desc_is_the_sites_own_text() -> None:
    # ItIndDescr read by eye from timely_receipt.json.
    records = parse_postings(fixture_bytes("alatenn/timely_receipt.json"))
    rows = normalize_all(records, SPEC, request())
    assert {r.values["loc"]: r.values["it_desc"] for r in rows} == {
        "010137": "No",
        "010138": "Yes",
        "010139": "Yes",
        "010140": "Yes",
        "010362": "No",
        "011331": "No",
        "012658": "No",
        "012732": "No",
    }


def test_delivery_rows_are_dpq() -> None:
    records = parse_postings(fixture_bytes("alatenn/timely_delivery.json"))
    rows = normalize_all(records, SPEC, request(direction=Direction.DELIVERY))
    assert {row.values["loc_qti"] for row in rows} == {"DPQ"}
    assert all(row.errors == [] for row in rows)


def test_site_cycle_6_becomes_cycle_id_5() -> None:
    rows = alatenn_rows()
    rows[0]["CycleId"] = 6
    record = parse_postings(alatenn_body(rows))[0]
    row = normalize_all([record], SPEC, request(cycle=Cycle.ID3))[0]
    assert (row.values["cycle_id"], row.values["cycle_desc"]) == (5, "ID3")
