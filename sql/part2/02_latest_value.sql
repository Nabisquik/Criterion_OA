-- Part 2, Task 1: latest posted value per location, direction and gas day.
--
-- Rules (docs/ASSIGNMENT.md Part 2; CLAUDE.md "Domain rules"):
--   * Cycles post in this order within a gas day:
--       Timely (1) < Evening (2) < ID1 (3) < ID2 (4) < ID3 (5).
--     A later cycle supersedes an earlier one.
--   * cycle_id = 0 ("Criterion Estimate") is our own estimate, not a pipeline
--     posting. Use it only when no pipeline cycle exists for that
--     location / direction / gas day.
--   * Direction is loc_qti: 'RPQ' = receipt, 'DPQ' = delivery.
--
-- Grain of the result: one row per (tsp, loc, loc_qti, eff_gas_day).
--   tsp is part of the key because a loc code is only unique within a
--   pipeline. Two pipelines could reuse the same loc number.
--
-- Pick order within a key (first row wins):
--   1. Pipeline postings before Criterion Estimates.
--   2. Latest cycle in posting order (posting_rank DESC).
--   3. Tie-break for two rows with the same key AND cycle (for example a cycle
--      the site re-posted and we scraped again):
--        a. latest scrape_date: the most recent read of the source is the
--           pipeline's current posting for that cycle;
--        b. latest load_date: same scrape time, so take the later load;
--        c. flow_uuid ascending: no business meaning, but it makes the
--           result deterministic, so reruns always return the same row.
--      Timestamps sort NULLS LAST, so a row with an unknown time never beats
--      one with a known time.
--      post_date/post_time are not used: post_date is date-only and
--      post_time is NULL on every pipeline row in the sample.
--
-- Rows not eligible (left to the quality checks in 03_quality_checks.sql):
--   * cycle_id not in the cycle_order list below (unknown or NULL cycle):
--     it can't be placed in posting order, so it is never guessed into one.
--   * NULL loc, loc_qti or eff_gas_day: a "latest value" for an unknown
--     location, direction or day is meaningless.
--
-- Audit columns: picked flow_uuid, cycle_id/cycle_desc, post_date/post_time,
-- scrape_date, plus how many candidate and pipeline rows the key had.

WITH cycle_order (cycle_id, posting_rank, is_estimate) AS (
    -- Posting order defined by cycle_id, never by cycle_desc text.
    VALUES (1::smallint, 1, false),   -- Timely
           (2::smallint, 2, false),   -- Evening
           (3::smallint, 3, false),   -- ID1
           (4::smallint, 4, false),   -- ID2
           (5::smallint, 5, false),   -- ID3
           (0::smallint, 0, true)     -- Criterion Estimate (fallback only)
),

candidates AS (
    -- Rows that can take part in the pick, tagged with their posting rank.
    SELECT f.*,
           c.posting_rank,
           c.is_estimate
    FROM pipeline.flow_raw f
    JOIN cycle_order c ON c.cycle_id = f.cycle_id
    WHERE f.loc         IS NOT NULL
      AND f.loc_qti     IS NOT NULL
      AND f.eff_gas_day IS NOT NULL
),

ranked AS (
    SELECT cand.*,
           row_number() OVER pick                                AS pick_rank,
           count(*)     OVER per_key                             AS candidate_rows,
           count(*) FILTER (WHERE NOT cand.is_estimate) OVER per_key AS pipeline_rows
    FROM candidates cand
    WINDOW per_key AS (PARTITION BY cand.tsp, cand.loc, cand.loc_qti, cand.eff_gas_day),
           pick    AS (per_key
                       ORDER BY cand.is_estimate    ASC,              -- 1. pipeline first
                                cand.posting_rank   DESC,             -- 2. latest cycle
                                cand.scrape_date    DESC NULLS LAST,  -- 3a.
                                cand.load_date      DESC NULLS LAST,  -- 3b.
                                cand.flow_uuid      ASC)              -- 3c.
)

SELECT tsp,
       tsp_name,
       loc,
       loc_name,
       loc_qti                  AS direction,
       eff_gas_day,
       operating_capacity,
       scheduled_quantity,
       operationally_available,
       -- audit columns
       cycle_id,
       cycle_desc,
       is_estimate              AS used_estimate,
       post_date,
       post_time,
       scrape_date,
       candidate_rows,
       pipeline_rows,
       flow_uuid                AS source_flow_uuid
FROM ranked
WHERE pick_rank = 1
ORDER BY tsp, loc, eff_gas_day, loc_qti DESC;
