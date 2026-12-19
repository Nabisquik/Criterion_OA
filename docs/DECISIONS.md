# Design decisions

One entry per decision. Keep each short: context, options considered, choice, why.
These feed the README and the review call.

<!-- Template
## D-NNN: Title
- **Status:** open | decided
- **Context:**
- **Options:**
- **Decision:**
- **Why:**
-->

## D-001: Where the Part 2 sample data lives
- **Status:** decided
- **Context:** `00_sample_flow_records.sql` (provided as `sample_flow_records.sql`;
  renamed only, content unchanged) inserts Blue Lake rows into
  `pipeline.flow_raw`, the same table Part 1 loads and Part 3 syncs to
  Snowflake. Mixing them would put sample rows in "production".
- **Options:**
  a) Load into the same table; filter by `tsp_name` where needed.
  b) Load into a separate database (e.g. `criterion_sample`) in the same container.
  c) Rewrite the schema name to `sample.flow_raw` on load.
- **Decision:** (b). A separate `criterion_sample` database in the same Postgres
  container. The main database (`POSTGRES_DB`) holds only scraped Part 1 data
  and is the only source for the Part 3 sync.
- **Why:** Isolation is enforced by the database boundary, not by a filter that
  every query and the sync must remember to apply. The sample file is loaded
  unmodified (unlike c), so it stays identical to the provided input.

## D-002: Natural key for idempotent loads (Part 1)
- **Status:** open
- **Context:** `flow_uuid` is random, so it can't detect duplicates on re-run.
- **Candidate key:** tsp + loc + direction (loc_qti) + eff_gas_day + cycle_id
  (+ anything else that makes a row unique on these sites?)
- **Options:** unique constraint + `ON CONFLICT DO UPDATE` / `DO NOTHING`;
  delete-and-reload per (pipeline, gas_day, cycle, direction) in one transaction.
- **Evidence from Part 2:** check I1 in `sql/part2/03_quality_checks.sql`
  already treats tsp + loc + loc_qti + eff_gas_day + cycle_id as unique and
  flags any duplicate. The Blue Lake sample has none (one row per key).
- **Depends on D-003:** if re-posts overwrite, this key can be a unique
  constraint and I1 should always return 0. If re-posts keep history, the key
  needs a version column (for example `scrape_date`), and I1 would flag
  legitimate re-posts. Decide the two together.
- **Decision:**
- **Why:**

## D-003: Re-posted cycles
- **Status:** open
- **Context:** What if a site re-posts the same cycle with changed values? Overwrite,
  or keep history?
- **Already assumed on the read side:** `sql/part2/02_latest_value.sql` resolves
  two rows with the same key and cycle by latest `scrape_date`, then latest
  `load_date`, then lowest `flow_uuid` (NULL timestamps lose), so the latest
  scrape wins. Covered by tests in `tests/part2/test_latest_value.py`. Whether
  the load overwrites or keeps history is still open (see D-002).
- **Decision:**

## D-004: Change tracking for the Snowflake sync (Part 3)
- **Status:** open
- **Options:** high-water mark on an `updated_at` column (maintained by trigger);
  row hash comparison; logical replication / CDC.
- **Decision:**
- **Why:**

## D-005: Deletes in Postgres -> Snowflake
- **Status:** open
- **Options:** soft delete flag; tombstone table; periodic full key reconciliation.
- **Decision:**

## D-006: Source access per site
- **Status:** open
- **Context:** Check DevTools Network tab first: a CSV/JSON download or XHR
  endpoint is sturdier than parsing rendered HTML.
- **AlaTenn:**
- **Tallgrass:**

## D-007: Column mapping per site
- **Status:** open
- Fill in a table: flow_raw column | AlaTenn source | Tallgrass source | notes.

## D-008: Re-running the sample load
- **Status:** decided
- **Context:** The sample file hardcodes `flow_uuid` primary keys, so loading it
  twice into the same database fails with duplicate-key errors.
- **Options:**
  a) `make load-sample` drops and recreates `criterion_sample`, then loads.
  b) Skip the load if `pipeline.flow_raw` already has rows.
- **Decision:** (a). `load-sample` runs `DROP DATABASE IF EXISTS criterion_sample
  WITH (FORCE)`, then `CREATE DATABASE`, then loads the file in one transaction
  with `ON_ERROR_STOP`. No init script creates `criterion_sample`: `load-sample`
  is its single source of truth.
- **Why:** Every run ends in a known state of exactly the source rows. (b) would
  never repair a half-loaded or hand-edited database. The drop is destructive
  but scoped to a throwaway database that holds nothing but the provided input.

## D-009: What "last 3 gas days" is relative to (Part 2, Task 3)
- **Status:** decided
- **Context:** The AI query uses `eff_gas_day >= CURRENT_DATE - 3`. On the
  sample (gas days 2022-12-27/28) that returns 0 rows. It also spans 4 past
  days plus any future-dated day, and moves with the session's time zone
  (demos P1, P2 and P10 in `sql/part2/ai_query_review_demos.sql`).
- **Options:**
  a) Today (`CURRENT_DATE`): the window ends on today's date.
  b) The latest `eff_gas_day` in the table, one anchor for all pipelines.
  c) The latest `eff_gas_day` per pipeline (`tsp`).
  d) The last 3 distinct gas days that have data, rather than calendar days.
- **Decision:** (b). The window is `[max(eff_gas_day) - 2, max(eff_gas_day)]`,
  3 calendar gas days with both ends included, computed once in a `params` CTE
  in `sql/part2/04_corrected_ai_query.sql`. Days with no rows stay absent.
- **Why:**
  - (a) returns nothing on historical data and depends on the client's
    `TimeZone`. A gas day is not a server calendar date either: my
    understanding is that the NAESB gas day runs 9:00 to 9:00 Central, and
    `eff_gas_day_time = '9'` in the sample fits that (to be confirmed).
  - (b) answers "the most recent data we hold" and gives the same result on
    every machine and every run.
  - (c) would show a pipeline that stopped posting weeks ago as if its days
    were current. With (b) that pipeline drops out of the window, so it shows
    as missing.
  - (d) would hide gaps the same way.
  - In production the report probably wants (a) with an explicit gas-day
    clock. Only the `params` CTE has to change for that.

## D-010: Definition of utilization (Part 2, Task 3)
- **Status:** decided
- **Context:** The AI query computes `operating_capacity / scheduled_quantity`.
  That is inverted (1.92 for a point that is 52 % scheduled) and raises
  division by zero on every receipt row in the sample, where scheduled = 0
  (demos P3 and P4).
- **Options:** scheduled / operating capacity; scheduled / design capacity;
  a ratio or a percentage.
- **Decision:** `scheduled_quantity / NULLIF(operating_capacity, 0)` as a ratio
  (0.52 = 52 %). NULL when capacity is 0 or NULL. Values above 1 are shown
  as they are, not clamped.
- **Why:**
  - Operating capacity is what the pipeline says it can move that day. It is
    also the base of `operationally_available`, so utilization and available
    describe the same capacity.
  - Design capacity is a static nameplate number.
  - A ratio avoids the percent-or-fraction ambiguity when results are combined
    downstream.
  - NULL means "cannot be evaluated", so one bad row can't abort the report.
  - A value above 1 (over-scheduled) is a real finding, which check R2 in
    `03_quality_checks.sql` also reports, so hiding it would be wrong.

## D-011: Grain and "latest" rules of the corrected AI query (Part 2, Task 3)
- **Status:** decided
- **Context:** `DISTINCT ON (loc, eff_gas_day) ... ORDER BY cycle_id DESC` has
  four problems:
  - It keeps one direction and drops the other (P5).
  - Which direction survives depends on storage order (P6).
  - A NULL or unknown `cycle_id` wins (P7).
  - Pipelines sharing a `loc` code collapse into one row (P8).
- **Decision:**
  - One row per `tsp, loc, loc_qti, eff_gas_day`.
  - "Latest" uses the same rules as `02_latest_value.sql`: pipeline cycles in
    posting order by `cycle_id`, and the Criterion Estimate only as a fallback.
  - Cycles outside 0-5 are excluded.
  - Ties are broken by `scrape_date`, then `load_date`, then `flow_uuid`.
  - The output adds `tsp`, `direction`, `cycle_id`, `used_estimate`, the
    window bounds and `source_flow_uuid`.
  - Both the posted `operationally_available` and the computed
    `calc_available` are returned.
- **Why:**
  - Receipt and delivery are separate capacities with different utilization
    (0 % and 52 % on 2022-12-27). Merging them, or picking one, misstates the
    location either way.
  - Reusing the Task 1 rules means the two queries can't disagree about what
    "latest" means.
  - Returning only the computed value would hide a pipeline posting that
    disagrees with its own arithmetic; with both columns, the difference shows
    and R1 reports it.
  - Judgment call: per-direction rows are wider than the original "per
    location". If one number per location is wanted, which direction (or what
    combination of the two) to use is a business decision.