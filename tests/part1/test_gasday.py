"""Gas-day clock (requirement 1, D-012).

Expected values follow from the rule "a gas day starts at 9:00 Central time",
worked out by hand: Central is UTC-6 in winter (CST) and UTC-5 in summer (CDT).
"""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from criterion_pipeline.gasday import current_gas_day, gas_day_window


@pytest.mark.parametrize(
    ("now_utc", "expected"),
    [
        # Winter (CST = UTC-6): 9:00 Central is 15:00 UTC.
        (datetime(2026, 12, 20, 14, 59, tzinfo=UTC), date(2026, 12, 19)),  # 8:59 CST
        (datetime(2026, 12, 20, 15, 0, tzinfo=UTC), date(2026, 12, 20)),  # 9:00 CST
        (datetime(2026, 12, 21, 5, 59, tzinfo=UTC), date(2026, 12, 20)),  # 23:59 CST
        (datetime(2026, 12, 21, 6, 0, tzinfo=UTC), date(2026, 12, 20)),  # 0:00 CST next day
        # Summer (CDT = UTC-5): 9:00 Central is 14:00 UTC.
        (datetime(2026, 7, 1, 13, 59, tzinfo=UTC), date(2026, 6, 30)),
        (datetime(2026, 7, 1, 14, 0, tzinfo=UTC), date(2026, 7, 1)),
        # Clocks go forward on 2026-03-08: that morning 9:00 is already CDT.
        (datetime(2026, 3, 8, 13, 59, tzinfo=UTC), date(2026, 3, 7)),
        (datetime(2026, 3, 8, 14, 0, tzinfo=UTC), date(2026, 3, 8)),
        # Clocks go back on 2026-11-01: that morning 9:00 is already CST.
        (datetime(2026, 11, 1, 14, 59, tzinfo=UTC), date(2026, 10, 31)),
        (datetime(2026, 11, 1, 15, 0, tzinfo=UTC), date(2026, 11, 1)),
    ],
)
def test_gas_day_starts_at_nine_central(now_utc: datetime, expected: date) -> None:
    assert current_gas_day(now_utc) == expected


def test_input_time_zone_does_not_matter() -> None:
    tokyo = timezone(timedelta(hours=9))
    # 2026-12-21 00:30 in Tokyo is 2026-12-20 09:30 in Chicago.
    assert current_gas_day(datetime(2026, 12, 21, 0, 30, tzinfo=tokyo)) == date(2026, 12, 20)


def test_window_is_current_gas_day_and_the_two_before() -> None:
    now = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)  # 21:00 CST on 12/20
    assert gas_day_window(now) == [date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20)]


def test_window_crosses_a_year_boundary() -> None:
    now = datetime(2027, 1, 1, 16, 0, tzinfo=UTC)  # 10:00 CST on 1/1
    assert gas_day_window(now) == [date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)]


def test_naive_time_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        current_gas_day(datetime(2026, 12, 20, 9, 0))
