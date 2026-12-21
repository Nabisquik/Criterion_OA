"""Row checks before loading (D-014). Pure: no I/O.

Reject = the row is impossible or unusable and must not reach the table.
         That includes negative capacity: scheduled above operating capacity,
         so capacity - scheduled is below zero, even when the site floors the
         posted available value at 0. Such a row is a condition the site really
         posts, not a broken file, so it does not count toward the unit's
         reject limit.
Flag   = the row is what the site posted but breaks a soft rule. It is loaded
         and reported, because hiding a real posting would make the table
         disagree with the source (see D-010).
"""

from __future__ import annotations

from collections import Counter

from criterion_pipeline.model import FetchRequest, Flag, NormalizedRow, Reject
from criterion_pipeline.normalize import NATURAL_KEY

QUANTITIES = (
    "design_capacity",
    "operating_capacity",
    "scheduled_quantity",
    "operationally_available",
    "unsubscribed_capacity",
)
ARITHMETIC_TOLERANCE = 0.5  # quantities are whole units; this absorbs float noise only


def _reject_reasons(row: NormalizedRow, request: FetchRequest) -> list[str]:
    v = row.values
    reasons = list(row.errors)
    # A key that was present but unreadable is already explained in row.errors.
    reasons += [
        f"missing key: {column}"
        for column in NATURAL_KEY
        if v[column] is None and column not in row.failed_columns
    ]
    reasons += [
        f"negative {column}: {v[column]:g}"
        for column in QUANTITIES
        if v[column] is not None and v[column] < 0
    ]
    cap, avail = v["operating_capacity"], v["operationally_available"]
    if cap is not None and avail is not None and avail > cap >= 0:
        reasons.append(f"operationally_available {avail:g} exceeds operating_capacity {cap:g}")
    # The row must be what was asked for. This catches a site that ignores a
    # filter or silently falls back to another cycle.
    if v["eff_gas_day"] is not None and v["eff_gas_day"] != request.gas_day:
        reasons.append(f"gas day {v['eff_gas_day']} is not the requested {request.gas_day}")
    if v["cycle_id"] is not None and v["cycle_id"] != request.cycle.value:
        reasons.append(f"cycle {v['cycle_desc']} is not the requested {request.cycle.name}")
    if v["loc_qti"] is not None and v["loc_qti"] != request.direction.value:
        reasons.append(f"direction {v['loc_qti']} is not the requested {request.direction.value}")
    return reasons


def _negative_capacity(row: NormalizedRow) -> str | None:
    """Scheduled above operating capacity: capacity - scheduled is negative."""
    cap, sched = row.values["operating_capacity"], row.values["scheduled_quantity"]
    # Negative inputs are already rejected as negative values; don't report them twice.
    if cap is not None and sched is not None and sched > cap >= 0:
        return f"negative capacity: scheduled_quantity {sched:g} exceeds operating_capacity {cap:g}"
    return None


def _flag_reasons(row: NormalizedRow) -> list[str]:
    v = row.values
    cap, sched, avail = (
        v["operating_capacity"],
        v["scheduled_quantity"],
        v["operationally_available"],
    )
    reasons = []
    if None not in (cap, sched, avail) and abs(avail - (cap - sched)) > ARITHMETIC_TOLERANCE:
        reasons.append(
            f"operationally_available {avail:g} != operating_capacity {cap:g}"
            f" - scheduled_quantity {sched:g}"
        )
    return reasons


def validate(
    rows: list[NormalizedRow], request: FetchRequest
) -> tuple[list[NormalizedRow], list[Reject], list[Flag]]:
    """Split one file's rows into loadable rows, rejects and flags."""
    key_counts = Counter(tuple(row.values[column] for column in NATURAL_KEY) for row in rows)
    valid: list[NormalizedRow] = []
    rejects: list[Reject] = []
    flags: list[Flag] = []
    for row in rows:
        reasons = _reject_reasons(row, request)
        key = tuple(row.values[column] for column in NATURAL_KEY)
        if None not in key and key_counts[key] > 1:
            # Two rows claim the same key and nothing says which is right: keep neither.
            reasons.append(f"duplicate key in file ({key_counts[key]} rows)")
        negative_capacity = _negative_capacity(row)
        if negative_capacity:
            rejects.append(
                Reject(row, (*reasons, negative_capacity), counts_toward_limit=bool(reasons))
            )
            continue
        if reasons:
            rejects.append(Reject(row, tuple(reasons)))
            continue
        valid.append(row)
        flag_reasons = _flag_reasons(row)
        if flag_reasons:
            flags.append(Flag(row, tuple(flag_reasons)))
    return valid, rejects, flags
