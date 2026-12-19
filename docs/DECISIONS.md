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
- **Decision:**
- **Why:**

## D-003: Re-posted cycles
- **Status:** open
- **Context:** What if a site re-posts the same cycle with changed values? Overwrite,
  or keep history?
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