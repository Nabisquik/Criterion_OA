"""Validation (requirement 4, D-014): what is rejected, what is only flagged.

Every case starts from the real AlaTenn receipt fixture (8 valid rows) and
breaks one thing in the first row, so the reason asserted is the only reason.
"""

from collections.abc import Callable
from typing import Any

import pytest

from criterion_pipeline.adapters.alatenn import SPEC, parse_postings
from criterion_pipeline.model import Cycle, Direction, FetchRequest
from criterion_pipeline.validate import validate
from tests.part1.helpers import (
    FIXTURE_DAY,
    alatenn_body,
    alatenn_rows,
    fixture_bytes,
    normalize_all,
    request,
)

Row = dict[str, Any]


def run_validation(
    rows: list[Row], req: FetchRequest | None = None
) -> tuple[list[Any], list[Any], list[Any]]:
    req = req or request()
    return validate(normalize_all(parse_postings(alatenn_body(rows)), SPEC, req), req)


def test_real_receipt_file_is_all_valid() -> None:
    valid, rejects, flags = run_validation(alatenn_rows())
    assert (len(valid), len(rejects), len(flags)) == (8, 0, 0)


def _set(field: str, value: Any) -> Callable[[Row], None]:  # noqa: ANN401
    def change(row: Row) -> None:
        row[field] = value

    return change


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        # missing keys
        (_set("LocId", None), "missing key: loc"),
        (_set("LocId", "   "), "missing key: loc"),
        (_set("TspDunsNo", None), "missing key: tsp"),
        (_set("GasDay", None), "missing key: eff_gas_day"),
        # wrong data types
        (_set("OprCapQty", "n/a"), "operating_capacity (OprCapQty): not a number: 'n/a'"),
        (_set("TotalSchdQty", True), "scheduled_quantity (TotalSchdQty): not a number: True"),
        (_set("OprAvailCapQty", "1,234"), "not a number: '1,234'"),
        (_set("DesignCapQty", float("nan")), "design_capacity (DesignCapQty): not a finite"),
        (_set("GasDay", "19/12/2026"), "eff_gas_day (GasDay): "),
        (_set("EffDateTo", 20261220), "end_eff_gas_day (EffDateTo): not a timestamp: 20261220"),
        (_set("LocNm", "x" * 151), "loc_name (LocNm): longer than 150 characters"),
        (_set("LocId", "1234567890123456"), "loc (LocId): longer than 15 characters"),
        # impossible values
        (_set("OprCapQty", -1), "negative operating_capacity: -1"),
        (_set("TotalSchdQty", -504), "negative scheduled_quantity: -504"),
        (_set("OprAvailCapQty", -0.5), "negative operationally_available: -0.5"),
        (_set("DesignCapQty", -65000), "negative design_capacity: -65000"),
        (
            _set("OprAvailCapQty", 65001),
            "operationally_available 65001 exceeds operating_capacity 65000",
        ),
        (
            _set("TotalSchdQty", 65001),  # cap 65000: capacity - scheduled = -1
            "negative capacity: scheduled_quantity 65001 exceeds operating_capacity 65000",
        ),
        # unknown codes
        (_set("CycleId", 5), "unknown cycle code (CycleId): 5"),  # the site has no code 5
        (_set("CycleId", 0), "unknown cycle code (CycleId): 0"),
        (_set("CycleId", None), "unknown cycle code (CycleId): None"),
        (_set("LocQtyTypeCode", "XYZ"), "unknown direction (LocQtyTypeCode): 'XYZ'"),
        # not what was requested
        (_set("GasDay", "2026-12-18T00:00:00"), "gas day 2026-12-18 is not the requested"),
        (_set("CycleId", 2), "cycle EVE is not the requested TIM"),
        (_set("LocQtyTypeCode", "DPQ"), "direction DPQ is not the requested RPQ"),
    ],
)
def test_bad_row_is_rejected_with_its_reason(change: Callable[[Row], None], reason: str) -> None:
    rows = alatenn_rows()
    change(rows[0])
    valid, rejects, _ = run_validation(rows)
    assert len(valid) == 7  # the other rows still load
    assert len(rejects) == 1
    assert rejects[0].row.source.line_no == 1
    assert len(rejects[0].reasons) == 1, rejects[0].reasons
    assert reason in rejects[0].reasons[0]


def test_every_reason_is_reported_for_one_row() -> None:
    rows = alatenn_rows()
    rows[0].update(LocId=None, OprCapQty=-5, TotalSchdQty="abc")
    _, rejects, _ = run_validation(rows)
    assert len(rejects[0].reasons) == 3


def test_duplicate_key_in_one_file_rejects_every_copy() -> None:
    rows = alatenn_rows()
    copy = dict(rows[0], TotalSchdQty=999.0, OprAvailCapQty=64001.0)  # same key, other values
    valid, rejects, _ = run_validation([*rows, copy])
    assert len(valid) == 7
    assert [r.row.source.line_no for r in rejects] == [1, 9]
    assert all(r.reasons == ("duplicate key in file (2 rows)",) for r in rejects)


def test_zero_quantities_are_valid() -> None:
    rows = alatenn_rows()
    rows[0].update(OprCapQty=0, TotalSchdQty=0, OprAvailCapQty=0, DesignCapQty=0)
    valid, rejects, flags = run_validation(rows)
    assert (len(valid), len(rejects), len(flags)) == (8, 0, 0)


def test_null_quantity_is_loaded_not_rejected() -> None:
    # "Columns a site doesn't publish stay NULL": a missing number is not an impossible one.
    rows = alatenn_rows()
    rows[0]["DesignCapQty"] = None
    valid, rejects, _ = run_validation(rows)
    assert (len(valid), len(rejects)) == (8, 0)
    assert valid[0].values["design_capacity"] is None


# --- negative capacity: rejected, but not counted toward the unit's limit -------------


def test_real_negative_capacity_rows_are_rejected() -> None:
    # Read from timely_delivery.json: 6 of its 62 rows have TotalSchdQty > OprCapQty
    # (LocIds 020070, 020071, 080012, 120013, 120014, 120015), each with
    # OprAvailCapQty floored at 0. E.g. 020071 "Hartselle, AL": 560 / 2113 / 0.
    # In the other 56 rows OprAvailCapQty = OprCapQty - TotalSchdQty exactly.
    req = request(direction=Direction.DELIVERY)
    rows = normalize_all(parse_postings(fixture_bytes("alatenn/timely_delivery.json")), SPEC, req)
    valid, rejects, flags = validate(rows, req)
    assert (len(valid), len(rejects), len(flags)) == (56, 6, 0)
    assert sorted(r.row.values["loc"] for r in rejects) == [
        "020070",
        "020071",
        "080012",
        "120013",
        "120014",
        "120015",
    ]
    reject = next(r for r in rejects if r.row.values["loc"] == "020071")
    assert reject.reasons == (
        "negative capacity: scheduled_quantity 2113 exceeds operating_capacity 560",
    )
    assert not reject.counts_toward_limit  # a real source condition, not a broken file


def test_negative_capacity_with_another_problem_counts_toward_the_limit() -> None:
    rows = alatenn_rows()
    rows[0].update(TotalSchdQty=70000, LocNm="x" * 151)  # cap 65000, and a name too long
    _, rejects, _ = run_validation(rows)
    assert len(rejects[0].reasons) == 2
    assert rejects[0].reasons[-1].startswith("negative capacity:")
    assert rejects[0].counts_toward_limit


def test_ordinary_reject_counts_toward_the_limit() -> None:
    rows = alatenn_rows()
    rows[0]["OprCapQty"] = -1
    _, rejects, _ = run_validation(rows)
    assert rejects[0].counts_toward_limit


# --- flags: loaded, but reported ------------------------------------------------------


def test_arithmetic_mismatch_alone_is_flagged() -> None:
    rows = alatenn_rows()
    rows[0]["OprAvailCapQty"] = 64000  # 65000 - 504 = 64496 in the source
    valid, rejects, flags = run_validation(rows)
    assert (len(valid), len(rejects), len(flags)) == (8, 0, 1)
    assert flags[0].reasons == (
        "operationally_available 64000 != operating_capacity 65000 - scheduled_quantity 504",
    )


def test_request_for_another_cycle_rejects_the_whole_file() -> None:
    # What a stale or fallback response looks like: valid rows, wrong cycle (D-019).
    req = FetchRequest("alatenn", FIXTURE_DAY, Cycle.ID3, Direction.RECEIPT)
    valid, rejects, _ = run_validation(alatenn_rows(), req)
    assert (len(valid), len(rejects)) == (0, 8)
