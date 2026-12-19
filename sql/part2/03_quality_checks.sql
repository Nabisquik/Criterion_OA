-- Part 2, Task 2: data-quality checks on pipeline.flow_raw.
--
-- Output: every finding from every check, in one shape:
--     check_name | record_key | detail
--   record_key is the flow_uuid for row-level checks, or the grouping key
--   (for example 'tsp=..|loc=..|dir=..|day=..') for group-level checks.
--   All three columns are text, by explicit casts in every branch and in
--   every unpivot (VALUES) list, so a change to a source column's type
--   (for example nomination_id becoming uuid) cannot break the UNION ALL.
--   tests/part2/test_quality_checks.py checks this contract.
-- A second result, the summary, lists EVERY check with its finding count,
-- including the ones with 0 findings, so a check that ran clean can be told
-- apart from a check that did not run.
--
-- The findings are built once in a session-local TEMP VIEW (gone when the
-- session ends) and read twice. Nothing in pipeline.* is modified.
--
-- ---------------------------------------------------------------------------
-- Float comparison (R1, R2)
--   The quantity columns are double precision. Whole numbers are exact in a
--   double up to 2^53, so integer quantities subtract exactly. Fractional
--   values (for example 0.1 + 0.2) are not, so an exact '<>' could flag
--   rounding noise. Both checks therefore compare against an ABSOLUTE
--   tolerance, params.tol = 0.001 (units of the quantity columns). At
--   magnitudes up to about 1e9 the double rounding error is about 1e-7, far
--   below 0.001, and 0.001 is far below any real discrepancy in a gas
--   quantity. The tolerance is defined once, in params.
--
-- NULL and NaN handling: no failure is allowed to vanish
--   * R1/R2: '=' and '>' with a NULL operand yield NULL, which a WHERE
--     clause treats as false, so the row would silently pass. Instead, a row
--     whose inputs are NULL or non-finite is reported under the same check
--     as "not evaluated", naming the bad input. A row is never silently
--     skipped.
--   * Postgres sorts NaN above every number, so 'NaN > x' is TRUE and
--     'Infinity - Infinity' is NaN. Non-finite inputs are therefore tested
--     explicitly before any arithmetic, not left to the comparison.
--   * Anti-joins use NOT EXISTS, never NOT IN: 'x NOT IN (subquery)' returns
--     no rows at all if the subquery yields a NULL, which would hide every
--     missing cycle.
--   * R4 treats a blank string ('' or only whitespace) as missing as well as
--     NULL.
--   * The consistency checks (C*) compare only values that are present. A
--     NULL there means "not published" (CLAUDE.md: unpublished columns stay
--     NULL). Required columns that are missing are R4's job.
--   * Duplicate checks (R3, I1) GROUP BY non-NULL keys only. GROUP BY would
--     lump all NULLs into one fake "duplicate"; those rows are reported by
--     R4 instead.
--
-- Key columns (R4). Agreed before writing the check:
--   tsp, loc, loc_qti, eff_gas_day, cycle_id
--       natural key: without them a row cannot be placed or deduplicated.
--       tsp is required on its own because 02_latest_value partitions on it.
--   operating_capacity, scheduled_quantity, operationally_available
--       the measures: the reason the row exists.
--   nomination_id
--       the source row identifier: a NULL would escape the duplicate check R3.
--   Not key: flow_uuid (PK, already NOT NULL), and descriptive or audit
--   columns (loc_name, cycle_desc, post_date and so on).
--
-- Expected set for R5 (gas days missing a cycle or a direction):
--   gas days  = every calendar day from min to max eff_gas_day of the
--               location's PIPELINE (tsp), generated, so a day with no rows at
--               all is caught. The range is per pipeline, not global:
--               pipelines scraped over different date ranges must not flag
--               each other, while a location that misses a day its own
--               pipeline posted (leading, middle or trailing) is still caught.
--               Limitation: a whole pipeline missing its first or last day is
--               not visible here; that needs the run's expected window (Part 1);
--   cycles    = 1..5 (Timely, Evening, ID1, ID2, ID3; posting order per
--               CLAUDE.md). Estimates (cycle 0) never satisfy the expectation;
--   directions = RPQ and DPQ when every row of the location has
--               flow_short = 'BD'. For any other flow_short the expected
--               directions are not defined (decision pending), so the
--               location is reported as unchecked rather than guessed.
--
-- Check list:
--   R1-R5 required by the assignment
--   I1-I5 integrity     C1-C3 consistency     P1-P3 provenance/timing
-- ---------------------------------------------------------------------------

CREATE OR REPLACE TEMP VIEW qc_findings AS
WITH
params AS (
    SELECT 0.001::double precision                               AS tol,
           ARRAY['NaN', 'Infinity', '-Infinity']::double precision[] AS non_finite
),

-- Posting order and the observed cycle_desc codes. The codes TIM/EVE/ID1/ID2/
-- ID3/'Criterion Estimate' come from the sample (01_profile, section 1c);
-- they are observations, not a spec.
cycle_map (cycle_id, cycle_name, expected_desc, is_pipeline) AS (
    VALUES (1::smallint, 'Timely',  'TIM', true),
           (2::smallint, 'Evening', 'EVE', true),
           (3::smallint, 'ID1',     'ID1', true),
           (4::smallint, 'ID2',     'ID2', true),
           (5::smallint, 'ID3',     'ID3', true),
           (0::smallint, 'Criterion Estimate', 'Criterion Estimate', false)
),

-- Direction columns that should agree with loc_qti. Values observed in the
-- sample (RPQ: loc_qti_id 1, 'Receipt Location'; DPQ: 2, 'Delivery Location').
direction_map (loc_qti, loc_qti_id, loc_qti_short, loc_purp_desc) AS (
    VALUES ('RPQ', 1::smallint, 'RPQ', 'Receipt Location'),
           ('DPQ', 2::smallint, 'DPQ', 'Delivery Location')
),

-- One row per flow_raw row, with finite/non-NULL flags for the measures used
-- in arithmetic.
base AS (
    SELECT f.*,
           (f.operating_capacity      IS NOT NULL AND f.operating_capacity      <> ALL (p.non_finite)) AS oc_ok,
           (f.scheduled_quantity      IS NOT NULL AND f.scheduled_quantity      <> ALL (p.non_finite)) AS sq_ok,
           (f.operationally_available IS NOT NULL AND f.operationally_available <> ALL (p.non_finite)) AS oa_ok
    FROM pipeline.flow_raw f
    CROSS JOIN params p
),

-- Names any NULL or non-finite measure, for the "not evaluated" findings.
bad_inputs AS (
    SELECT b.flow_uuid,
           concat_ws(', ',
               CASE WHEN NOT b.oc_ok THEN 'operating_capacity='      || coalesce(b.operating_capacity::text, 'NULL') END,
               CASE WHEN NOT b.sq_ok THEN 'scheduled_quantity='      || coalesce(b.scheduled_quantity::text, 'NULL') END,
               CASE WHEN NOT b.oa_ok THEN 'operationally_available=' || coalesce(b.operationally_available::text, 'NULL') END
           ) AS listing
    FROM base b
),

-- R1: operationally_available <> operating_capacity - scheduled_quantity
r1 AS (
    SELECT 'R1 available_mismatch'::text AS check_name,
           b.flow_uuid::text             AS record_key,
           CASE
             WHEN NOT (b.oc_ok AND b.sq_ok AND b.oa_ok)
               THEN 'not evaluated: ' || bi.listing
             ELSE format('operationally_available=%s but operating_capacity - scheduled_quantity=%s (diff %s, tolerance %s)',
                         b.operationally_available,
                         b.operating_capacity - b.scheduled_quantity,
                         b.operationally_available - (b.operating_capacity - b.scheduled_quantity),
                         p.tol)
           END::text AS detail
    FROM base b
    JOIN bad_inputs bi USING (flow_uuid)
    CROSS JOIN params p
    WHERE NOT (b.oc_ok AND b.sq_ok AND b.oa_ok)
       OR abs(b.operationally_available - (b.operating_capacity - b.scheduled_quantity)) > p.tol
),

-- R2: scheduled_quantity > operating_capacity
r2 AS (
    SELECT 'R2 scheduled_exceeds_capacity',
           b.flow_uuid::text,
           CASE
             WHEN NOT (b.oc_ok AND b.sq_ok)
               THEN 'not evaluated: ' || concat_ws(', ',
                      CASE WHEN NOT b.oc_ok THEN 'operating_capacity=' || coalesce(b.operating_capacity::text, 'NULL') END,
                      CASE WHEN NOT b.sq_ok THEN 'scheduled_quantity=' || coalesce(b.scheduled_quantity::text, 'NULL') END)
             ELSE format('scheduled_quantity=%s exceeds operating_capacity=%s by %s',
                         b.scheduled_quantity, b.operating_capacity,
                         b.scheduled_quantity - b.operating_capacity)
           END
    FROM base b
    CROSS JOIN params p
    WHERE NOT (b.oc_ok AND b.sq_ok)
       OR b.scheduled_quantity - b.operating_capacity > p.tol
),

-- R3: duplicate nomination_id (exact match; whitespace variants are C3's job)
r3 AS (
    SELECT 'R3 duplicate_nomination_id',
           b.nomination_id::text,
           format('%s rows share this nomination_id: %s',
                  count(*), string_agg(b.flow_uuid::text, ', ' ORDER BY b.flow_uuid))
    FROM base b
    WHERE b.nomination_id IS NOT NULL
    GROUP BY b.nomination_id
    HAVING count(*) > 1
),

-- R4: missing (NULL or blank) values in key columns
r4 AS (
    SELECT 'R4 missing_key_value',
           b.flow_uuid::text,
           k.col || CASE WHEN k.val IS NULL THEN ' is NULL' ELSE ' is blank' END
    FROM base b
    CROSS JOIN LATERAL (VALUES
        ('tsp',                     b.tsp::text),
        ('loc',                     b.loc::text),
        ('loc_qti',                 b.loc_qti::text),
        ('eff_gas_day',             b.eff_gas_day::text),
        ('cycle_id',                b.cycle_id::text),
        ('operating_capacity',      b.operating_capacity::text),
        ('scheduled_quantity',      b.scheduled_quantity::text),
        ('operationally_available', b.operationally_available::text),
        ('nomination_id',           b.nomination_id::text)
    ) AS k(col, val)
    WHERE k.val IS NULL OR btrim(k.val) = ''
),

-- R5 inputs: locations, the generated gas-day range, the expected directions
locations AS (
    SELECT b.tsp, b.loc,
           array_agg(DISTINCT coalesce(b.flow_short::text, '(null)') ORDER BY coalesce(b.flow_short::text, '(null)')) AS flow_shorts
    FROM base b
    WHERE b.tsp IS NOT NULL AND b.loc IS NOT NULL
    GROUP BY b.tsp, b.loc
),
gas_days AS (
    -- One generated calendar range per pipeline (see header).
    SELECT r.tsp, d::date AS gas_day
    FROM (SELECT tsp, min(eff_gas_day) AS lo, max(eff_gas_day) AS hi
          FROM base
          WHERE tsp IS NOT NULL
          GROUP BY tsp) r
    CROSS JOIN LATERAL generate_series(r.lo, r.hi, interval '1 day') AS d
),
expected_dir_day AS (
    SELECT l.tsp, l.loc, d.loc_qti, g.gas_day
    FROM locations l
    CROSS JOIN (VALUES ('RPQ'), ('DPQ')) AS d(loc_qti)
    JOIN gas_days g ON g.tsp = l.tsp
    WHERE l.flow_shorts = ARRAY['BD']
),
pipeline_rows AS (
    SELECT b.tsp, b.loc, b.loc_qti, b.eff_gas_day, b.cycle_id
    FROM base b
    JOIN cycle_map c ON c.cycle_id = b.cycle_id AND c.is_pipeline
),

-- R5a: a location whose expected directions are not defined
r5_unknown AS (
    SELECT 'R5 direction_expectation_unknown',
           format('tsp=%s|loc=%s', l.tsp, l.loc),
           format('flow_short values %s: expected directions are defined only for flow_short = ''BD''; gas days for this location were NOT checked for missing cycles or directions',
                  l.flow_shorts)
    FROM locations l
    WHERE l.flow_shorts <> ARRAY['BD']
),

-- R5b: expected direction with no pipeline cycle at all on that gas day
r5_direction AS (
    SELECT 'R5 missing_direction',
           format('tsp=%s|loc=%s|dir=%s|day=%s', e.tsp, e.loc, e.loc_qti, e.gas_day),
           'no pipeline cycle posted for this direction and gas day'
           || CASE WHEN EXISTS (SELECT 1 FROM base b
                                WHERE b.tsp = e.tsp AND b.loc = e.loc AND b.loc_qti = e.loc_qti
                                  AND b.eff_gas_day = e.gas_day AND b.cycle_id = 0)
                   THEN ' (a Criterion Estimate row exists)' ELSE ' (no estimate either)' END
    FROM expected_dir_day e
    WHERE NOT EXISTS (SELECT 1 FROM pipeline_rows p
                      WHERE p.tsp = e.tsp AND p.loc = e.loc AND p.loc_qti = e.loc_qti
                        AND p.eff_gas_day = e.gas_day)
),

-- R5c: direction present on that day, but a specific pipeline cycle missing.
-- (A fully missing direction is reported once by R5b, not 5 times here.)
r5_cycle AS (
    SELECT 'R5 missing_cycle',
           format('tsp=%s|loc=%s|dir=%s|day=%s|cycle=%s', e.tsp, e.loc, e.loc_qti, e.gas_day, c.cycle_id),
           format('cycle %s (%s) not posted; pipeline cycles present: %s',
                  c.cycle_id, c.cycle_name,
                  (SELECT string_agg(p.cycle_id::text, ',' ORDER BY p.cycle_id)
                   FROM pipeline_rows p
                   WHERE p.tsp = e.tsp AND p.loc = e.loc AND p.loc_qti = e.loc_qti
                     AND p.eff_gas_day = e.gas_day))
    FROM expected_dir_day e
    CROSS JOIN cycle_map c
    WHERE c.is_pipeline
      AND EXISTS     (SELECT 1 FROM pipeline_rows p
                      WHERE p.tsp = e.tsp AND p.loc = e.loc AND p.loc_qti = e.loc_qti
                        AND p.eff_gas_day = e.gas_day)
      AND NOT EXISTS (SELECT 1 FROM pipeline_rows p
                      WHERE p.tsp = e.tsp AND p.loc = e.loc AND p.loc_qti = e.loc_qti
                        AND p.eff_gas_day = e.gas_day AND p.cycle_id = c.cycle_id)
),

-- I1: duplicate natural key (02_latest_value's tie-break would silently pick one)
i1 AS (
    SELECT 'I1 duplicate_natural_key',
           format('tsp=%s|loc=%s|dir=%s|day=%s|cycle=%s', b.tsp, b.loc, b.loc_qti, b.eff_gas_day, b.cycle_id),
           format('%s rows for one tsp/loc/direction/gas day/cycle: %s',
                  count(*), string_agg(b.flow_uuid::text, ', ' ORDER BY b.flow_uuid))
    FROM base b
    WHERE b.tsp IS NOT NULL AND b.loc IS NOT NULL AND b.loc_qti IS NOT NULL
      AND b.eff_gas_day IS NOT NULL AND b.cycle_id IS NOT NULL
    GROUP BY b.tsp, b.loc, b.loc_qti, b.eff_gas_day, b.cycle_id
    HAVING count(*) > 1
),

-- I2: cycle_id outside the known list (02_latest_value excludes these rows)
i2 AS (
    SELECT 'I2 unknown_cycle_id',
           b.flow_uuid::text,
           format('cycle_id=%s (cycle_desc=%L) is not in 0..5; it cannot be placed in posting order and is excluded from 02_latest_value',
                  b.cycle_id, b.cycle_desc)
    FROM base b
    WHERE b.cycle_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM cycle_map c WHERE c.cycle_id = b.cycle_id)
),

-- I3: loc_qti not exactly 'RPQ' or 'DPQ' (no trimming or case folding)
i3 AS (
    SELECT 'I3 unknown_direction',
           b.flow_uuid::text,
           format('loc_qti=%L is not exactly ''RPQ'' or ''DPQ''', b.loc_qti)
    FROM base b
    WHERE b.loc_qti IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM direction_map d WHERE d.loc_qti = b.loc_qti)
),

-- I4/I5 input: every capacity and quantity column, unpivoted
quantities AS (
    SELECT b.flow_uuid, q.col, q.val
    FROM base b
    CROSS JOIN LATERAL (VALUES
        ('design_capacity',         b.design_capacity),
        ('operating_capacity',      b.operating_capacity),
        ('scheduled_quantity',      b.scheduled_quantity),
        ('operationally_available', b.operationally_available),
        ('unsubscribed_capacity',   b.unsubscribed_capacity),
        ('no_notice_quantity',      b.no_notice_quantity),
        ('storage_capacity',        b.storage_capacity),
        ('storage_quantity',        b.storage_quantity)
    ) AS q(col, val)
    WHERE q.val IS NOT NULL          -- NULL = not published; required ones are R4's job
),

-- I4: negative capacity or quantity (never negative per CLAUDE.md)
i4 AS (
    SELECT 'I4 negative_quantity', q.flow_uuid::text, format('%s=%s is negative', q.col, q.val)
    FROM quantities q CROSS JOIN params p
    WHERE q.val < 0 AND q.val <> ALL (p.non_finite)
),

-- I5: NaN / Infinity in a capacity or quantity
i5 AS (
    SELECT 'I5 non_finite_quantity', q.flow_uuid::text, format('%s=%s is not a finite number', q.col, q.val)
    FROM quantities q CROSS JOIN params p
    WHERE q.val = ANY (p.non_finite)
),

-- C1: cycle_desc disagrees with cycle_id (only when cycle_desc is published)
c1 AS (
    SELECT 'C1 cycle_desc_mismatch',
           b.flow_uuid::text,
           format('cycle_id=%s has cycle_desc=%L, expected %L', b.cycle_id, b.cycle_desc, c.expected_desc)
    FROM base b
    JOIN cycle_map c ON c.cycle_id = b.cycle_id
    WHERE b.cycle_desc IS NOT NULL AND b.cycle_desc <> c.expected_desc
),

-- C2: other direction columns disagree with loc_qti (only when published)
c2 AS (
    SELECT 'C2 direction_columns_disagree',
           b.flow_uuid::text,
           format('loc_qti=%L but %s', b.loc_qti, concat_ws(', ',
               CASE WHEN b.loc_qti_id    IS NOT NULL AND b.loc_qti_id    <> d.loc_qti_id
                    THEN format('loc_qti_id=%s (expected %s)', b.loc_qti_id, d.loc_qti_id) END,
               CASE WHEN b.loc_qti_short IS NOT NULL AND b.loc_qti_short <> d.loc_qti_short
                    THEN format('loc_qti_short=%L (expected %L)', b.loc_qti_short, d.loc_qti_short) END,
               CASE WHEN b.loc_purp_desc IS NOT NULL AND b.loc_purp_desc <> d.loc_purp_desc
                    THEN format('loc_purp_desc=%L (expected %L)', b.loc_purp_desc, d.loc_purp_desc) END))
    FROM base b
    JOIN direction_map d ON d.loc_qti = b.loc_qti
    WHERE (b.loc_qti_id    IS NOT NULL AND b.loc_qti_id    <> d.loc_qti_id)
       OR (b.loc_qti_short IS NOT NULL AND b.loc_qti_short <> d.loc_qti_short)
       OR (b.loc_purp_desc IS NOT NULL AND b.loc_purp_desc <> d.loc_purp_desc)
),

-- C3: leading/trailing whitespace in varchar identifier and label columns.
-- char(n) columns (tsp_short, loc_qti_short) are excluded: Postgres pads and
-- ignores trailing spaces in char(n) by definition.
c3 AS (
    SELECT 'C3 untrimmed_text', b.flow_uuid::text,
           format('%s=%L has leading or trailing whitespace', t.col, t.val)
    FROM base b
    CROSS JOIN LATERAL (VALUES
        ('tsp', b.tsp::text), ('tsp_name', b.tsp_name::text),
        ('nomination_id', b.nomination_id::text), ('metadata_id', b.metadata_id::text),
        ('cycle_desc', b.cycle_desc::text), ('loc', b.loc::text),
        ('loc_name', b.loc_name::text), ('loc_zone', b.loc_zone::text),
        ('flow_short', b.flow_short::text), ('loc_qti', b.loc_qti::text),
        ('loc_purp_desc', b.loc_purp_desc::text)
    ) AS t(col, val)
    WHERE t.val ~ '^\s|\s$'
),

-- P1: NULL scrape_date (02_latest_value's tie-break relies on it)
p1 AS (
    SELECT 'P1 missing_scrape_date', b.flow_uuid::text,
           format('scrape_date is NULL (cycle_id=%s, loc_qti=%s, eff_gas_day=%s)', b.cycle_id, b.loc_qti, b.eff_gas_day)
    FROM base b
    WHERE b.scrape_date IS NULL
),

-- P2: a later pipeline cycle scraped before an earlier cycle (same key, same day)
p2 AS (
    SELECT 'P2 cycle_scraped_out_of_order', later.flow_uuid::text,
           format('cycle %s scraped %s, before cycle %s (%s) scraped %s',
                  later.cycle_id, later.scrape_date, earlier.cycle_id, earlier.flow_uuid, earlier.scrape_date)
    FROM base later
    JOIN base earlier
      ON  earlier.tsp = later.tsp AND earlier.loc = later.loc
      AND earlier.loc_qti = later.loc_qti AND earlier.eff_gas_day = later.eff_gas_day
      AND earlier.cycle_id < later.cycle_id
    WHERE earlier.cycle_id BETWEEN 1 AND 5
      AND later.cycle_id   BETWEEN 1 AND 5
      AND later.scrape_date < earlier.scrape_date
),

-- P3: different pipeline cycles of one key/day share an identical scrape_date
p3 AS (
    SELECT 'P3 shared_scrape_timestamp',
           format('tsp=%s|loc=%s|dir=%s|day=%s', b.tsp, b.loc, b.loc_qti, b.eff_gas_day),
           format('cycles %s share scrape_date %s: %s',
                  string_agg(b.cycle_id::text, ',' ORDER BY b.cycle_id), b.scrape_date,
                  string_agg(b.flow_uuid::text, ', ' ORDER BY b.cycle_id))
    FROM base b
    WHERE b.cycle_id BETWEEN 1 AND 5 AND b.scrape_date IS NOT NULL
    GROUP BY b.tsp, b.loc, b.loc_qti, b.eff_gas_day, b.scrape_date
    HAVING count(DISTINCT b.cycle_id) > 1
)

SELECT * FROM r1
UNION ALL SELECT * FROM r2
UNION ALL SELECT * FROM r3
UNION ALL SELECT * FROM r4
UNION ALL SELECT * FROM r5_unknown
UNION ALL SELECT * FROM r5_direction
UNION ALL SELECT * FROM r5_cycle
UNION ALL SELECT * FROM i1
UNION ALL SELECT * FROM i2
UNION ALL SELECT * FROM i3
UNION ALL SELECT * FROM i4
UNION ALL SELECT * FROM i5
UNION ALL SELECT * FROM c1
UNION ALL SELECT * FROM c2
UNION ALL SELECT * FROM c3
UNION ALL SELECT * FROM p1
UNION ALL SELECT * FROM p2
UNION ALL SELECT * FROM p3;

-- Catalog of every check, in report order. The summary FULL JOINs to it, so a
-- check name in the findings that is missing from the catalog (a typo) shows
-- up as UNCATALOGUED instead of being silently dropped.
CREATE OR REPLACE TEMP VIEW qc_catalog (ord, check_name, description) AS
VALUES ( 1, 'R1 available_mismatch',           'operationally_available <> operating_capacity - scheduled_quantity (tolerance 0.001), or not evaluable'),
       ( 2, 'R2 scheduled_exceeds_capacity',   'scheduled_quantity > operating_capacity (tolerance 0.001), or not evaluable'),
       ( 3, 'R3 duplicate_nomination_id',      'same nomination_id on more than one row'),
       ( 4, 'R4 missing_key_value',            'NULL or blank in a key column'),
       ( 5, 'R5 direction_expectation_unknown','location whose expected directions are undefined (not checked)'),
       ( 6, 'R5 missing_direction',            'expected direction with no pipeline cycle on a gas day'),
       ( 7, 'R5 missing_cycle',                'expected pipeline cycle (1-5) not posted for a direction/gas day'),
       ( 8, 'I1 duplicate_natural_key',        'more than one row per tsp/loc/direction/gas day/cycle'),
       ( 9, 'I2 unknown_cycle_id',             'cycle_id not in 0..5'),
       (10, 'I3 unknown_direction',            'loc_qti not exactly RPQ or DPQ'),
       (11, 'I4 negative_quantity',            'negative capacity or quantity'),
       (12, 'I5 non_finite_quantity',          'NaN or Infinity in a capacity or quantity'),
       (13, 'C1 cycle_desc_mismatch',          'cycle_desc disagrees with cycle_id'),
       (14, 'C2 direction_columns_disagree',   'loc_qti_id / loc_qti_short / loc_purp_desc disagree with loc_qti'),
       (15, 'C3 untrimmed_text',               'leading/trailing whitespace in a text column'),
       (16, 'P1 missing_scrape_date',          'scrape_date is NULL'),
       (17, 'P2 cycle_scraped_out_of_order',   'later cycle scraped before an earlier cycle'),
       (18, 'P3 shared_scrape_timestamp',      'different cycles share one scrape_date');

\echo
\echo '== Findings (every row = one failure)'
SELECT f.check_name, f.record_key, f.detail
FROM qc_findings f
LEFT JOIN qc_catalog c USING (check_name)
ORDER BY c.ord NULLS FIRST, f.record_key;

\echo '== Summary (every check, including those with 0 findings)'
SELECT coalesce(c.check_name, f.check_name || '  <-- UNCATALOGUED') AS check_name,
       count(f.check_name)                                         AS findings,
       c.description
FROM qc_catalog c
FULL JOIN qc_findings f USING (check_name)
GROUP BY c.ord, c.check_name, f.check_name, c.description
ORDER BY c.ord NULLS FIRST;
