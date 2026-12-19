-- Part 2, Task 3: corrected version of the AI-written query.
--
-- Intent kept: the latest utilization per location over the last 3 gas days.
-- Problems in the original, each demonstrated in ai_query_review_demos.sql:
--   P1  window anchored to CURRENT_DATE: 0 rows on any data not from this week
--   P2  ">= CURRENT_DATE - 3" spans 4 past days and has no upper bound
--   P3  operating_capacity / scheduled_quantity errors when scheduled = 0
--   P4  the ratio is inverted (capacity / scheduled)
--   P5  DISTINCT ON (loc, eff_gas_day) keeps one direction and drops the other
--   P6  ties on the ORDER BY make the surviving row depend on storage order
--   P7  cycle_id DESC lets a NULL (sorted first) or unknown cycle_id win
--   P8  tsp is missing from the key, so pipelines sharing a loc code collapse
--   P9  (judgment) only the computed available is shown, not the posted one
--   P10 (judgment) CURRENT_DATE depends on the session's TimeZone
--
-- Choices the original leaves open (docs/DECISIONS.md D-009 to D-011):
--   * "Last 3 gas days" = the 3 calendar gas days ending at the latest
--     eff_gas_day in the table: [anchor - 2, anchor], both ends included.
--     The anchor is one value for the whole table, not per pipeline, so a
--     pipeline that stopped posting shows up as missing, not as stale days
--     that look current. Days with no rows stay absent; nothing is filled in.
--     To anchor to today instead, replace the `params` CTE (see D-009).
--   * Utilization = scheduled_quantity / operating_capacity, as a ratio
--     (0.52 = 52 %). NULL when capacity is 0 or NULL ("not evaluated"),
--     never an error. Values above 1 (over-scheduled) are shown, not clamped.
--   * Grain = one row per pipeline (tsp), location, direction (loc_qti) and
--     gas day. Receipt and delivery are different capacities with different
--     utilization, so neither may be dropped.
--   * "Latest" uses the same rules as 02_latest_value.sql: pipeline cycles in
--     posting order Timely(1) < Evening(2) < ID1(3) < ID2(4) < ID3(5); the
--     Criterion Estimate (0) only when no pipeline cycle exists; unknown or
--     NULL cycles never take part; ties broken by scrape_date, load_date,
--     then flow_uuid so the result is deterministic.
--   * Both the posted operationally_available and the computed
--     capacity - scheduled are returned, so a disagreement is visible
--     (03_quality_checks.sql check R1 reports it).

WITH params AS (
    -- One anchor for the whole table. NULL on an empty table -> no rows.
    SELECT max(eff_gas_day)     AS window_end,
           max(eff_gas_day) - 2 AS window_start
    FROM pipeline.flow_raw
),

cycle_order (cycle_id, posting_rank, is_estimate) AS (
    -- Posting order by cycle_id, never by cycle_desc text (same as 02).
    VALUES (1::smallint, 1, false),   -- Timely
           (2::smallint, 2, false),   -- Evening
           (3::smallint, 3, false),   -- ID1
           (4::smallint, 4, false),   -- ID2
           (5::smallint, 5, false),   -- ID3
           (0::smallint, 0, true)     -- Criterion Estimate (fallback only)
),

candidates AS (
    SELECT f.*,
           c.posting_rank,
           c.is_estimate,
           p.window_start,
           p.window_end
    FROM pipeline.flow_raw f
    JOIN cycle_order c ON c.cycle_id = f.cycle_id      -- drops NULL/unknown cycles
    CROSS JOIN params p
    WHERE f.loc     IS NOT NULL
      AND f.loc_qti IS NOT NULL
      AND f.eff_gas_day BETWEEN p.window_start AND p.window_end
),

ranked AS (
    SELECT cand.*,
           row_number() OVER (
               PARTITION BY cand.tsp, cand.loc, cand.loc_qti, cand.eff_gas_day
               ORDER BY cand.is_estimate  ASC,              -- pipeline before estimate
                        cand.posting_rank DESC,             -- latest cycle
                        cand.scrape_date  DESC NULLS LAST,  -- re-post: latest scrape
                        cand.load_date    DESC NULLS LAST,
                        cand.flow_uuid    ASC               -- deterministic last resort
           ) AS pick_rank
    FROM candidates cand
)

SELECT tsp,
       tsp_name,
       loc,
       loc_name,
       loc_qti                                           AS direction,
       eff_gas_day,
       cycle_id,
       cycle_desc,
       is_estimate                                       AS used_estimate,
       operating_capacity,
       scheduled_quantity,
       scheduled_quantity / NULLIF(operating_capacity, 0) AS utilization,
       operationally_available                           AS posted_available,
       operating_capacity - scheduled_quantity           AS calc_available,
       window_start,
       window_end,
       flow_uuid                                         AS source_flow_uuid
FROM ranked
WHERE pick_rank = 1
ORDER BY tsp, loc, eff_gas_day, loc_qti DESC;
