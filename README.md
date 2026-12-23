# Criterion data engineer take-home

Design decisions are recorded one by one in [docs/DECISIONS.md](docs/DECISIONS.md)
(referred to below as D-001, D-002, ...). This README covers setup, then each
part with the answers to its README questions.

## Setup

Needs Docker, [uv](https://docs.astral.sh/uv/) and `make`.

```sh
cp .env.example .env      # then set a password
make setup                # Python packages + Chromium for Playwright
make up                   # Postgres 16 in Docker; creates pipeline.flow_raw
make migrate              # only for a database created before Parts 1 and 3 existed
make test                 # all tests (offline; the database tests need `make up`)
make lint
```

## Part 1: scrape two pipelines into `pipeline.flow_raw`

```sh
make run                              # both pipelines, last 3 gas days
make run ARGS="--pipelines alatenn"   # one pipeline
make replay RUN=<run_id>              # re-load a run's saved raw files, no network
```

Exit code: `0` everything loaded (or was not posted yet), `1` at least one unit
failed, `2` configuration or database not usable (nothing fetched).

### What a run does

The unit of work is one **pipeline + gas day + cycle + direction**: one request,
one raw file, one database transaction, one log line. A run is
2 pipelines x 3 gas days x 5 cycles x 2 directions = 60 units, about two minutes
with a 1.5 s pause between requests.

```
fetch -> save raw -> parse -> normalize -> validate -> load
adapter   storage    adapter   shared       shared      shared
```

| Step | Module | Notes |
|---|---|---|
| Gas days | `gasday.py` | Current gas day D (9:00 Central start) and the two before it (D-012) |
| Fetch, parse | `adapters/alatenn.py`, `adapters/tallgrass.py` | Site-specific only. No mapping, no validation, no SQL |
| Save raw | `storage.py` | Written before parsing, never overwritten (D-013) |
| Normalize | `normalize.py` | One mapping for every site, driven by each adapter's `SiteSpec` |
| Validate | `validate.py` | Rejects and flags, with reasons (D-014) |
| Load | `load.py` | Upsert on the natural key (D-002, D-003) |
| Orchestrate | `run.py` | Failure isolation, counts, summary, exit code (D-018) |

Output of each run, under `data/runs/<run_id>/` (committed). The repository holds
two full runs: `20261223T043222Z-6a53` (first load) and `20261223T043520Z-ee89`
(the re-run straight after it, which inserted and updated nothing):

```
raw/<pipeline>/<gas_day>/<cycle_id>-<CYC>_<direction>.<json|tsv>   one per unit
rejects.csv     rows kept out of the table, with source file, line and reasons
flags.csv       rows loaded but breaking a soft rule
manifest.json   per-unit status, counts, sha256 of the raw file
run.log         the log below
```

### How each site is read (D-006)

- **AlaTenn (Quorum).** The page's grid is filled by a JSON endpoint that takes
  the page's own filter fields and filters on the server. The adapter calls it
  directly with `requests`. No browser.
- **Tallgrass.** There is no JSON endpoint, and an Incapsula JavaScript challenge
  blocks plain HTTP. Playwright (headless Chromium) passes the challenge once;
  the adapter then sends the form's **Download** request for each gas day, cycle
  and Receipt/Delivery choice, and gets a tab-separated file with named columns.
  It never clicks through the page or parses the rendered grid, so a restyle
  does not break it.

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

**Columns that stay NULL for both sites**

| `flow_raw` column | Reason |
|---|---|
| `date_cycle_id`, `nomination_id`, `metadata_id`, `loc_key` | Look like Criterion's own IDs. We could imitate the sample's pattern, but a wrong ID could clash with a real one |
| `tsp_short`, `flow_id`, `loc_qti_id`, `it_id`, `source_type_id`, `tsq_sign` | Look like Criterion lookup codes. The sample shows values but not what they mean |
| `cycle_num`, `hourly_cycle_id` | Not published. In the sample, `cycle_num` repeats `cycle_id` and `hourly_cycle_id` is always 9 |
| `flow_short` | The sample uses `BD`, but its code list is not given. AlaTenn's nearest field is a plain `D` or `R` |
| `loc_qti_short` | Would only repeat `loc_qti` |
| `loc_prop` | Meaning unconfirmed: Tallgrass has two location codes (`LOC_ID`, `DRN_NO`) and it is not clear which belongs here |
| `end_eff_gas_day_time` | AlaTenn publishes a time in `EffDateTo`, but the sample leaves this empty. Kept in the raw file |
| `no_notice_quantity` | Tallgrass posts it on another page, per day, with no cycle or direction, so it does not fit these rows |
| `storage_capacity`, `storage_quantity`, `storage_pct_full` | Tallgrass posts storage by service, not by location. Nothing in the AlaTenn data |
| `cap_type_desc`, `it_num`, `design_description` | No matching field on either site, and empty in the sample |

Tallgrass's "Best Available" cycle option is never requested: it only repeats
whichever cycle is latest.

### Validation (D-014)

- **Rejected** (to `rejects.csv`, never loaded): missing key column, wrong type or
  format, value too long, unknown cycle or direction code, negative quantity,
  available greater than operating capacity, a row that is not for the requested
  gas day / cycle / direction, and a key that appears twice in one file. We read
  the assignment's "negative capacity" literally: a capacity or quantity below zero.
- **Flagged** (loaded, listed in `flags.csv`): scheduled greater than operating
  capacity, and available != capacity - scheduled. AlaTenn really posts the first
  (for example 020071: 560 / 2113 / 0, available floored at 0), so rejecting it
  would hide a real posting. Part 2 of the assignment also treats it as a flag.
- Rejects never stop a run. A unit with more than 20 % rejects is marked failed and
  none of it is loaded, because that points at a layout change, not at bad rows.

### Safe to re-run (D-002, D-003, D-017)

`flow_raw` has a unique constraint on
`(tsp, loc, loc_qti, eff_gas_day, cycle_id)` and the load is
`INSERT ... ON CONFLICT DO UPDATE ... WHERE values differ`. Running twice inserts
nothing and updates nothing. A cycle the site revises is updated in place and keeps
its `flow_uuid`; the earlier values remain in that earlier run's raw file.

### Logging

One line per unit, then a summary per pipeline and cycle, then a total. Every line
carries the `run_id`.

```
INFO run_id=20261223T043222Z-6a53 unit pipeline=alatenn gas_day=2026-12-20 cycle=TIM direction=delivery status=loaded rows_parsed=62 inserted=62 updated=0 unchanged=0 rejected=0 flagged=6 raw_file=runs/.../raw/alatenn/2026-12-20/1-TIM_delivery.json
INFO run_id=20261223T043222Z-6a53 summary pipeline=alatenn cycle=TIM units=6 loaded=6 not_available=0 failed=0 rows_parsed=210 inserted=210 updated=0 unchanged=0 rejected=0 flagged=18
INFO run_id=20261223T043222Z-6a53 run finished exit_code=0 units=60 loaded=58 not_available=2 failed=0 rows_parsed=5530 ...
```

A cycle that is not posted yet is `not_available`, not an error. The exception is
Timely, which is posted the day before and must exist for every day in the window.

### Tests

`make test`. Tests never touch the network: they run against real responses saved
in `tests/fixtures/` ([how they were captured](tests/fixtures/README.md)). Expected
values were read from those files, not from the code's output.

| File | Covers |
|---|---|
| `tests/part1/test_gasday.py` | 9:00 Central boundary, daylight-saving days, the 3-day window |
| `tests/part1/test_alatenn.py`, `test_tallgrass.py` | Parsing, not-posted responses, layout drift, block page, mapping to `flow_raw` |
| `tests/part1/test_validate.py` | One case per reject reason; flags; duplicates |
| `tests/part1/test_load.py` | Load twice = no duplicates; revision updates in place; the constraint |
| `tests/part1/test_run.py` | 60-unit coverage, raw saved before parse, one site down, exit codes, log lines, replay |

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

### Adding a third pipeline

One file in `src/criterion_pipeline/adapters/` with `fetch`, `parse` and a
`SiteSpec` (field map, cycle codes, date formats), and one line in `REGISTRY`
(`adapters/__init__.py`). Normalizing, validating, loading, logging and the raw
file layout need no change.

### Known limits

- Tallgrass posts a design capacity of 0 at many points that do have operating
  capacity. It is loaded as posted, so do not divide by it (D-007).
- `post_time` is stored as the site publishes it (site local time); `scrape_date`
  is UTC.
- Tallgrass rows have no direction column, so direction rests on the request. The
  guards in D-019 cover the one failure mode observed.
- No alert on unusual row counts yet (see above).

## Part 2: data quality and the AI-written query

```sh
make part2     # reload the Blue Lake sample, then run every Part 2 query on it
```

The sample goes into its own database, `criterion_sample`, so it never mixes with the
scraped data (D-001, D-008).

| File in `sql/part2/` | What it does |
|---|---|
| `01_profile.sql` | Describes the sample; passes or fails nothing |
| `02_latest_value.sql` | Task 1: latest value per location, direction and gas day |
| `03_quality_checks.sql` | Task 2: 18 checks, each listed even when it finds nothing |
| `04_corrected_ai_query.sql` | Task 3: the corrected query |
| `ai_query_review_demos.sql` | Task 3: shows each problem of the AI's query. Not run by `make part2`, because one demo fails on purpose; the command is in its header |

### Task 1: latest value

The latest cycle wins: Timely < Evening < ID1 < ID2 < ID3. A Criterion Estimate is used
only when no pipeline cycle exists for that location, direction and gas day.

| Gas day | Direction | Cycle | Operating capacity | Scheduled | Available |
|---|---|---|---:|---:|---:|
| 2022-12-27 | Receipt | ID3 | 1,000,000 | 0 | 1,000,000 |
| 2022-12-27 | Delivery | ID3 | 1,000,000 | 520,417 | 479,583 |
| 2022-12-28 | Receipt | ID1 | 1,000,000 | 0 | 1,000,000 |
| 2022-12-28 | Delivery | ID1 | 1,000,000 | 312,328 | 687,672 |

The rule matters on 2022-12-28: the sample also has an estimate of 520,417 for delivery,
far from the 312,328 the pipeline posted.

### Task 2: what the quality checks found

| Required check | Findings |
|---|---:|
| Available is not capacity minus scheduled | 0 |
| Scheduled is greater than capacity | 0 |
| Duplicate `nomination_id` | 0 |
| Missing values in key columns | 0 |
| Gas day missing a direction | 0 |
| Gas day missing a cycle | **7** |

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

### Task 3: review of the AI's query

As written, the query returns **no rows at all** on this sample. Once its dates are fixed,
it stops with a **division by zero** error. The other problems only show after that.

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

Problems 1 to 8 are errors; 9 and 10 are judgment calls. Problems 7 to 9 do not occur in
the sample, so their demos add or change a row and then roll it back.

**The corrected query** returns one row per pipeline, location, direction and gas day:

| Gas day | Direction | Cycle | Utilization | Posted available | Calculated available |
|---|---|---|---:|---:|---:|
| 2022-12-27 | Receipt | ID3 | 0 | 1,000,000 | 1,000,000 |
| 2022-12-27 | Delivery | ID3 | 0.520417 | 479,583 | 479,583 |
| 2022-12-28 | Receipt | ID1 | 0 | 1,000,000 | 1,000,000 |
| 2022-12-28 | Delivery | ID1 | 0.312328 | 687,672 | 687,672 |

Three choices the original left open:

- **"Last 3 gas days"** ends at the newest gas day in the table, not today, so it also works
  on historical data (D-009). A live report would use today's gas day instead.
- **Utilization** is scheduled / operating capacity, and empty when capacity is 0 (D-010).
- **"Latest"** follows the same rules as Task 1, so the two queries agree (D-011).

### Tests

`tests/part2/` covers the latest-value query and the quality checks, on made-up rows and on
the real sample, with expected values worked out by hand. The corrected query has no
automated test: it was checked by running it on the sample.

## Part 3: keep Snowflake in sync with Postgres

```sh
make sync                    # send new and changed rows, then reconcile
make sync ARGS=--full        # repair: send everything, apply deletes, then reconcile
make reconcile               # compare only
make verify-sync             # prove the behaviour in throwaway databases
```

Exit code: `0` synced and matching, `1` the sync failed or the two sides differ,
`2` configuration or a database not usable.

### Snowflake setup

1. Create a key pair outside the repository, and add the private key to `.env`:

   ```sh
   mkdir -p ~/.snowflake
   openssl genrsa 2048 | openssl pkcs8 -topk8 -nocrypt -out ~/.snowflake/criterion_key.pem
   printf '\nSNOWFLAKE_PRIVATE_KEY=%s\n' "$(openssl pkcs8 -topk8 -nocrypt -in ~/.snowflake/criterion_key.pem -outform DER | base64 -w0)" >> .env
   ```

2. Set `SNOWFLAKE_ACCOUNT` in `.env` (`<orgname>-<accountname>`). The other names default
   to what the setup script creates.
3. Print the public key, paste it into a worksheet copy of `sql/part3/00_setup.sql`,
   and run that worksheet once as `ACCOUNTADMIN`:

   ```sh
   openssl rsa -in ~/.snowflake/criterion_key.pem -pubout -outform DER | base64 -w0
   ```

4. `make migrate` (existing Postgres volumes only), then `make snowflake-setup`.

### How it works

```
read watermark -> fix upper bound -> export CSV -> PUT -> COPY into staging -> CALL MERGE_FLOW_RAW
 (Snowflake)       (Postgres)
```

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

| File | What it is |
|---|---|
| `db/init/03_flow_raw_change_tracking.sql` | `updated_at` and its trigger |
| `sql/part3/00_setup.sql` | Warehouse, database, roles, service user |
| `sql/part3/01_tables.sql` | Tables, customer view, stage, file format |
| `sql/part3/02_merge_procedure.sql` | The merge procedure |
| `src/criterion_pipeline/sync/` | Export, load, orchestration, reconciliation |

### Tests

`make test` covers the Python side offline: the trigger, late commits, the export format,
a crash after every step, and the reconciliation. It cannot run the Snowflake procedure.
`make verify-sync` does, on a real account.

### Verification on a real Snowflake account (2026-12-22)

`make sync` twice on the scraped data. The first run sends all 5,530 rows, the second
sends nothing, and both sides match after each:

```
INFO run_id=20261223T043458Z-7e8e sync finished status=succeeded mode=incremental window_low="" window_high="2026-12-23 04:34:58.835263" exported=5530 staged=5530 inserted=5530 updated=0 deleted=0 unchanged=0
INFO run_id=20261223T043507Z-879f reconcile finished result=match watermark="2026-12-23 04:34:58.835263" postgres_rows=5530 snowflake_rows=5530 differences=0 pending=0 oldest_pending_minutes=0 max_lag_minutes=60
INFO run_id=20261223T043511Z-5fb5 sync finished status=succeeded mode=incremental window_low="2026-12-23 04:34:58.835263" window_high="2026-12-23 04:35:11.930716" exported=0 staged=0 inserted=0 updated=0 deleted=0 unchanged=0
INFO run_id=20261223T043517Z-4a7c reconcile finished result=match watermark="2026-12-23 04:35:11.930716" postgres_rows=5530 snowflake_rows=5530 differences=0 pending=0 oldest_pending_minutes=0 max_lag_minutes=60
```

`make verify-sync`, all 32 checks (about a minute). The data is the saved AlaTenn Timely
posting, 70 rows. A pair such as `(1, 2)` is the exit code and the number of differences
reported:

| Result | Scenario | Observed |
|---|---|---|
| PASS | Clean first run | exit 0, succeeded: exported 70, inserted 70, updated 0, deleted 0 |
| PASS | Reconcile after it | 0 |
| PASS | Same data scraped again, second sync | succeeded: exported 0, inserted 0, updated 0, deleted 0 |
| PASS | One value changed, 504 to 600 | succeeded: exported 1, inserted 0, updated 1, deleted 0 |
| PASS | The new value is in Snowflake | 600.0 |
| PASS | Value changed to NULL | succeeded: exported 1, inserted 0, updated 1, deleted 0 |
| PASS | Value changed from NULL | succeeded: exported 1, inserted 0, updated 1, deleted 0 |
| PASS | Empty string stays an empty string, NULL stays NULL | ('', None) |
| PASS | Quotes, comma, backslash, newline, accent, trailing space survive | True |
| PASS | Numbers keep their precision | ('0.07', True, '9223372036854775807') |
| PASS | Timestamps are identical, read from another time zone | True |
| PASS | Three versions of a key in staging, with a tie, latest listed first | (504.0, 'staged 3, duplicates 2, updated 1') |
| PASS | Three versions of a key in staging, with a tie, latest listed last | (504.0, 'staged 3, duplicates 2, updated 1') |
| PASS | Staged version older than production | (504.0, 'updated 0, stale_skipped 1') |
| PASS | Batch that starts at an outdated watermark | refused (WRONG_WATERMARK), nothing changed |
| PASS | Batch with rows missing from staging | refused (WRONG_COUNT), nothing changed |
| PASS | Full batch with no rows | refused (EMPTY_FULL), nothing changed |
| PASS | Reconcile after all of these | 0 |
| PASS | Same file PUT and COPY again, same CALL again | ('SKIPPED', 0, 'already_applied', 'unchanged') |
| PASS | Killed between COPY and merge | ('watermark unmoved', 700.0, '1 row left in staging') |
| PASS | Next run after the kill | succeeded: exported 1, inserted 0, updated 1, deleted 0 |
| PASS | Reconcile after the kill, staging empty | (0, 0) |
| PASS | Failed run is in SYNC_RUNS | (1, 'failed', 'copy') |
| PASS | Two Snowflake values altered, day totals still equal | (1, 2) |
| PASS | Full sync repairs them | ('succeeded: exported 70, inserted 0, updated 2, deleted 0', 0) |
| PASS | Changed in Postgres after the sync: pending | 0 |
| PASS | The same with a lag limit of 0 minutes: stale | 1 |
| PASS | Deleted in Postgres, incremental sync: reported | (1, 1) |
| PASS | Full sync marks it deleted | ('succeeded: exported 69, inserted 0, updated 0, deleted 1', 0) |
| PASS | Rows in the customer view, rows in the table | (69, 70) |
| PASS | The row returns to Postgres: un-deleted | (70, 70) |
| PASS | Final reconcile | 0 |

What reconciliation prints for the two altered values. Every total matches, so a check of
counts and sums alone would have passed:

```
ERROR run_id=20261223T043721Z-e137 gas_day tsp=006900773 gas_day=2026-12-19 result=DIFFERENT differences=2 pg_rows=70 sf_rows=70 pg_operating_capacity=2999493.0 sf_operating_capacity=2999493.0 pg_scheduled_quantity=244079.0 sf_scheduled_quantity=244079.0 pg_operationally_available=2765360.0 sf_operationally_available=2765360.0
ERROR run_id=20261223T043721Z-e137 difference tsp=006900773 gas_day=2026-12-19 problem=value_differs loc=010137 loc_qti=RPQ cycle_id=1 column=scheduled_quantity postgres=504.0 snowflake=509.0
ERROR run_id=20261223T043721Z-e137 difference tsp=006900773 gas_day=2026-12-19 problem=value_differs loc=010138 loc_qti=RPQ cycle_id=1 column=scheduled_quantity postgres=29427.0 snowflake=29422.0
ERROR run_id=20261223T043721Z-e137 reconcile finished result=DIFFERENT watermark="2026-12-23 04:37:15.367422" postgres_rows=70 snowflake_rows=70 differences=2 pending=0 oldest_pending_minutes=0 max_lag_minutes=60
```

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
returns to Postgres, the next sync clears the flag.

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

## Part 4: a read-only MCP server over `flow_raw`

An AI assistant (Claude Desktop, Claude Code or any MCP client) can ask questions about
the scraped data through three tools:

| Tool | Answers |
|---|---|
| `list_locations` | Which locations a pipeline has, with search |
| `get_capacity` | Capacity, scheduled and available quantity of one location, gas day and direction: latest cycle, plus the earlier cycles it replaced |
| `most_constrained` | The fullest points of a pipeline on a gas day, by scheduled / operating capacity |

### Setup

Needs Postgres running with Part 1 data (`make up`, `make run`) and the packages from
`make setup`.

```sh
make mcp-setup     # creates the read-only login and .env.mcp; nothing to fill in
```

**Claude Code:** open this folder and approve the `criterion-flow` server (`.mcp.json`).

**Claude Desktop:** add this to `claude_desktop_config.json` (Settings, Developer, Edit
Config), with your own paths, then quit and reopen the app. If `uv` is not found, use its
full path.

```json
{
  "mcpServers": {
    "criterion-flow": {
      "command": "uv",
      "args": ["--directory", "C:\\path\\to\\Criterion_OA", "run", "--no-sync",
               "--env-file", ".env.mcp", "python", "-m", "mcp_server"]
    }
  }
}
```

`make ask Q="..."` asks Claude Code one question with no tools except these three, saves
the transcript and checks its numbers. It needs the `claude` CLI signed in.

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

Reading the answers by hand found more:

| Wrong | Fix |
|---|---|
| Opus called the 68 points at 100 % that lack the moving-capacity pattern "strongest candidates for real constraints" | Full points come in two groups, and the notes say that neither is proven to be a bottleneck |
| Haiku named the "largest scheduled quantities" from a list cut off by utilization, and skipped the third largest | The instructions say a cut-off list cannot answer that |
| Asked for a pipeline total, Haiku looked up every location one by one (over 70 calls) and still had none | The instructions say there is no total, and why (points may overlap) |

We also asked the first question through a plain "top 10" tool for comparison. Haiku
[ranked ten tied points from 1 to 10](docs/part4/wrong-plain-top-10.md) and could not know
that 110 were full.

These fixes were re-checked with one run each on Haiku, Sonnet and Opus. That is
encouraging, not proof: a model can still word something wrongly.

### Known limits

- "Yesterday" is only as fresh as the last `make run`. The tools say which cycles are missing.
- Whether a full point's capacity "moves with the scheduled quantity" is judged on up to three
  gas days, ending on the one asked about, and only on those loaded. More days find more such
  points: the 38 above rest on two days, and adding 2026-12-22 makes them 67.
- Points that post a capacity of 0 cannot be ranked. If gas is scheduled there, they are
  listed separately (five on AlaTenn).
- It runs locally, for one user, over stdio. For customers it would need HTTP with sign-in,
  rate limits, and Snowflake's `FLOW_RAW_CURRENT` view as its source.
