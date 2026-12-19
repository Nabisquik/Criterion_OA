-- Part 2, step 1: profile the Blue Lake sample (criterion_sample).
-- Read-only. Describes what is in the data; it does not pass or fail anything.
-- Quality checks, latest-value logic and the AI-query review are in later files.
--
-- Cycle posting order (CLAUDE.md / ASSIGNMENT.md): Timely(1) < Evening(2)
-- < ID1(3) < ID2(4) < ID3(5). cycle_id 0 = Criterion Estimate, shown separately.

\pset null '(null)'
\pset footer on

\echo
\echo '== 1. Overview'
SELECT count(*)                    AS total_rows,
       count(DISTINCT flow_uuid)   AS distinct_flow_uuid,
       count(DISTINCT eff_gas_day) AS distinct_gas_days,
       min(eff_gas_day)            AS min_gas_day,
       max(eff_gas_day)            AS max_gas_day,
       count(DISTINCT loc)         AS distinct_loc,
       count(DISTINCT loc_qti)     AS distinct_loc_qti,
       count(DISTINCT tsp)         AS distinct_tsp
FROM pipeline.flow_raw;

\echo '-- 1b. Distinct values of identifying columns'
SELECT tsp, tsp_short, tsp_name, loc, loc_name, loc_qti, count(*) AS n_rows
FROM pipeline.flow_raw
GROUP BY tsp, tsp_short, tsp_name, loc, loc_name, loc_qti
ORDER BY tsp, loc, loc_qti;

\echo '-- 1c. (cycle_id, cycle_desc) pairs'
SELECT cycle_id, cycle_desc, count(*) AS n_rows
FROM pipeline.flow_raw
GROUP BY cycle_id, cycle_desc
ORDER BY cycle_id NULLS LAST, cycle_desc;

\echo
\echo '== 2. Coverage grid: row count per gas day x direction x cycle (0 = no row)'
WITH gas_days AS (
    SELECT DISTINCT eff_gas_day FROM pipeline.flow_raw
),
directions AS (
    SELECT 'RPQ'::varchar AS loc_qti
    UNION
    SELECT 'DPQ'
    UNION
    SELECT DISTINCT loc_qti FROM pipeline.flow_raw
)
SELECT g.eff_gas_day,
       d.loc_qti                                                          AS direction,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id = 1)                   AS timely_1,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id = 2)                   AS evening_2,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id = 3)                   AS id1_3,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id = 4)                   AS id2_4,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id = 5)                   AS id3_5,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id = 0)                   AS estimate_0,
       count(f.flow_uuid) FILTER (WHERE f.cycle_id IS NULL
                                     OR f.cycle_id NOT BETWEEN 0 AND 5)   AS other_cycle,
       count(f.flow_uuid)                                                 AS total
FROM gas_days g
CROSS JOIN directions d
LEFT JOIN pipeline.flow_raw f
       ON f.eff_gas_day = g.eff_gas_day
      AND f.loc_qti IS NOT DISTINCT FROM d.loc_qti
GROUP BY g.eff_gas_day, d.loc_qti
ORDER BY g.eff_gas_day, d.loc_qti DESC;

\echo
\echo '== 3. Values per row (ordered: gas day, direction, cycle posting order, estimates last)'
SELECT flow_uuid,
       eff_gas_day,
       loc,
       loc_qti,
       cycle_id,
       cycle_desc,
       operating_capacity,
       scheduled_quantity,
       operationally_available,
       operating_capacity - scheduled_quantity                             AS calc_available,
       operationally_available - (operating_capacity - scheduled_quantity) AS diff
FROM pipeline.flow_raw
ORDER BY eff_gas_day, loc_qti DESC, (cycle_id = 0), cycle_id;

\echo
\echo '== 4. Identifier and date formats per row (mask: digit -> 9, letter -> A)'
SELECT flow_uuid,
       eff_gas_day,
       cycle_id,
       loc_qti,
       date_cycle_id,
       length(date_cycle_id::text)                                          AS dcid_len,
       nomination_id,
       length(nomination_id)                                                AS nom_len,
       regexp_replace(regexp_replace(nomination_id, '[0-9]', '9', 'g'),
                      '[A-Za-z]', 'A', 'g')                                 AS nom_mask,
       metadata_id,
       post_date,
       post_date - eff_gas_day                                              AS post_minus_gas_day,
       post_time,
       file_name,
       regexp_replace(regexp_replace(file_name, '[0-9]', '9', 'g'),
                      '[A-Za-z]', 'A', 'g')                                 AS file_mask,
       scrape_date,
       load_date
FROM pipeline.flow_raw
ORDER BY eff_gas_day, loc_qti DESC, (cycle_id = 0), cycle_id;
