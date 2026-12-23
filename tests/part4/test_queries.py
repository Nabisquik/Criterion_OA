"""What each tool answers. Expected values are worked out by hand from the rows inserted."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg
import pytest

from mcp_server.queries import (
    NoAnswerError,
    get_capacity,
    list_locations,
    most_constrained,
    resolve_pipeline,
)
from tests.part2.helpers import DAY1, DAY2, insert_rows, latest_values, row

TSP = {"tsp": "111111111", "tsp_name": "Alpha Gas Pipeline"}
OTHER = {"tsp": "222222222", "tsp_name": "Beta Gas Transmission"}


def point(loc: str, capacity: float | None, scheduled: float | None, **more: Any) -> dict[str, Any]:
    """One delivery posting, Timely cycle of DAY1 unless overridden."""
    available = None if capacity is None or scheduled is None else max(capacity - scheduled, 0)
    values = {
        **TSP,
        "loc": loc,
        "loc_name": f"Point {loc}",
        "loc_qti": "DPQ",
        "cycle_id": 1,
        "eff_gas_day": DAY1,
        "operating_capacity": capacity,
        "scheduled_quantity": scheduled,
        "operationally_available": available,
        **more,
    }
    return row(**values)


def codes(group: dict[str, Any]) -> list[str]:
    return [p["location"] for p in group["points"]]


# --- get_capacity ---------------------------------------------------------------------


def test_latest_cycle_wins_and_earlier_ones_are_kept(db_keyed: psycopg.Connection) -> None:
    insert_rows(
        db_keyed,
        [
            point("10", 100, 70, cycle_id=3),
            point("10", 100, 50, cycle_id=1),
            point("10", 100, 999, cycle_id=0),
        ],
    )
    result = get_capacity(db_keyed, "alpha", "10", DAY1, "delivery")
    assert result["latest"] == {
        "cycle": "ID1",
        "operating_capacity": 100,
        "scheduled_quantity": 70,
        "operationally_available": 30,
        "utilization_pct": 70.0,
    }
    assert [c["cycle"] for c in result["earlier_cycles"]] == ["Timely", "Criterion Estimate"]
    assert result["data_status"]["cycles_not_loaded"] == ["Evening", "ID2", "ID3"]
    assert "Not final" in result["notes"][0]


def test_estimate_is_used_only_as_a_fallback_and_says_so(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point("10", 100, 40, cycle_id=0)])
    result = get_capacity(db_keyed, "alpha", "10", DAY1, "delivery")
    assert result["latest"]["cycle"] == "Criterion Estimate"
    assert any("own estimate" in note for note in result["notes"])


def test_complete_day_has_no_warning(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point("10", 100, 40, cycle_id=c) for c in (1, 2, 3, 4, 5)])
    assert get_capacity(db_keyed, "alpha", "10", DAY1, "delivery")["notes"] == []


def test_directions_are_not_mixed(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point("10", 100, 40), point("10", 500, 5, loc_qti="RPQ")])
    receipt = get_capacity(db_keyed, "alpha", "10", DAY1, "receipt")
    assert receipt["latest"]["operating_capacity"] == 500
    assert receipt["earlier_cycles"] == []


def test_same_code_on_another_pipeline_is_not_used(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point("10", 100, 40), point("10", 900, 1, cycle_id=5, **OTHER)])
    result = get_capacity(db_keyed, "alpha", "10", DAY1, "delivery")
    assert result["latest"]["operating_capacity"] == 100
    assert result["data_status"]["cycles_loaded"] == ["Timely"]


def test_missing_unit_is_stated_not_guessed(db_keyed: psycopg.Connection) -> None:
    insert_rows(
        db_keyed,
        [
            point("10", 100, 40, meas_basis_desc=None),
            point("11", 100, 40, meas_basis_desc="MMBtu"),
        ],
    )
    unit = "not published by this pipeline"
    assert get_capacity(db_keyed, "alpha", "10", DAY1, "delivery")["unit"] == unit
    assert get_capacity(db_keyed, "alpha", "11", DAY1, "delivery")["unit"] == "MMBtu"


@pytest.mark.parametrize(
    ("location", "gas_day", "direction", "message"),
    [
        ("10", DAY2, "delivery", f"No delivery data is loaded for gas day {DAY2}.*{DAY1}"),
        ("10", DAY1, "receipt", "no receipt postings, only: delivery"),
        ("99", DAY1, "delivery", "No location with code or name '99'"),
        ("   ", DAY1, "delivery", "No location"),
        ("Point", DAY1, "delivery", "matches 2 locations.*10 Point 10; 11 Point 11"),
        ("%", DAY1, "delivery", "No location"),
        ("10' OR '1'='1", DAY1, "delivery", "No location"),
    ],
)
def test_no_answer_explains_why(
    db_keyed: psycopg.Connection, location: str, gas_day: Any, direction: Any, message: str
) -> None:
    insert_rows(db_keyed, [point("10", 100, 40), point("11", 100, 40)])
    with pytest.raises(NoAnswerError, match=message):
        get_capacity(db_keyed, "alpha", location, gas_day, direction)


def test_exact_code_beats_a_name_that_contains_it(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point("10", 100, 40), point("11", 200, 40, loc_name="Near 10")])
    found = get_capacity(db_keyed, "alpha", "10", DAY1, "delivery")
    assert found["location"] == "10"


# --- pipelines and locations ------------------------------------------------------------


def test_pipeline_is_found_by_code_or_part_of_the_name(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point("10", 1, 1), point("10", 1, 1, **OTHER)])
    assert resolve_pipeline(db_keyed, "222222222")["tsp_name"] == OTHER["tsp_name"]
    assert resolve_pipeline(db_keyed, "ALPHA")["tsp"] == TSP["tsp"]
    with pytest.raises(NoAnswerError, match="more than one.*Alpha.*Beta"):
        resolve_pipeline(db_keyed, "gas")
    with pytest.raises(NoAnswerError, match="not a loaded pipeline.*Alpha.*Beta"):
        resolve_pipeline(db_keyed, "Gamma")


def test_list_locations_counts_everything_it_does_not_show(db_keyed: psycopg.Connection) -> None:
    insert_rows(
        db_keyed,
        [
            point("10", 1, 1),
            point("10", 1, 1, loc_qti="RPQ", eff_gas_day=DAY2),
            point("11", 1, 1),
            point("12", 1, 1, loc_qti="RPQ"),
            point("13", 1, 1, **OTHER),
        ],
    )
    result = list_locations(db_keyed, "alpha", limit=2)
    assert (result["total_matching"], result["returned"]) == (3, 2)
    assert result["notes"] == ["Only 2 of 3 are listed; narrow it with `search`."]
    first = result["locations"][0]
    assert first["location"] == "10"
    assert first["directions"] == ["delivery", "receipt"]
    assert first["last_gas_day"] == DAY2
    assert list_locations(db_keyed, "alpha", "receipt")["total_matching"] == 2
    assert list_locations(db_keyed, "alpha", search="point 11")["total_matching"] == 1
    assert list_locations(db_keyed, "alpha", search="zzz")["locations"] == []


# --- most_constrained ---------------------------------------------------------------------


def test_points_are_grouped_and_every_point_is_counted(db_keyed: psycopg.Connection) -> None:
    insert_rows(
        db_keyed,
        [
            point("over", 100, 300),
            point("full", 50, 50),
            point("near", 1000, 999.99),  # 100.0 when rounded to one decimal, but not full
            point("half", 200, 100),
            point("idle", 0, 0),
            point("zero", 0, 80),
            point("null", None, 10),
        ],
    )
    result = most_constrained(db_keyed, "alpha", DAY1, "delivery")
    assert codes(result["at_or_above_100_pct"]) == ["over", "full"]
    assert result["at_or_above_100_pct"]["points"][0]["utilization_pct"] == 300.0
    assert codes(result["below_100_pct"]) == ["near", "half"]
    assert codes(result["zero_capacity_with_scheduled_gas"]) == ["zero"]
    assert result["zero_capacity_with_scheduled_gas"]["points"][0]["utilization_pct"] is None
    counts = (result["points_total"], result["points_rated"], result["points_not_rated"])
    assert counts == (7, 4, 3)


def test_ties_are_counted_in_full_and_explained(db_keyed: psycopg.Connection) -> None:
    insert_rows(db_keyed, [point(str(n), n, n) for n in (10, 30, 20)])
    result = most_constrained(db_keyed, "alpha", DAY1, "delivery", limit=2)
    group = result["at_or_above_100_pct"]
    assert (group["count"], group["shown"]) == (3, 2)
    assert codes(group) == ["30", "20"]  # largest capacity first
    assert any("3 points are at or above" in n and "tied" in n for n in result["notes"])


def test_capacity_that_moves_with_scheduled_gets_its_own_group(
    db_keyed: psycopg.Connection,
) -> None:
    insert_rows(
        db_keyed,
        [
            point("follows", 80, 80, cycle_id=1),
            point("follows", 90, 90, cycle_id=2),
            point("steady", 70, 70, cycle_id=1),
            point("steady", 70, 70, cycle_id=2),
            point("filled", 60, 50, cycle_id=1),  # capacity moved, but was not equal before
            point("filled", 65, 65, cycle_id=2),
        ],
    )
    result = most_constrained(db_keyed, "alpha", DAY1, "delivery")
    assert codes(result["at_100_pct_capacity_follows_scheduled"]) == ["follows"]
    assert codes(result["at_or_above_100_pct"]) == ["steady", "filled"]
    assert any("does not prove" in note for note in result["notes"])


def test_only_three_gas_days_are_compared_and_none_from_the_future(
    db_keyed: psycopg.Connection,
) -> None:
    insert_rows(
        db_keyed,
        [
            point("a", 70, 70, eff_gas_day=DAY1),
            point("a", 90, 90, eff_gas_day=DAY1 - timedelta(days=3)),
            point("a", 95, 95, eff_gas_day=DAY1 + timedelta(days=1)),
        ],
    )
    result = most_constrained(db_keyed, "alpha", DAY1, "delivery")
    assert codes(result["at_or_above_100_pct"]) == ["a"]


def test_ranking_uses_the_latest_cycle_of_each_point(db_keyed: psycopg.Connection) -> None:
    insert_rows(
        db_keyed,
        [
            point("a", 100, 100, cycle_id=1),
            point("a", 100, 10, cycle_id=2),
            point("b", 100, 60, cycle_id=1),
        ],
    )
    result = most_constrained(db_keyed, "alpha", DAY1, "delivery")
    assert codes(result["below_100_pct"]) == ["b", "a"]
    assert result["at_or_above_100_pct"]["count"] == 0


def test_same_latest_values_as_the_part_2_query(db_keyed: psycopg.Connection) -> None:
    """The server must not have its own idea of "latest" (D-011)."""
    insert_rows(
        db_keyed,
        [
            point("a", 100, 10, cycle_id=0),
            point("a", 100, 20, cycle_id=2),
            point("a", 100, 30, cycle_id=4),
            point("b", 100, 40, cycle_id=0),
            point("c", 100, 50, cycle_id=9),  # unknown cycle: never used
            point("c", 100, 60, cycle_id=3),
        ],
    )
    expected = {r["loc"]: float(r["scheduled_quantity"]) for r in latest_values(db_keyed)}
    result = most_constrained(db_keyed, "alpha", DAY1, "delivery")
    got = {p["location"]: p["scheduled_quantity"] for p in result["below_100_pct"]["points"]}
    assert got == expected == {"a": 30.0, "b": 40.0, "c": 60.0}
