"""The questions the server can answer. Fixed SQL; every value is a bound parameter.

"Latest" follows D-011 and sql/part2/02_latest_value.sql: the highest pipeline cycle of
the gas day, and the Criterion Estimate (cycle 0) only when no pipeline cycle exists.
flow_raw has a unique natural key, so ordering by cycle_id alone gives that row.
Utilization follows D-010: scheduled / operating capacity, not defined at capacity 0.

Anything that would make an answer misleading is part of the result: which cycles are
loaded, how many points tie at 100 %, and which points could not be rated.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row

Direction = Literal["receipt", "delivery"]
Row = dict[str, Any]

LOC_QTI: dict[str, str] = {"receipt": "RPQ", "delivery": "DPQ"}
DIRECTION = {code: name for name, code in LOC_QTI.items()}
CYCLES = {0: "Criterion Estimate", 1: "Timely", 2: "Evening", 3: "ID1", 4: "ID2", 5: "ID3"}
PIPELINE_CYCLES = (1, 2, 3, 4, 5)
MATCH_DAYS = 3  # gas days looked at to see whether capacity moves with scheduled quantity
MAX_CANDIDATES = 10


class NoAnswerError(Exception):
    """The question cannot be answered from the table; the message says why, for the model."""


def _rows(conn: psycopg.Connection, query: str, params: Row) -> list[Row]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, params).fetchall()


def resolve_pipeline(conn: psycopg.Connection, text: str) -> Row:
    """Find the one pipeline whose tsp equals `text` or whose name contains it."""
    known = _rows(
        conn,
        """
        SELECT tsp, max(tsp_name) AS tsp_name, max(eff_gas_day) AS last_gas_day
        FROM pipeline.flow_raw
        WHERE cycle_id BETWEEN 0 AND 5
        GROUP BY tsp
        ORDER BY 2
        """,
        {},
    )
    wanted = text.strip().lower()
    found = [
        p
        for p in known
        if wanted and (wanted == p["tsp"] or wanted in (p["tsp_name"] or "").lower())
    ]
    if len(found) == 1:
        return found[0]
    names = "; ".join(f"{p['tsp_name']} (tsp {p['tsp']})" for p in known) or "none"
    problem = "matches more than one pipeline" if found else "is not a loaded pipeline"
    raise NoAnswerError(f"{text!r} {problem}. Loaded pipelines: {names}.")


def _resolve_location(conn: psycopg.Connection, tsp: str, text: str) -> Row:
    """Find one location by exact code, else by part of its name. Never picks for the caller."""
    wanted = text.strip()
    found = _rows(
        conn,
        """
        SELECT loc, max(loc_name) AS loc_name,
               array_agg(DISTINCT loc_qti ORDER BY loc_qti) AS loc_qtis
        FROM pipeline.flow_raw
        WHERE tsp = %(tsp)s
          AND (loc = %(text)s OR strpos(lower(loc_name), lower(%(text)s)) > 0)
        GROUP BY loc
        ORDER BY loc
        """,
        {"tsp": tsp, "text": wanted},
    )
    exact = [row for row in found if row["loc"] == wanted]
    if exact:
        return exact[0]
    if len(found) == 1 and wanted:
        return found[0]
    if not found or not wanted:
        raise NoAnswerError(
            f"No location with code or name {text!r} on this pipeline. "
            "Use list_locations to search."
        )
    shown = "; ".join(f"{r['loc']} {r['loc_name']}" for r in found[:MAX_CANDIDATES])
    raise NoAnswerError(
        f"{text!r} matches {len(found)} locations. Ask again with one location code. "
        f"First {min(len(found), MAX_CANDIDATES)}: {shown}."
    )


def _day_status(conn: psycopg.Connection, tsp: str, loc_qti: str, gas_day: date) -> Row:
    """What is loaded for this pipeline, direction and gas day. Raises when nothing is."""
    params: Row = {"tsp": tsp, "loc_qti": loc_qti, "gas_day": gas_day}
    cycles = _rows(
        conn,
        """
        SELECT cycle_id, max(scrape_date) AS scraped
        FROM pipeline.flow_raw
        WHERE tsp = %(tsp)s AND loc_qti = %(loc_qti)s AND eff_gas_day = %(gas_day)s
          AND cycle_id BETWEEN 0 AND 5
        GROUP BY cycle_id
        ORDER BY cycle_id
        """,
        params,
    )
    if not cycles:
        days = _rows(
            conn,
            """
            SELECT DISTINCT eff_gas_day AS day
            FROM pipeline.flow_raw
            WHERE tsp = %(tsp)s AND loc_qti = %(loc_qti)s AND cycle_id BETWEEN 0 AND 5
            ORDER BY day DESC
            LIMIT 14
            """,
            params,
        )
        loaded = ", ".join(str(d["day"]) for d in days) or "none"
        raise NoAnswerError(
            f"No {DIRECTION[loc_qti]} data is loaded for gas day {gas_day} on this pipeline. "
            f"Most recent gas days loaded: {loaded}."
        )
    ids = {c["cycle_id"] for c in cycles}
    scraped = max((c["scraped"] for c in cycles if c["scraped"]), default=None)
    return {
        "cycles_loaded": [CYCLES[i] for i in sorted(ids)],
        "cycles_not_loaded": [CYCLES[i] for i in PIPELINE_CYCLES if i not in ids],
        "last_scraped_utc": scraped.strftime("%Y-%m-%d %H:%M") if scraped else None,
    }


def _status_notes(status: Row) -> list[str]:
    missing = status["cycles_not_loaded"]
    if not missing:
        return []
    return [
        f"Not final: {', '.join(missing)} not loaded for this gas day as of the last scrape "
        f"({status['last_scraped_utc']} UTC). A later cycle can change these figures."
    ]


def _utilization_pct(capacity: float | None, scheduled: float | None) -> float | None:
    """D-010 as a percentage. None when it cannot be evaluated, never 0 or infinity."""
    if capacity is None or scheduled is None or capacity == 0:
        return None
    return round(100 * scheduled / capacity, 2)


def _reading(row: Row) -> Row:
    """The published figures of one posting, with the names the tools use."""
    capacity, scheduled = row["operating_capacity"], row["scheduled_quantity"]
    return {
        "cycle": CYCLES[row["cycle_id"]],
        "operating_capacity": capacity,
        "scheduled_quantity": scheduled,
        "operationally_available": row["operationally_available"],
        "utilization_pct": _utilization_pct(capacity, scheduled),
    }


def _unit(rows: list[Row]) -> str:
    units = sorted({row["meas_basis_desc"] for row in rows if row["meas_basis_desc"]})
    return ", ".join(units) or "not published by this pipeline"


def list_locations(
    conn: psycopg.Connection,
    pipeline: str,
    direction: Direction | None = None,
    search: str | None = None,
    limit: int = 50,
) -> Row:
    found = resolve_pipeline(conn, pipeline)
    rows = _rows(
        conn,
        """
        SELECT loc, max(loc_name) AS loc_name,
               array_agg(DISTINCT loc_qti ORDER BY loc_qti) AS loc_qtis,
               max(eff_gas_day) AS last_gas_day,
               count(*) OVER () AS total
        FROM pipeline.flow_raw
        WHERE tsp = %(tsp)s
          AND loc_qti IN ('RPQ', 'DPQ')
          AND (%(loc_qti)s::text IS NULL OR loc_qti = %(loc_qti)s)
          AND (%(search)s::text IS NULL OR loc = %(search)s
               OR strpos(lower(loc_name), lower(%(search)s)) > 0)
        GROUP BY loc
        ORDER BY max(loc_name), loc
        LIMIT %(limit)s
        """,
        {
            "tsp": found["tsp"],
            "loc_qti": LOC_QTI[direction] if direction else None,
            "search": (search or "").strip() or None,
            "limit": limit,
        },
    )
    total = rows[0]["total"] if rows else 0
    return {
        "pipeline": found["tsp_name"],
        "latest_gas_day_loaded": found["last_gas_day"],
        "total_matching": total,
        "returned": len(rows),
        "locations": [
            {
                "location": row["loc"],
                "name": row["loc_name"],
                "directions": [DIRECTION[code] for code in row["loc_qtis"]],
                "last_gas_day": row["last_gas_day"],
            }
            for row in rows
        ],
        "notes": [f"Only {len(rows)} of {total} are listed; narrow it with `search`."]
        if total > len(rows)
        else [],
    }


def get_capacity(
    conn: psycopg.Connection, pipeline: str, location: str, gas_day: date, direction: Direction
) -> Row:
    found = resolve_pipeline(conn, pipeline)
    place = _resolve_location(conn, found["tsp"], location)
    loc_qti = LOC_QTI[direction]
    if loc_qti not in place["loc_qtis"]:
        others = ", ".join(DIRECTION.get(code, str(code)) for code in place["loc_qtis"])
        raise NoAnswerError(
            f"{place['loc']} {place['loc_name']} has no {direction} postings, only: {others}."
        )
    status = _day_status(conn, found["tsp"], loc_qti, gas_day)
    postings = _rows(
        conn,
        """
        SELECT cycle_id, operating_capacity, scheduled_quantity, operationally_available,
               meas_basis_desc
        FROM pipeline.flow_raw
        WHERE tsp = %(tsp)s AND loc = %(loc)s AND loc_qti = %(loc_qti)s
          AND eff_gas_day = %(gas_day)s AND cycle_id BETWEEN 0 AND 5
        ORDER BY cycle_id DESC
        """,
        {"tsp": found["tsp"], "loc": place["loc"], "loc_qti": loc_qti, "gas_day": gas_day},
    )
    if not postings:
        raise NoAnswerError(
            f"{place['loc']} {place['loc_name']} has no {direction} posting for gas day {gas_day}, "
            "although other locations do."
        )
    notes = _status_notes(status)
    if postings[0]["cycle_id"] == 0:
        notes.append("This is Criterion's own estimate; no pipeline cycle is loaded.")
    return {
        "pipeline": found["tsp_name"],
        "latest_gas_day_loaded": found["last_gas_day"],
        "location": place["loc"],
        "name": place["loc_name"],
        "direction": direction,
        "gas_day": gas_day,
        "unit": _unit(postings),
        "latest": _reading(postings[0]),
        "earlier_cycles": [_reading(row) for row in postings[1:]],
        "data_status": status,
        "notes": notes,
    }


def most_constrained(
    conn: psycopg.Connection,
    pipeline: str,
    gas_day: date,
    direction: Direction,
    limit: int = 10,
) -> Row:
    found = resolve_pipeline(conn, pipeline)
    loc_qti = LOC_QTI[direction]
    status = _day_status(conn, found["tsp"], loc_qti, gas_day)
    rows = _rows(
        conn,
        """
        WITH latest AS (
            SELECT DISTINCT ON (loc)
                   loc, loc_name, cycle_id, operating_capacity, scheduled_quantity,
                   operationally_available, meas_basis_desc
            FROM pipeline.flow_raw
            WHERE tsp = %(tsp)s AND loc_qti = %(loc_qti)s AND eff_gas_day = %(gas_day)s
              AND cycle_id BETWEEN 0 AND 5 AND loc IS NOT NULL
            ORDER BY loc, cycle_id DESC
        ),
        recent AS (
            SELECT loc,
                   count(DISTINCT operating_capacity) > 1
                   AND bool_and(operating_capacity IS NOT DISTINCT FROM scheduled_quantity)
                       AS capacity_follows_scheduled
            FROM pipeline.flow_raw
            WHERE tsp = %(tsp)s AND loc_qti = %(loc_qti)s
              AND eff_gas_day BETWEEN %(first_day)s AND %(gas_day)s
              AND cycle_id BETWEEN 1 AND 5
            GROUP BY loc
        )
        SELECT latest.*, coalesce(recent.capacity_follows_scheduled, false)
                   AS capacity_follows_scheduled
        FROM latest LEFT JOIN recent USING (loc)
        ORDER BY scheduled_quantity / NULLIF(operating_capacity, 0) DESC NULLS LAST,
                 operating_capacity DESC NULLS LAST, scheduled_quantity DESC NULLS LAST, loc
        """,
        {
            "tsp": found["tsp"],
            "loc_qti": loc_qti,
            "gas_day": gas_day,
            "first_day": gas_day - timedelta(days=MATCH_DAYS - 1),
        },
    )
    full, following, below, zero_capacity, unrated = [], [], [], [], 0
    for row in rows:
        capacity, scheduled = row["operating_capacity"], row["scheduled_quantity"]
        if capacity is not None and scheduled is not None and capacity > 0:
            if scheduled < capacity:
                below.append(row)
            else:
                (following if row["capacity_follows_scheduled"] else full).append(row)
        else:
            unrated += 1
            if capacity == 0 and scheduled:
                zero_capacity.append(row)

    def group(members: list[Row]) -> Row:
        points = [
            {"location": row["loc"], "name": row["loc_name"], **_reading(row)}
            for row in members[:limit]
        ]
        return {"count": len(members), "shown": len(points), "points": points}

    notes = _status_notes(status)
    if len(full) + len(following) > 1:
        notes.append(
            f"{len(full) + len(following)} points are at or above 100 %. Points with equal "
            "utilization are tied: they are listed by operating capacity, largest first, and "
            "that order does not mean one is more constrained than another."
        )
    if following:
        notes.append(
            f"At {len(following)} of them (group at_100_pct_capacity_follows_scheduled) the posted "
            f"capacity changed within the last {MATCH_DAYS} gas days and equalled the scheduled "
            "quantity in every cycle. Their 100 % may be how the pipeline posts them, not a "
            "bottleneck. For the other points at 100 % the data does not show this pattern, "
            "which does not prove that they are real bottlenecks."
        )
    if zero_capacity:
        notes.append(
            f"{len(zero_capacity)} points have scheduled gas but a posted capacity of 0. "
            "Utilization is undefined there, so they are listed separately and not ranked."
        )
    return {
        "pipeline": found["tsp_name"],
        "latest_gas_day_loaded": found["last_gas_day"],
        "direction": direction,
        "gas_day": gas_day,
        "unit": _unit(rows),
        "ranked_by": "utilization_pct = 100 * scheduled_quantity / operating_capacity, "
        "latest cycle of the gas day",
        "points_total": len(rows),
        "points_rated": len(full) + len(following) + len(below),
        "points_not_rated": unrated,
        "at_or_above_100_pct": group(full),
        "at_100_pct_capacity_follows_scheduled": group(following),
        "below_100_pct": group(below),
        "zero_capacity_with_scheduled_gas": group(zero_capacity),
        "data_status": status,
        "notes": notes,
    }
