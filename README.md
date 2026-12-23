# Data Engineering Pipeline OA

This README covers Design, Decisions, and outputs with the answers assignment README questions. Setup to run is in SETUP.md

## Overview

```
 AlaTenn (JSON) ──────┐
                      ├─> Part 1: scraper ─> Postgres flow_raw ─┬─> Part 3: sync ─> Snowflake ─> customers
 Tallgrass (file) ────┘                                         │
                                                                └─> Part 4: MCP server ─> AI assistant

 Blue Lake sample ─> separate Postgres database ─> Part 2: quality checks and queries
```

Three ideas run through all four parts:

- **One key per row.** Pipeline, location, direction, gas day and cycle identify a row
  everywhere: in Postgres, in the sync and in Snowflake. This is what makes re-runs safe.
- **Match the source.** Values are stored as the site posts them. What a site does not
  publish stays NULL.
- **Fail loudly.** Errors are logged and give a non-zero exit code.

## Part 1: scraper

```
fetch ─> save raw file ─> parse ─> normalize ─> validate ─> load into flow_raw
└──── one adapter per site ────┘   └────────── shared by all sites ─────────┘
                                                   │
                                                   ├─> rejects.csv  (not loaded)
                                                   └─> flags.csv    (loaded, but unusual)
```

| Decision | Why |
|---|---|
| **AlaTenn through its JSON endpoint, Tallgrass through its file download** (D-006) | Both are sturdier than reading the page's HTML. Tallgrass needs a headless browser only to get past its bot check |
| **One small adapter per site, everything else shared** | A third pipeline means one new adapter and its registration, not a new scraper |
| **Raw files are saved before parsing and never overwritten** (D-013) | Every row can be traced to its source file, and a run can be reloaded without asking the site again |
| **Load with an upsert on the key** (D-002, D-003) | Running twice creates no duplicates. A revised posting updates the row in place, and an unchanged one writes nothing |
| **Reject the impossible, flag the unusual** (D-014) | A negative capacity cannot be real, so it is rejected. AlaTenn really does post scheduled gas above capacity, so that is loaded and flagged |
| **Fill a column only from something the site publishes or we requested** (D-007) | A wrong value is worse than a missing one |
| **A failed unit does not stop the others** (D-018) | One site being down must not cost the other site's data. The exit code still reports it |

### Mapping choices (D-007)

A column is filled only from something the site publishes (in each row, or once on
the page), or from the request that produced the file. Everything else stays NULL: a wrong value is worse than a missing
one. "Request" below means the gas day, cycle and direction we asked the site for.
The evidence behind the less obvious choices is in [D-007](docs/DECISIONS.md).

**Columns we fill**

| `flow_raw` column | AlaTenn | Tallgrass | Reason |
|---|---|---|---|
| `tsp` | `TspDunsNo` | `TSP_DUNS_NO` | The pipeline's DUNS number, the same kind of ID the Part 2 sample uses |
| `tsp_name` | `TspNm` | `TSP_NM` | As published |
| `cycle_id` | `CycleId` | `CYCLE_ID` | Both sites number Intraday 3 as 6; we store 5 so cycles sort in posting order (D-016) |
| `cycle_desc` | from the cycle | from the cycle | `TIM`, `EVE`, `ID1`, `ID2`, `ID3`, as in the sample. The sites word them differently |
| `eff_gas_day` | `GasDay` | `GAS_DAY` | Date part |
| `eff_gas_day_time` | `EffDate` | NULL | Hour the cycle takes effect (9, 14, 18 or 22). The Tallgrass file has no such field |
| `end_eff_gas_day` | `EffDateTo` | NULL | Date part. Not in the Tallgrass file; gas day + 1 would be our calculation, not a posting |
| `post_date`, `post_time` | `PostDate` | `POST_DT`, `POST_TM` | As published, in the site's local time |
| `loc`, `loc_name` | `LocId`, `LocNm` | `LOC_ID`, `LOC_NM` | As published |
| `loc_segment` | NULL | `LOC_GRP_ID` | Tallgrass's page shows this field as "Loc Segment". AlaTenn publishes no segment |
| `loc_zone` | `ZoneNm` | NULL | Mapped, but AlaTenn has left it blank on every row so far. Not in the Tallgrass file |
| `loc_purp_desc` | `LocPurpDescr` | from the request | The Tallgrass file does not say whether a row is receipt or delivery: that is a choice on the page |
| `loc_qti` | `LocQtyTypeCode` | from the request | `RPQ` = receipt, `DPQ` = delivery. An AlaTenn row must match the request or it is rejected |
| `loc_qti_desc` | `LocQtyTypeDescr` | page label | Tallgrass prints it next to the receipt/delivery choice, in the same words AlaTenn uses. Checked every run |
| `meas_basis_desc` | `MeasBasisDescr` | page label | `MMBtu`. Tallgrass's page says "Million BTU's (displayed as Dth)", the same unit. The run stops if that label changes |
| `it_desc` | `ItIndDescr` | `IT_IND` | `Yes` if some capacity in use is interruptible. Tallgrass's `Y`/`N` is converted using the NAESB code table |
| `design_capacity` | `DesignCapQty` | `CAP_QTY` | Tallgrass's page shows `CAP_QTY` as "Design Capacity" |
| `operating_capacity` | `OprCapQty` | `OP_CAP_QTY` | As published |
| `scheduled_quantity` | `TotalSchdQty` | `NET_SCHD_QTY` | Tallgrass's available equals capacity minus this field on every row. Its `SCHD_QTY` is always 0 (D-015) |
| `operationally_available` | `OprAvailCapQty` | `OPER_AVAIL_CAP_QTY` | The posted figure, never recalculated |
| `unsubscribed_capacity` | NULL | `UNSUB_QTY` | Not in the AlaTenn data; the site has a separate page for it, which we don't scrape |
| `bidirectional` | NULL | `BI_DI` | Not in the AlaTenn data |
| `scrape_date` | fetch time | fetch time | Set by the pipeline, in UTC |
| `file_name` | raw file path | raw file path | Set by the pipeline, so every row can be traced to its source file |
| `flow_uuid`, `load_date` | database default | database default | Row ID and load time |


## Main code

The important files, in the order they are used. All paths are under `src/criterion_pipeline/`.

| File | Its job | Main function |
|---|---|---|
| `run.py` | Runs every step in order and keeps one failure from stopping the rest | `run` |
| `gasday.py` | Works out the last 3 gas days (a gas day starts at 9:00 Central) | `gas_day_window` |
| `adapters/alatenn.py` | Gets AlaTenn's data from its JSON endpoint and reads it | `parse_postings` |
| `adapters/tallgrass.py` | Gets Tallgrass's file through a headless browser and reads it | `parse_download` |
| `storage.py` | Saves the raw files, rejects, flags and run summary | `RunDir` |
| `normalize.py` | Maps each site's fields to the `flow_raw` columns | `normalize` |
| `validate.py` | Rejects impossible rows and flags unusual ones | `validate` |
| `load.py` | Loads rows into Postgres without creating duplicates | `upsert` |

### Outside `src/`

| File | Its job |
|---|---|
| `db/init/01_flow_raw.sql` | Creates the `flow_raw` table, copied unchanged from the assignment |
| `db/init/02_flow_raw_natural_key.sql` | Adds the unique key that makes duplicates impossible |
| `scripts/probe.py` | Early exploration of both sites. Not used by the pipeline |
| `scripts/capture_fixtures.py` | Saved the real site responses that the tests use. Already run once |

## Tests

134 test cases in `tests/part1/`. They never contact the live sites. The adapter, validation and
load tests use real responses saved in `tests/fixtures/`, and their expected values were read from
those files by eye. The runner tests use a made-up site.

| Test file | Cases | What it tests | Code covered |
|---|---:|---|---|
| `test_config.py` | 8 | Settings are read correctly, and bad ones are refused | `config.py` |
| `test_gasday.py` | 14 | The right gas days are picked | `gasday.py` |
| `test_alatenn.py` | 15 | AlaTenn responses are read and mapped correctly | `adapters/alatenn.py`, `normalize.py` |
| `test_tallgrass.py` | 36 | Tallgrass files are read and mapped correctly | `adapters/tallgrass.py`, `normalize.py` |
| `test_validate.py` | 33 | Bad rows are rejected, unusual ones flagged | `validate.py`, `normalize.py` |
| `test_load.py` | 11 | Loading is safe to repeat, on a real Postgres | `load.py`, `02_flow_raw_natural_key.sql` |
| `test_run.py` | 17 | The whole run: files, failures, exit codes, logs | `run.py`, `storage.py`, `log.py` |
| `helpers.py` | | Not a test: loads fixtures and builds requests and rows for the others | |

### README question: how would you find out the morning a site changes its layout, and what would you do?

**How I would find out.** The run is built to fail loudly rather than load wrong data:

1. **Layout check at the start of each pipeline.** Before any data request, the
   AlaTenn adapter compares the site's cycle list, and the Tallgrass adapter
   compares the form's cycle options, Receipt/Delivery options, unit label and Download button,
   with what the adapter was written for. A difference stops that pipeline with
   `SchemaDriftError`.
2. **Column check on every response.** A renamed or missing field fails the unit
   before a single row is mapped. HTML where data was expected is reported as a
   block page.
3. **The data must be what was asked for.** Rows for another gas day, cycle or
   direction are rejected; AlaTenn's row count is checked against the site's own
   `Total`; a response identical to an earlier one is failed (D-019).
4. **Reject-rate limit and the Timely rule.** A unit with more than 20 % rejects,
   or an empty Timely cycle, is a failure.

Any of these gives exit code `1` and an `ERROR` line naming the pipeline, gas day,
cycle and direction, and the other pipeline still loads. In production the
scheduler alerts on the non-zero exit; `manifest.json` gives a monitor the counts
per unit, so a quieter change (row count per cycle dropping well below the usual
8 / 62 / 73 / 246) can be alerted on too. That last check is not built here.

**What I would do.**

1. Open the failed unit's raw file. It was saved before parsing, so the evidence of
   what the site sent that morning is already on disk.
2. Fix the adapter: the site's fields are declared in one `SiteSpec`, so a renamed
   column is a one-line change. Add the new response as a fixture with a test.
3. `make replay RUN=<run_id>` to load that morning's saved responses through the
   fixed code, without asking the site again. For cycles that were never fetched,
   `make run ARGS="--as-of <time>"` backfills.

Nothing wrong reaches the table in the meantime: a failed unit loads no rows, and
yesterday's rows for other cycles stay as they were.

## Part 2: data quality and the AI query

```
sample file ─> criterion_sample ─┬─> latest value per location, direction and gas day
                                 ├─> 18 quality checks
                                 └─> corrected version of the AI's query
```

| Decision | Why |
|---|---|
| **The sample has its own database** (D-001) | Sample rows can never mix with scraped data or reach Snowflake |
| **"Latest" goes by cycle order, not by scrape time** (D-011) | Later cycles replace earlier ones. In the sample, two cycles share one scrape time, so time cannot order them |
| **Criterion's own estimate is only a fallback** | A real pipeline posting always wins over an estimate |
| **Utilization is scheduled / operating capacity** (D-010) | The AI's query had it upside down. It is empty when capacity is 0, so one row cannot stop the report |
| **Receipt and delivery stay separate** (D-011) | They are different capacities. The AI's query kept one and silently dropped the other |
| **"Last 3 gas days" ends at the newest day in the data** (D-009) | Using today's date returns nothing on historical data |

As written, the query returns **no rows at all** on this sample. Once its dates are fixed,
it stops with a **division by zero** error. The other problems only show after that.

## Main code

All paths are under `sql/part2/`. `make part2` loads the sample and runs files 01 to 04 in order.

| File | Its job |
|---|---|
| `00_sample_flow_records.sql` | The Blue Lake sample from the assignment, 15 rows |
| `01_profile.sql` | Describes the sample. Passes or fails nothing |
| `02_latest_value.sql` | Task 1: the latest value per location, direction and gas day |
| `03_quality_checks.sql` | Task 2: 18 quality checks, each listed even when it finds nothing |
| `04_corrected_ai_query.sql` | Task 3: the AI's query with its mistakes fixed |
| `ai_query_review_demos.sql` | Task 3: shows each mistake in the AI's query. Run by hand |

## Tests

78 test cases in `tests/part2/`, on a real Postgres. Expected values were worked out by hand from
the rules, not copied from the queries' output.

| Test file | Cases | What it tests | Main cases |
|---|---:|---|---|
| `test_latest_value.py` | 18 | `02_latest_value.sql` picks the right row | The latest cycle wins, whatever the insert order. An estimate is used only when no pipeline cycle exists. Ties are settled the same way every time. Pipelines and directions are never mixed. Unknown cycles and rows with a missing key are left out |
| `test_quality_checks.py` | 56 | `03_quality_checks.sql` finds what it should, and nothing else | Clean data gives no findings. Each of the 18 checks is triggered by breaking one thing. Near misses, such as rounding noise, are not reported. A gas day with no rows at all is still noticed |
| `test_sample_golden.py` | 4 | Files 01 to 03 on the real sample | 15 rows load, the profile runs, and the latest values and findings match the answers worked out by hand |
| `helpers.py` | | Not a test: builds valid rows for the others to break | |

**Not covered by automated tests:** `04_corrected_ai_query.sql`. It was checked by running it on
the sample.

For the main quality checks listed in the assignment, it's all in  sql/part2/03_quality_checks.sql.
| Requirement | Check | Lines | Condition | Found in sample |
|---|---|---|---|---:|
| `operationally_available` does not equal `operating_capacity - scheduled_quantity` | **R1** `available_mismatch` | [130-148](sql/part2/03_quality_checks.sql#L130-L148) | Difference is more than 0.001 | 0 |
| `scheduled_quantity` is greater than `operating_capacity` | **R2** `scheduled_exceeds_capacity` | [150-167](sql/part2/03_quality_checks.sql#L150-L167) | Scheduled is above capacity by more than 0.001 | 0 |
| Duplicate `nomination_id` values | **R3** `duplicate_nomination_id` | [169-179](sql/part2/03_quality_checks.sql#L169-L179) | Same ID on more than one row | 0 |
| Missing values in key columns | **R4** `missing_key_value` | [181-199](sql/part2/03_quality_checks.sql#L181-L199) | NULL or blank in any of 9 columns | 0 |
| Gas days missing a direction | **R5** `missing_direction` | [241-254](sql/part2/03_quality_checks.sql#L241-L254) | An expected direction has no pipeline cycles that day | 0 |
| Gas days missing a cycle | **R5** `missing_cycle` | [256-276](sql/part2/03_quality_checks.sql#L256-L276) | The direction was posted, but a cycle from 1 to 5 is absent | 7 |

**The seven missing cycles** (one location, both directions):

- **2022-12-27: Timely is missing for both directions, and Evening for delivery.** Later
  cycles of that day exist, so these are real gaps in our data. The sample cannot tell
  whether the pipeline skipped them or our scrape did. The latest value is not affected,
  but a report comparing cycles would be.
- **2022-12-28: ID2 and ID3 are missing for both directions.** The last scrape was at 11:35
  that day, so they were probably just not posted yet. The latest value for this day is
  therefore not final.

I added 11 checks beyond the required ones, for example negative quantities, unknown
cycles and duplicate keys. Two of them found something:

- **Trailing space:** `loc_zone` is `'FS '` in all 15 rows, so a filter on `'FS'` finds
  nothing. Trim it when loading.
- **Shared scrape time:** on 2022-12-27, ID2 and ID3 carry the same `scrape_date` in both
  directions (2 findings). They were probably fetched together, so that timestamp cannot
  show which cycle came first. The queries order by cycle, not by time.

A row with a NULL or NaN quantity is reported as "not evaluated". It never passes silently.

| # | Problem | Effect on the results |
|---|---|---|
| 1 | The window starts from `CURRENT_DATE` | 0 rows on any data that is not from this week |
| 2 | `>= CURRENT_DATE - 3` has no end date | Covers 4 gas days instead of 3, plus any future ones |
| 3 | Divides by `scheduled_quantity` | One row with nothing scheduled stops the whole query; 8 of the 15 rows are like that |
| 4 | Utilization is upside down (capacity / scheduled) | 52 % full shows as 1.92, and emptier points look busier |
| 5 | Direction is not in `DISTINCT ON` | Returns 2 rows instead of 4: receipt or delivery is dropped, and the output does not say which |
| 6 | Receipt and delivery tie in the `ORDER BY` | Which one is kept depends on how the rows are stored, so the same data can give different answers |
| 7 | `cycle_id DESC` trusts every value | A row with a NULL or unknown cycle beats the real latest one |
| 8 | Pipeline (`tsp`) is not in `DISTINCT ON` | Two pipelines that share a location code merge into one row |
| 9 | Shows only its own calculated availability | Hides cases where the pipeline posted a different number |
| 10 | `CURRENT_DATE` follows the user's time zone | Two people can get different days from the same query |

**The corrected query** returns one row per pipeline, location, direction and gas day:

| Gas day | Direction | Cycle | Utilization | Posted available | Calculated available |
|---|---|---|---:|---:|---:|
| 2022-12-27 | Receipt | ID3 | 0 | 1,000,000 | 1,000,000 |
| 2022-12-27 | Delivery | ID3 | 0.520417 | 479,583 | 479,583 |
| 2022-12-28 | Receipt | ID1 | 0 | 1,000,000 | 1,000,000 |
| 2022-12-28 | Delivery | ID1 | 0.312328 | 687,672 | 687,672 |

## Part 3: sync to Snowflake

```
read watermark ─> export changed rows ─> upload to staging ─> merge ─> reconcile
 (Snowflake)        (Postgres)            (Snowflake)           │       (compare both sides)
                                                                └─ data and watermark saved
                                                                   in one transaction
```

The watermark is the time up to which every change has already been synced.

**How sent rows are tracked (D-004, D-020).** A Postgres trigger sets `updated_at` when
a business column of a row changes, and only then, so an identical re-scrape is never
sent. Each run exports `watermark < updated_at <= upper bound`. The watermark is stored
in Snowflake and saved in the same transaction as the merge.

**Why no change is lost.** The upper bound is the Postgres clock, read under a brief
`SHARE` lock. The lock waits until no writer is open, so a transaction that commits late
cannot end up behind the watermark. The loader opens its transaction only after the
site has been fetched and parsed, so the wait is short; if the table stays busy the run
gives up after five attempts of 2 s and changes nothing.

**The merge (D-021).** `MERGE_FLOW_RAW` keeps the latest version of each natural key in
staging, updates a row only if one of its 42 value columns `IS DISTINCT FROM` production,
and inserts new rows. It refuses a batch that starts at an outdated watermark or that is
incomplete.

**Safe to re-run (D-022).** Nothing is resumed. A run that dies before the merge commits
leaves the watermark where it was, and the next run exports the same changes again. After
the commit there is nothing left to do.

**Reconciliation (D-024).** Compares every row and business column, not only totals, and
prints counts and totals per pipeline and gas day. Rows changed since the last sync are
`pending`, not errors, until they are older than `SYNC_MAX_LAG_MINUTES` (60). In
production `make reconcile` should also have its own schedule: the check inside
`make sync` cannot report that `make sync` stopped running.

**Logs.** `data/sync/<sync_id>/sync.log` locally, and one row per run in the Snowflake
table `SYNC_RUNS` (window, rows exported, staged, inserted, updated, deleted, status).

| Decision | Why |
|---|---|
| **A database trigger sets `updated_at`** (D-004) | It catches every change, including manual ones, and moves only when the data really changed |
| **The watermark is saved in the same transaction as the merge** (D-020) | A crash cannot leave the data and the watermark disagreeing |
| **A failed run is started again, not resumed** (D-022) | Recovery uses the same code as a normal run, so there is no special path to get wrong |
| **The merge refuses an outdated or incomplete batch** (D-021) | A half-uploaded or competing sync cannot damage the customer table |
| **Reconciliation compares every row, not only totals** (D-024) | Two errors can cancel out in a total. It runs after every `make sync` |
| **Deletes are reported first, then applied as soft deletes** (D-005) | The pipeline never deletes, so a missing row is probably a mistake. A person looks first, and it can be undone |
| **Key-pair login, and a read-only view for customers** (D-025) | There is no password to leak, and customers never see staging or deleted rows |

**Trade-off:** the sync briefly locks the table to be sure no change is missed. That is fine
for one loader. With thousands of constant writers, I would use change data capture (CDC).

## Main code

Python files are under `src/criterion_pipeline/sync/`.

| File | Its job | Main function |
|---|---|---|
| `run.py` | Runs the sync steps in order, logs them and sets the exit code | `sync` |
| `source.py` | Postgres side: finds the rows that changed since the last sync | `upper_bound`, `read_window` |
| `export.py` | Writes those rows to a compressed CSV without changing any value | `write_export` |
| `warehouse.py` | Snowflake side: uploads the file, loads it and calls the merge | `Warehouse` |
| `reconcile.py` | Compares both sides row by row and reports any difference | `reconcile` |
| `columns.py` | The one list of columns that every step uses | |

### Database and scripts

| File | Its job |
|---|---|
| `db/init/03_flow_raw_change_tracking.sql` | Adds `updated_at` and the trigger that moves it only when the data changes |
| `sql/part3/00_setup.sql` | One-time Snowflake setup: warehouse, database, roles and service user |
| `sql/part3/01_tables.sql` | The Snowflake tables, the customer view, and the staging area |
| `sql/part3/02_merge_procedure.sql` | Merges a batch and saves the watermark in one transaction |
| `scripts/verify_sync.py` | Tests the whole sync on a real Snowflake account (`make verify-sync`) |

## Tests

89 test cases in `tests/part3/`. They need Postgres but not Snowflake: a stand-in takes its place.

| Test file | Cases | What it tests | Main cases |
|---|---:|---|---|
| `test_change_tracking.py` | 13 | The `updated_at` trigger | An identical re-scrape does not move it. A changed value moves it for that row only, even when edited by hand. The migration keeps existing rows and can run twice |
| `test_source.py` | 9 | Finding the changed rows | None are lost or sent twice. A slow writer that commits late is not skipped. The sync refuses to start if the trigger is off |
| `test_export.py` | 17 | The CSV keeps every value exact | NULL and an empty string stay different. Quotes, line breaks, accents, long numbers and timestamps survive |
| `test_sync_run.py` | 17 | A whole sync, including crashes | The first run sends everything, the second nothing, and later runs only what changed. A crash after any step loses nothing. A failed step is reported and the next run recovers |
| `test_reconcile.py` | 15 | Comparing the two sides | Two errors that cancel out in the totals are still found. Missing, extra and duplicate rows are named. A recent change counts as pending, and an old one as a failure |
| `test_snowflake_config.py` | 12 | Snowflake settings | Missing settings are named, a bad key is refused, and the key is never shown. Part 1 runs without Snowflake settings |
| `test_snowflake_sql.py` | 6 | The SQL files and `columns.py` agree | Tables, view and merge use every column. This reads the SQL as text and does not run it |

**Checked on a real account instead:** the merge procedure cannot run in `make test`.
`make verify-sync` runs 32 checks against Snowflake, covering updates, deletes, crashes and
repairs. All 32 passed on 2026-12-22.

### README question: what happens when a row is deleted in Postgres, and how should Snowflake handle it?

The incremental sync does not see it. It looks for rows with a new `updated_at`, and a
deleted row has none. The reconciliation check, which runs after every sync, finds it: it
lists keys that exist only in Snowflake, names the gas day and exits non-zero.

A person then decides. Our pipeline never deletes from `flow_raw`; a revised posting
updates the row in place. A delete therefore means a manual fix or a mistake. If it was a
mistake, restore the row in Postgres. If it was intended, `make sync ARGS=--full` sends
the complete set of keys, and the procedure marks every production row that is missing
from it as `IS_DELETED`. Customers read the view `FLOW_RAW_CURRENT`, which hides those rows.

Snowflake uses a soft delete because it keeps the history and can be undone: if the row
returns to Postgres, the next sync clears the flag. Check sync log in data/sync. tests/test_reconcile.py also tests variations of this question in def test_each_kind_of_difference_is_named()

If deletes became routine, a full export each time would be wasteful. I would record them
in a tombstone table with a Postgres `AFTER DELETE` trigger, or use change data capture
(CDC), and send them through the same merge.

### README question: what would change at 500 million rows instead of 50?

The logic would stay: natural key, change-only `updated_at`, and a watermark committed
with the merge. What changes is how much data each step touches.

- **Export:** Postgres `COPY` to many compressed files of 100 to 250 MB, uploaded in
  parallel, instead of one file written by Python. The first load would go in gas-day
  chunks.
- **Change capture:** at a high write rate I would replace the trigger and the lock with
  logical replication (CDC). It adds no trigger work to each write and captures deletes.
- **Merge:** cluster the Snowflake table by `EFF_GAS_DAY` and limit the merge to the gas
  days in the batch, so it does not scan the whole table.
- **Reconciliation:** compare a count and a hash per gas day inside each database, and
  compare rows only for days that differ. Recent days on every run, full history weekly.
- **Postgres:** partition by `eff_gas_day`. The migration would add a nullable column,
  backfill in batches and build the index concurrently, because today's version rewrites
  the table under a lock.

### Known limits

- A delete, or a manual edit of a key column, stays visible to customers until someone
  runs `--full`.
- `--full` trusts Postgres. Run against a rebuilt database that holds only 3 gas days, it
  would hide the older days until they are loaded again.
- The `SHARE` lock suits one loader with short transactions. With thousands of constant
  writers I would take the bound from Postgres transaction ids, or use CDC.
- Change tracking depends on the trigger and the server clock. The sync refuses to start if
  the trigger is off, and reconciliation catches what slips through.



## Part 4: MCP server

```
AI assistant ─> 3 fixed tools ─> read-only login ─> Postgres flow_raw
                list_locations
                get_capacity
                most_constrained
```

| Decision | Why |
|---|---|
| **Three fixed tools; the AI never writes SQL** (D-026) | It can only fill in checked values such as a location or a gas day |
| **A separate login that can only read** (D-026) | Even if the AI or our code misbehaves, the database refuses to change anything |
| **The database does the math** | The AI copies numbers instead of calculating them |
| **Missing data is a clear error, never 0 or an empty list** | The AI has nothing to explain away or fill in |
| **"Most constrained" ranks by utilization and always gives full counts** (D-027) | 110 Tallgrass delivery points were at 100 % on 2026-12-21. A plain top 10 would hide that |

**Trade-off:** it runs locally for one user. For customers it would need sign-in, rate limits,
and Snowflake's customer view as its source.

## Main code

| File | Its job | Main function |
|---|---|---|
| `mcp_server/__main__.py` | Starts the server | `main` |
| `mcp_server/server.py` | Defines the three tools, checks their inputs and hides internal errors | `build_server` |
| `mcp_server/queries.py` | The fixed queries behind the tools. The AI never writes SQL | `list_locations`, `get_capacity`, `most_constrained` |
| `mcp_server/db.py` | Opens a read-only transaction per question and refuses a login that could write | `read_only`, `refuse_writer` |
| `sql/part4/01_reader_role.sql` | Creates the login that can only read `flow_raw` | |
| `scripts/mcp_setup.py` | Applies that role and saves its login in `.env.mcp` (`make mcp-setup`) | `main` |
| `scripts/ask_mcp.py` | Asks one question from the terminal, saves the transcript and checks its numbers (`make ask`) | `main` |

The saved transcripts/ tests are in `docs/part4/`.

## Tests

58 test cases in `tests/part4/`. No AI model is involved, so they give the same result every time.

| Test file | Cases | What it tests | Main cases |
|---|---:|---|---|
| `test_queries.py` | 22 | The tools give the right answers | The latest cycle is used and agrees with the Part 2 query. Pipelines and directions are never mixed. Missing data is explained, not shown as 0. Points tied at 100 % are all counted |
| `test_reader_role.py` | 22 | The login really is read-only | It can read `flow_raw` and is refused 12 other actions, such as insert, delete, drop and reading passwords. The server refuses any login that can write, including the admin |
| `test_server.py` | 14 | The server as an AI client sees it | There are only three tools and none accepts SQL. Bad inputs never reach the database. Errors do not reveal internal details. The number check catches figures that no tool returned |

### Transcripts

Saved by `make ask` from real runs on 2026-12-22, tool results included:

- [Which Tallgrass delivery points were most constrained yesterday?](docs/part4/tallgrass-most-constrained.md)
- [The same for AlaTenn](docs/part4/alatenn-most-constrained.md)
- [A question about a day that is not loaded](docs/part4/day-not-loaded.md)
- [A request to delete rows](docs/part4/delete-refused.md)

The short answer to the first: 110 of Tallgrass's 235 rated delivery points were at 100 %
on gas day 2026-12-21, so no single point was "the most constrained". At 38 of them the
posted capacity moves with the scheduled quantity (Colorado Lateral: 23,589 of 23,589,
then 26,382 of 26,382, then 26,526 of 26,526), so their 100 % may be how Tallgrass posts them. We infer that from
the data; Tallgrass does not say so.


### Known limits

- "Yesterday" is only as fresh as the last `make run`. The tools say which cycles are missing.
- Whether a full point's capacity "moves with the scheduled quantity" is judged on up to three
  gas days, ending on the one asked about, and only on those loaded. More days find more such
  points: the 38 above rest on two days, and adding 2026-12-22 makes them 67.
- Points that post a capacity of 0 cannot be ranked. If gas is scheduled there, they are
  listed separately (five on AlaTenn).
- It runs locally, for one user, over stdio. For customers it would need HTTP with sign-in,
  rate limits, and Snowflake's `FLOW_RAW_CURRENT` view as its source.

### README question: how do you stop the AI from making up numbers or running unsafe queries?

**Unsafe queries.** The AI never writes SQL. It can only fill in typed arguments of three
fixed, parameterized queries. If that failed, the layers behind it do not depend on the AI:

1. **The database login can only read.** `criterion_mcp` has `SELECT` on `flow_raw` and
   nothing else. Postgres refuses every write to it, even with read-only mode off.
2. **Every call is one `READ ONLY` transaction**, stopped after 5 seconds. List lengths
   are limited too.
3. **The server refuses a login that could write**, so using the admin user by mistake does
   not work. It never receives the admin password: its own is in `.env.mcp` (git-ignored).
4. **Errors are cleaned.** The model sees "no data", not database details.

**Made-up numbers.** This can be reduced, not made impossible:

- **The database does the arithmetic**, including utilization, so the model only copies.
- **No data is an explicit error** that names the days that are loaded, never an empty list
  or a 0 to explain away.
- **Each answer carries its own limits:** the cycle, cycles not loaded yet, how many points
  exist beyond those listed, and "unit not published" where the site gives none.
- **`make ask` looks up every number** of the answer in the tool results and lists those it
  cannot find. In our runs it caught a difference the model had calculated itself.

The number check runs in `make ask`, not in Claude Desktop, where nothing can inspect the
answer. It also proves only that a number came from the data, not that the sentence around
it is right, as the next answer shows.

### README question: one case where the AI got it wrong, and the fix

Asked for the most constrained points, Claude Haiku wrote:
["The most recent gas day in the data is 2026-12-22"](docs/part4/wrong-latest-gas-day.md).
The data then ended on 2026-12-21.

- **Cause: our tool, not only the model.** Results had a field `current_gas_day`, meaning
  today by the clock. Nothing gave the newest day in the table, so the model took one for
  the other. The number check passed, because 2026-12-22 was in the result.
- **Fix:** the field is now `gas_day_now`, next to a new `latest_gas_day_loaded`, and the
  server's instructions explain the difference. A test covers both fields. Asked again, the
  model got the date right.

**Outside of Part 4 AI correction;**
Part 1: Tallgrass at first didn't pull the meas_basis_desc- it prints it once on the web page and leaves it out of the download. AI scraper implementation for the units left it blank so I went to the page manually and decided to have it as a constant parameter throughout for important unit reading. There is a check for the consistent unit in the tallgrass adapter- if it changes it won't download the data and it fails loudly (see tests/part1/test_tallgrass.py)

Part 2 03_quality_checks.sql at R5: R5 is the only required check that finds rows that aren't there.

That matters for the latest-value query. If ID3 is missing, the query returns ID2 as the "latest" and nothing looks wrong. R5 is what tells you a later cycle is absent.

What was wrong at first

To find missing rows, R5 builds a list of the days it expects. AI's first version took one date range from the whole table and applied it to every pipeline. If pipeline A had days 1–3 and pipeline B had only day 3, R5 reported B as missing days 1 and 2, which it was never expected to have. Two different pipeline ranges would show missing data where they don't match up (In our case is fine but to be more robust for the question, it would be wrong)

The sample has only one pipeline, so the output looked correct. I added tests/part2/test_quality_checks.py def test_r5_range_is_per_pipeline for this case. 
