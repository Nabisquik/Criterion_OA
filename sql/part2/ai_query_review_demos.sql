-- Part 2, Task 3: demonstrations of the problems in the AI-written query.
--
-- Each block shows one problem as wrong output, an error or missing rows,
-- against criterion_sample. The corrected query is 04_corrected_ai_query.sql.
--
-- This file is deliberately NOT named 0N_*.sql, so `make part2` does not run
-- it: demo P3 raises an error on purpose. Run it without ON_ERROR_STOP:
--   make load-sample
--   docker compose exec -T db sh -c 'psql -X -U "$POSTGRES_USER" -d criterion_sample' \
--     < sql/part2/ai_query_review_demos.sql
--
-- Demos that need extra rows add them inside BEGIN ... ROLLBACK, so the
-- sample is unchanged afterwards (the last statement re-counts it: 15).
--
-- The original query, for reference:
--   SELECT DISTINCT ON (loc, eff_gas_day)
--     loc, loc_name, eff_gas_day, cycle_desc,
--     operating_capacity / scheduled_quantity AS utilization,
--     operating_capacity - scheduled_quantity AS calc_available
--   FROM pipeline.flow_raw
--   WHERE eff_gas_day >= CURRENT_DATE - 3
--   ORDER BY loc, eff_gas_day, cycle_id DESC;
--
-- To isolate one problem at a time, later demos replace CURRENT_DATE with the
-- latest gas day in the data (DATE '2022-12-28') and fix only the problems
-- already shown.

\pset null '(null)'

\echo '== P1. Window is anchored to the wall clock: the query returns 0 rows'
SELECT DISTINCT ON (loc, eff_gas_day)
  loc, loc_name, eff_gas_day, cycle_desc,
  operating_capacity / scheduled_quantity AS utilization,
  operating_capacity - scheduled_quantity AS calc_available
FROM pipeline.flow_raw
WHERE eff_gas_day >= CURRENT_DATE - 3
ORDER BY loc, eff_gas_day, cycle_id DESC;

SELECT CURRENT_DATE              AS today,
       CURRENT_DATE - 3          AS window_starts,
       max(eff_gas_day)          AS latest_gas_day_in_data,
       count(*)                  AS rows_in_table
FROM pipeline.flow_raw;


\echo '== P2. ">= anchor - 3" keeps 4 past gas days, plus any future-dated one'
-- Which gas days pass the predicate when the anchor is 2022-12-28?
SELECT d::date                                   AS gas_day,
       d::date >= DATE '2022-12-28' - 3          AS passes_ai_filter
FROM generate_series(DATE '2022-12-23', DATE '2022-12-30', interval '1 day') AS d
ORDER BY d;


\echo '== P3. Division by zero aborts the whole query once the window has data'
-- Same query, only the anchor moved to the data. Receipt rows have
-- scheduled_quantity = 0, so this raises ERROR: division by zero.
-- P1 hides this: with 0 rows in the window, the division never runs.
SELECT DISTINCT ON (loc, eff_gas_day)
  loc, loc_name, eff_gas_day, cycle_desc,
  operating_capacity / scheduled_quantity AS utilization,
  operating_capacity - scheduled_quantity AS calc_available
FROM pipeline.flow_raw
WHERE eff_gas_day >= DATE '2022-12-28' - 3
ORDER BY loc, eff_gas_day, cycle_id DESC;

SELECT count(*) AS rows_with_zero_scheduled
FROM pipeline.flow_raw
WHERE scheduled_quantity = 0;


\echo '== P4. Ratio is inverted: capacity / scheduled, not scheduled / capacity'
SELECT flow_uuid, loc_qti, eff_gas_day, cycle_desc,
       operating_capacity, scheduled_quantity,
       operating_capacity / scheduled_quantity  AS ai_utilization,
       scheduled_quantity / operating_capacity  AS scheduled_share_of_capacity
FROM pipeline.flow_raw
WHERE scheduled_quantity > 0
ORDER BY eff_gas_day, cycle_id DESC
LIMIT 3;


\echo '== P5. DISTINCT ON (loc, eff_gas_day) drops a direction: 2 rows instead of 4'
-- Division guarded only so the query can run (P3); everything else as written.
SELECT DISTINCT ON (loc, eff_gas_day)
  loc, eff_gas_day, cycle_desc, loc_qti AS direction_not_in_ai_output,
  operating_capacity / NULLIF(scheduled_quantity, 0) AS utilization
FROM pipeline.flow_raw
WHERE eff_gas_day >= DATE '2022-12-28' - 3
ORDER BY loc, eff_gas_day, cycle_id DESC;

-- The location/direction/day combinations that exist:
SELECT loc, eff_gas_day, loc_qti, max(cycle_id) AS latest_cycle_id
FROM pipeline.flow_raw
GROUP BY loc, eff_gas_day, loc_qti
ORDER BY loc, eff_gas_day, loc_qti DESC;


\echo '== P6. Ties on the ORDER BY: which direction survives depends on row order'
-- Every winning sort key is shared by two rows (RPQ and DPQ):
SELECT loc, eff_gas_day, cycle_id, count(*) AS rows_tied, string_agg(loc_qti, ',') AS directions
FROM pipeline.flow_raw f
WHERE cycle_id = (SELECT max(cycle_id) FROM pipeline.flow_raw g
                  WHERE g.loc = f.loc AND g.eff_gas_day = f.eff_gas_day)
GROUP BY loc, eff_gas_day, cycle_id
ORDER BY eff_gas_day;

-- The same 15 rows, stored in two different physical orders. Identical data,
-- different answers: the pick depends on storage order (which changes with
-- UPDATEs, VACUUM, reloads or a different plan), not on the data.
BEGIN;
CREATE TEMP TABLE stored_rpq_first ON COMMIT DROP AS
    SELECT * FROM pipeline.flow_raw ORDER BY loc_qti DESC, eff_gas_day, cycle_id;
CREATE TEMP TABLE stored_dpq_first ON COMMIT DROP AS
    SELECT * FROM pipeline.flow_raw ORDER BY loc_qti ASC,  eff_gas_day, cycle_id;

SELECT 'rpq_first' AS storage_order, * FROM (
    SELECT DISTINCT ON (loc, eff_gas_day) loc, eff_gas_day, cycle_desc, loc_qti
    FROM stored_rpq_first
    WHERE eff_gas_day >= DATE '2022-12-28' - 3
    ORDER BY loc, eff_gas_day, cycle_id DESC) a
UNION ALL
SELECT 'dpq_first', * FROM (
    SELECT DISTINCT ON (loc, eff_gas_day) loc, eff_gas_day, cycle_desc, loc_qti
    FROM stored_dpq_first
    WHERE eff_gas_day >= DATE '2022-12-28' - 3
    ORDER BY loc, eff_gas_day, cycle_id DESC) b;
ROLLBACK;


\echo '== P7. cycle_id DESC puts NULL first and trusts any cycle_id'
-- Add two rows for 12-28 delivery: one with NULL cycle_id, one with an
-- unknown cycle_id 9. Postgres sorts NULL first under DESC by default.
BEGIN;
CREATE TEMP TABLE extra ON COMMIT DROP AS
SELECT * FROM pipeline.flow_raw
WHERE flow_uuid = 'd6bfa7cc-eebc-49d6-84c6-90178c3fbab5';      -- 12-28 DPQ ID1

UPDATE extra SET flow_uuid = gen_random_uuid(), cycle_id = NULL,
                 cycle_desc = '(null cycle)', scheduled_quantity = 999999;
INSERT INTO pipeline.flow_raw SELECT * FROM extra;

UPDATE extra SET flow_uuid = gen_random_uuid(), cycle_id = 9,
                 cycle_desc = '(unknown cycle 9)', scheduled_quantity = 888888;
INSERT INTO pipeline.flow_raw SELECT * FROM extra;

SELECT DISTINCT ON (loc, eff_gas_day)
  loc, eff_gas_day, cycle_id, cycle_desc, loc_qti, scheduled_quantity
FROM pipeline.flow_raw
WHERE eff_gas_day >= DATE '2022-12-28' - 3
ORDER BY loc, eff_gas_day, cycle_id DESC;
ROLLBACK;


\echo '== P8. No tsp in DISTINCT ON: the same loc code on two pipelines collapses'
-- Add one row from a second pipeline that reuses loc 542526.
BEGIN;
CREATE TEMP TABLE extra ON COMMIT DROP AS
SELECT * FROM pipeline.flow_raw
WHERE flow_uuid = 'bdb79b0a-f6ba-46af-b024-68a271e01930';      -- 12-27 RPQ ID3

UPDATE extra SET flow_uuid = gen_random_uuid(), tsp = 'OTHER-TSP',
                 tsp_name = 'Another Pipeline', loc_name = 'Other location',
                 scheduled_quantity = 250000;
INSERT INTO pipeline.flow_raw SELECT * FROM extra;

-- Two pipelines have data for 2022-12-27; the AI query returns one row for it.
SELECT DISTINCT ON (loc, eff_gas_day)
  loc, loc_name, eff_gas_day, cycle_desc, tsp AS tsp_not_in_ai_output
FROM pipeline.flow_raw
WHERE eff_gas_day >= DATE '2022-12-28' - 3
ORDER BY loc, eff_gas_day, cycle_id DESC;
ROLLBACK;


\echo '== P9 (judgment). calc_available replaces the published value'
-- If the pipeline's posted operationally_available disagrees with
-- capacity - scheduled, the AI query shows only its own arithmetic and the
-- posted number is gone from the result.
BEGIN;
UPDATE pipeline.flow_raw SET operationally_available = 600000
WHERE flow_uuid = 'd6bfa7cc-eebc-49d6-84c6-90178c3fbab5';      -- 12-28 DPQ ID1

SELECT DISTINCT ON (loc, eff_gas_day)
  loc, eff_gas_day, cycle_desc, loc_qti,
  operating_capacity - scheduled_quantity AS calc_available,
  operationally_available                 AS published_not_in_ai_output
FROM pipeline.flow_raw
WHERE eff_gas_day = DATE '2022-12-28' AND loc_qti = 'DPQ'
ORDER BY loc, eff_gas_day, cycle_id DESC;
ROLLBACK;


\echo '== P10 (judgment). CURRENT_DATE follows the session time zone'
-- The same instant gives a different window depending on the client's
-- TimeZone setting (these two zones are 25 hours apart).
BEGIN;
SET LOCAL TIME ZONE 'Pacific/Pago_Pago';
SELECT current_setting('TimeZone') AS tz, CURRENT_DATE AS today, CURRENT_DATE - 3 AS window_starts;
SET LOCAL TIME ZONE 'Pacific/Kiritimati';
SELECT current_setting('TimeZone') AS tz, CURRENT_DATE AS today, CURRENT_DATE - 3 AS window_starts;
ROLLBACK;


\echo '== Sample unchanged after the demos'
SELECT count(*) AS rows FROM pipeline.flow_raw;
