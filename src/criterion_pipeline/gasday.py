"""Gas-day clock (D-012).

A gas day starts at 9:00 Central time and is named after the date it starts on.
"Last 3 gas days" means the current gas day and the two before it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

CENTRAL = ZoneInfo("America/Chicago")
GAS_DAY_START_HOUR = 9


def current_gas_day(now: datetime) -> date:
    """The gas day in progress at `now`. `now` must be timezone-aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    central = now.astimezone(CENTRAL)
    # Wall-clock comparison, so the rule also holds on daylight-saving change days.
    if central.hour < GAS_DAY_START_HOUR:
        return central.date() - timedelta(days=1)
    return central.date()


def gas_day_window(now: datetime, days: int = 3) -> list[date]:
    """The last `days` gas days, oldest first, ending with the current one."""
    if days < 1:
        raise ValueError("days must be at least 1")
    last = current_gas_day(now)
    return [last - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
