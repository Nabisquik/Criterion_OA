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
- **Status:** decided
- **Context:** `flow_uuid` is random, so it can't detect duplicates on re-run.
- **Options:** unique constraint + `ON CONFLICT DO UPDATE` / `DO NOTHING`;
  delete-and-reload per (pipeline, gas_day, cycle, direction) in one transaction.
- **Decision:** `(tsp, loc, loc_qti, eff_gas_day, cycle_id)`, enforced by
  `uq_flow_raw_natural_key UNIQUE NULLS NOT DISTINCT` in
  `db/init/02_flow_raw_natural_key.sql`. The load is
  `INSERT ... ON CONFLICT ON CONSTRAINT ... DO UPDATE`.
- **Why:**
  - Evidence: the key is unique in every response observed from both sites
    (AlaTenn 4 gas days, Tallgrass 2 gas days, all cycles and directions), and
    Part 2 check I1 already treats it as unique.
  - A constraint makes duplicates impossible for every writer, not only for
    this loader. Delete-and-reload would change `flow_uuid` on every run, which
    would look like churn to the Part 3 sync.
  - `NULLS NOT DISTINCT` closes the gap where a NULL key column would let a
    duplicate through. The validator rejects rows with a missing key anyway.

## D-003: Re-posted cycles
- **Status:** decided
- **Context:** What if a site re-posts the same cycle with changed values? Overwrite,
  or keep history?
- **Decision:** Overwrite in place, and only when a value actually changed
  (`WHERE (current values) IS DISTINCT FROM (incoming values)`). The row keeps
  its `flow_uuid`; `scrape_date`, `file_name` and `load_date` move to the run
  that brought the change. A re-run with identical data writes nothing.
- **Why:**
  - `flow_raw` then always holds one row per key, so I1 stays at 0 and readers
    don't need a tie-break. (The tie-break in `02_latest_value.sql` remains as a
    safety net and for the sample data.)
  - History is not lost: every run keeps its raw responses unchanged (D-013),
    and each row's `file_name` names the file its current values came from.
  - "Unchanged" rows not being rewritten gives Part 3 a clean signal:
    `load_date` moves only when the data did.

## D-004: Change tracking for the Snowflake sync (Part 3)
- **Status:** decided
- **Options:** high-water mark on an `updated_at` column (maintained by trigger);
  row hash comparison; logical replication / CDC.
- **Decision:** `updated_at timestamptz`, owned by a trigger
  (`db/init/03_flow_raw_change_tracking.sql`), moved only when a business column
  changes. Each run exports `low < updated_at <= high`. `high` is
  `clock_timestamp()` read under a brief `SHARE` lock on `flow_raw`, with a 2 s
  lock timeout and 5 attempts.
- **Why:**
  - The trigger covers every writer, not only `load.py`. An identical re-scrape
    or a bookkeeping-only update is never exported.
  - `load_date` is not safe: it is the transaction's start time, so a slow
    transaction can commit behind the watermark.
  - The lock waits for open writers, so nothing stamped at or before `high` can
    still be uncommitted. No overlap has to be guessed.
  - The loader opens its transaction only after fetching and parsing, so a slow
    site never holds the lock up. The short timeout lets writers that queued
    behind the lock request drain between attempts.
  - Limit: with thousands of constant writers I would take the bound from
    transaction ids (no lock), or use CDC.

## D-005: Deletes in Postgres -> Snowflake
- **Status:** decided
- **Options:** soft delete flag; tombstone table; periodic full key reconciliation.
- **Decision:** The incremental sync does not carry deletes. Reconciliation
  reports keys that exist only in Snowflake and fails. `sync --full` then marks
  production rows missing from the full export as `is_deleted`. Customers read the
  view `FLOW_RAW_CURRENT`, which hides them. A row that returns is un-deleted.
- **Why:** Part 1 never deletes, so a delete is a manual fix or a mistake and a
  person should look first. A soft delete can be undone. The full export has no
  upper bound: a row edited while the sync runs would otherwise be missing from
  the file and be marked deleted by mistake.

## D-006: Source access per site
- **Status:** decided
- **Context:** Check DevTools Network tab first: a CSV/JSON download or XHR
  endpoint is sturdier than parsing rendered HTML.
- **AlaTenn:** The grid is filled by a JSON endpoint,
  `OpAvailPosting/GetOpAvailPostings?tspno=3`, which takes the page's filter
  fields (`GasDay`, `CycleId`, `LocPurpCode`) and filters on the server. Called
  directly with `requests` (session cookie from one page load). One call per
  gas day, cycle and direction; the response's `Total` is compared with the row
  count to detect truncation.
- **Tallgrass:** No JSON endpoint exists: the network log shows only the page
  and Incapsula's challenge script, and the grid is rendered by a WebForms
  postback. Plain HTTP is blocked by the Incapsula JavaScript challenge.
  Playwright (headless Chromium) passes the challenge once; the adapter then
  sends the form's **Download** postback from inside the page for each gas
  day, cycle and direction. The response is a tab-separated file with named
  columns.
- **Why not parse the Tallgrass grid:** the download has machine column names,
  includes columns the grid may hide, and needs no CSS selectors, so a restyle
  of the page does not break it. The browser is only the way in.

## D-007: Column mapping per site
- **Status:** decided (added 2026-12-22: Tallgrass `design_capacity`, `loc_segment`,
  `meas_basis_desc` and `loc_qti_desc`; `it_desc` for both)
- Rule: a column is filled only from something the site publishes: a field in each
  row, or a label printed once on the page. Everything else stays NULL (`date_cycle_id`, `nomination_id`, `metadata_id`, `tsp_short`,
  `loc_key`, `source_type_id`, `tsq_sign`, `hourly_cycle_id`, `cycle_num`,
  `flow_*`, `loc_qti_id`, `loc_qti_short`, `it_id`, `it_num`, `loc_prop`,
  `storage_*`, ...): those are Criterion-internal codes or not published.

| flow_raw | AlaTenn | Tallgrass | Note |
|---|---|---|---|
| tsp | `TspDunsNo` | `TSP_DUNS_NO` | DUNS number, as in the sample's 9-digit `tsp` |
| tsp_name | `TspNm` | `TSP_NM` | as published |
| cycle_id | `CycleId` | `CYCLE_ID` | via the cycle map (D-016) |
| cycle_desc | from cycle_id | from cycle_id | `TIM/EVE/ID1/ID2/ID3`, the sample's convention; site text stays in raw |
| eff_gas_day | `GasDay` | `GAS_DAY` | date part |
| eff_gas_day_time | hour of `EffDate` | NULL | `'9'`, the sample's form |
| end_eff_gas_day | `EffDateTo` | NULL | date part |
| post_date, post_time | `PostDate` | `POST_DT`, `POST_TM` | as published (site local time) |
| loc, loc_name | `LocId`, `LocNm` | `LOC_ID`, `LOC_NM` | |
| loc_segment | NULL | `LOC_GRP_ID` | AlaTenn publishes no segment, see below |
| loc_zone | `ZoneNm` | NULL | null in every AlaTenn row seen so far |
| loc_purp_desc | `LocPurpDescr` | from the request | `Receipt Location` / `Delivery Location` |
| loc_qti | `LocQtyTypeCode` | from the request | `RPQ` / `DPQ`; the Tallgrass file has no direction column |
| loc_qti_desc | `LocQtyTypeDescr` | page label, by request | `Receipt point(s) quantity` / `Delivery point(s) quantity`, see below |
| meas_basis_desc | `MeasBasisDescr` | page label | `MMBtu` for both, see below |
| it_desc | `ItIndDescr` | `IT_IND` | `Yes` / `No`; Tallgrass `Y` / `N` converted, see below |
| design_capacity | `DesignCapQty` | `CAP_QTY` | confirmed against the site's grid, see below |
| operating_capacity | `OprCapQty` | `OP_CAP_QTY` | |
| scheduled_quantity | `TotalSchdQty` | `NET_SCHD_QTY` | D-015 |
| operationally_available | `OprAvailCapQty` | `OPER_AVAIL_CAP_QTY` | |
| unsubscribed_capacity | NULL | `UNSUB_QTY` | |
| bidirectional | NULL | `BI_DI` | |
| scrape_date | fetch time, UTC | fetch time, UTC | |
| file_name | raw file path | raw file path | relative to the data directory |

- The mapping is data, not code: each adapter declares a `SiteSpec`
  (`src/criterion_pipeline/adapters/*.py`) and `normalize.py` applies it.
- **Tallgrass `CAP_QTY` is design capacity.** The name does not say which capacity
  it is, so it stayed unmapped until the site's own grid, which has readable
  headings, settled it on 2026-12-22:
  - The grid's "Design Capacity" equals `CAP_QTY` on every row: 248 of 248
    delivery points and 73 of 73 receipt points. It equals `OP_CAP_QTY` on only
    132 and 13 of them.
  - It behaves like a rating: over the 14 cycles loaded it never changed at any of
    the 321 points, while `OP_CAP_QTY` changed at 72.
  - It is 0 on 1,750 of 4,480 rows, and 1,470 of those have operating capacity.
    The 0 is loaded as posted. The site does not say why, so do not read it as
    "no capacity". Utilization stays on operating capacity (D-010).
- **Tallgrass `LOC_GRP_ID` is the segment**, the stretch of pipe a point sits on.
  This entry used to list `loc_segment` as internal or not published. That was
  wrong for Tallgrass.
  - The grid's "Loc Segment" equals `LOC_GRP_ID` on every row checked: 248 of 248
    delivery points and 73 of 73 receipt points.
  - 99 point names contain their segment number ("... SEG 100 ..."), and all 99
    match. Each of the 306 points has one segment, in every cycle and direction.
  - AlaTenn stays NULL: its data, capacity page and location file have no segment.
    A zone is not a segment, and AlaTenn leaves that blank too.
  - Do not add up point capacities to get a segment's capacity. Tallgrass posts
    that on a separate page, which is not scraped.
- **Tallgrass prints its unit and quantity type on the page, not in the file.**
  - The page says "Meas Basis Desc: Million BTU's (displayed as Dth)" and labels the
    direction choice "Receipt/Receipt Location/Receipt point(s) quantity" (and the
    same for Delivery).
  - `meas_basis_desc` is stored as `MMBtu`, AlaTenn's spelling of the same unit
    (1 MMBtu = 1 million BTU = 1 Dth), so both pipelines can be filtered together.
    `loc_qti_desc` is the label's own text, chosen by the requested direction.
  - The values are fixed in the adapter, and the layout check at the start of every
    run requires the exact labels. Reading the label into the rows instead would
    load a changed unit without anyone noticing.
  - Cost: a harmless rewording also stops Tallgrass until the label is updated.
  - `make replay` does not open the page, so it relies on the labels having been the
    same when the run was made. The committed runs passed the check themselves.
- **`it_desc` is the interruptible indicator.** `Yes` means at least part of the
  capacity in use at the point is interruptible (lower priority than firm).
  - The sites' headings, "IT Desc" (AlaTenn) and "IT" (Tallgrass), are NAESB's
    abbreviations for "IT Indicator Description" and "IT Indicator".
  - NAESB's code table pairs `Y` with `Yes` and `N` with `No`, so the Tallgrass
    code is converted. A blank stays NULL. Any other code rejects the row, because
    its meaning is unknown. Source: NAESB WGQ 0.4.z1 recommendation (2010),
    `ns.naesb.org/pdf4/r99033_r96018_r04038_rec_072210_attach1.doc`.
  - Limits: it does not say how much is interruptible. It never changed at any
    point over the 14 cycles loaded, and 216 Tallgrass rows say `Y` with nothing
    scheduled, so it may be a standing setting rather than a per-cycle fact.
  - `it_id` and `it_num` stay NULL: nothing explains the sample's `it_id = 1`.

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

## D-012: "Last 3 gas days" in the scraper (Part 1)
- **Status:** decided
- **Context:** A gas day runs 9:00 to 9:00 Central. Both sites post gas day
  D+1's Timely cycle in the late afternoon of day D.
- **Options:** D-2..D; D-2..D+1 (4 days); D-3..D-1 (completed days only).
- **Decision:** D-2, D-1, D, where D = the gas day in progress in
  `America/Chicago` (before 9:00 it is still yesterday's). `RUN_AS_OF` /
  `--as-of` overrides "now" for backfills.
- **Why:** It is exactly three gas days, includes the intraday cycles of the
  current day, and D+1 is picked up by the next day's run. The clock is
  explicit, so the result does not depend on the machine's time zone (the
  problem D-009 found in the AI query).

## D-013: Raw files are kept per run, never overwritten
- **Status:** decided
- **Context:** Requirement 2: save each raw response as its own file before
  parsing. Overwrite a fixed path, or keep every run?
- **Decision:** `data/runs/<run_id>/raw/<pipeline>/<gas_day>/<cycle_id>-<CYC>_<direction>.<ext>`,
  plus `rejects.csv`, `flags.csv`, `manifest.json` and `run.log` in the same
  run directory. `data/` is committed: the submission includes a full run and
  its immediate re-run, which shows the re-run loading nothing new.
- **Why:** `flow_raw.file_name` always points at the exact bytes that produced
  the row; a revised re-post stays auditable; and after a parser fix a run can
  be replayed without asking the site again (`make replay`). A run is about
  2 MB.

## D-014: Reject or flag
- **Status:** decided
- **Decision:**
  - **Reject** (reject file, never loaded): missing key column, wrong type or
    format, value too long for its column, unknown cycle or direction code,
    negative quantity (this is the "negative capacity" of requirement 4: a
    capacity or quantity below zero), `operationally_available >
    operating_capacity`, a row that is not for the requested gas day / cycle /
    direction, and a natural key that appears more than once in one file (all
    copies).
  - **Flag** (loaded, and listed in `flags.csv`, one row with every reason):
    `scheduled_quantity > operating_capacity`, and `operationally_available !=
    operating_capacity - scheduled_quantity`.
  - A unit with more than 20 % rejected rows (`REJECT_THRESHOLD`) is marked
    failed and none of it is loaded.
- **Why:**
  - Requirement 4 sends impossible values "for example, negative capacity" to
    the reject file. We read that literally: a capacity or quantity below zero
    cannot exist. Scheduled above operating capacity is not impossible: sites
    really post it. AlaTenn posts 6 of 62 delivery rows per cycle this way in
    the 12/19 fixture, with available floored at 0 (for example loc 020071:
    560 / 2113 / 0), several with a `QtyReason` saying the TSP has not
    specified the capacity.
  - The assignment itself treats it as a flag: Part 2 asks for a check that
    *flags* "rows where `scheduled_quantity` is greater than
    `operating_capacity`", in different words from Part 1's "negative
    capacity". CLAUDE.md also splits them: quantities are "never" negative,
    scheduled "should not" exceed capacity.
  - Rejecting real postings makes the table disagree with the source, and can
    make the latest-value query wrong: if a later cycle is rejected, an earlier
    cycle shows as the latest; if every cycle is, the Criterion Estimate is
    used even though the pipeline posted.
  - Decided 2026-12-21. Replaces the earlier same-day rule that rejected these
    rows as negative capacity and excluded them from the reject limit. That
    exclusion is gone: flags never count toward the limit.
  - `available > capacity` is different: it cannot follow from
    available = capacity - scheduled with scheduled >= 0, so it is rejected.
  - A high reject share points at a changed layout rather than bad rows, and a
    half-loaded cycle is worse than a missing one.

## D-015: Tallgrass scheduled quantity is NET_SCHD_QTY
- **Status:** decided
- **Context:** The Tallgrass file has `SCHD_QTY` and `NET_SCHD_QTY`.
- **Decision:** `scheduled_quantity` <- `NET_SCHD_QTY`. `SCHD_QTY` stays in the
  raw file.
- **Why:** `OPER_AVAIL_CAP_QTY = OP_CAP_QTY - NET_SCHD_QTY` on every row
  checked (14 files); with `SCHD_QTY` it fails on about 75 % of rows. The net
  figure is the one the site's own available capacity is built from.

## D-016: Cycle codes
- **Status:** decided
- **Context:** Both sites number Intraday 3 as **6**; neither has a code 5.
  Tallgrass also offers `0 = Best Available`.
- **Decision:** Site code 6 -> `cycle_id` 5 (ID3). Each adapter declares its
  own code map. "Best Available" is never requested, and a row carrying a code
  outside the map is rejected.
- **Why:** `flow_raw` uses 1..5 in posting order (CLAUDE.md), and Part 2's
  latest-value logic depends on that order. "Best Available" returns whichever
  cycle is latest under that cycle's own id, so requesting it would only
  duplicate a real cycle, and 0 means Criterion Estimate in `flow_raw`.

## D-017: The natural-key constraint lives in its own init script
- **Status:** decided
- **Decision:** `db/init/02_flow_raw_natural_key.sql`, idempotent. `make migrate`
  applies it to an existing database; a fresh volume gets it automatically.
- **Why:** `01_flow_raw.sql` stays a verbatim copy of the Reference DDL, and
  the Part 2 tests build on it alone because they must insert duplicate keys to
  prove the quality checks catch them. No `make reset` (data loss) is needed.

## D-018: Failure policy and exit codes
- **Status:** decided
- **Decision:**
  - The unit of work is one (pipeline, gas day, cycle, direction): one request,
    one raw file, one transaction, one log line.
  - A cycle with no rows is `not_available` (INFO), except Timely, which must
    exist for every day in the window and is a failure when empty.
  - A failed unit does not stop later units; a site that cannot be opened (or
    no longer matches its adapter) fails only its own pipeline.
  - Exit code 0 = every unit loaded or not available; 1 = at least one unit
    failed; 2 = configuration or database not usable, nothing fetched.
- **Why:** One site being down must not cost the other site's data, but the
  scheduler still has to see a non-zero exit. AlaTenn really does skip intraday
  cycles (gas day 2026-12-18 has no Intraday 1), so that cannot be an error.

## D-019: Tallgrass can re-send its previous download
- **Status:** decided
- **Context:** Found while capturing fixtures. Asked for a gas day that has no
  postings at all, the Tallgrass Download returns the previous download of the
  session, byte for byte, instead of an empty file. (For a gas day that exists
  but whose cycle is not posted it returns a header-only file, as expected.)
  Tallgrass rows carry no direction, so a re-sent delivery file answering a
  receipt request could not be told apart by its rows.
- **Decision:** Two guards. The validator rejects rows whose gas day or cycle
  is not the requested one. The runner fails a unit whose non-empty response
  is byte-identical to an earlier response of the same run.
- **Why:** Gas days inside the normal window always have postings, so this
  should not trigger in daily runs; the guards are for backfills and for the
  day the site misbehaves. Failing loudly is right: it is never a legitimate
  answer.

## D-020: Where the watermark lives
- **Status:** decided
- **Decision:** In Snowflake (`SYNC_STATE`), updated in the same transaction as
  the merge.
- **Why:** The data and the watermark cannot disagree, whatever step a run dies
  after. A crash "between the merge and the watermark update" cannot happen.

## D-021: Merge rules
- **Status:** decided
- **Decision:**
  - Merge on the natural key (D-002), compared with `IS NOT DISTINCT FROM`.
  - Update only when one of the 42 value columns `IS DISTINCT FROM` production and
    the staged version is not older.
  - The procedure refuses a batch that does not start at the current watermark, or
    whose staged keys do not match the exported row count.
- **Why:** `flow_uuid` changes if Postgres is rebuilt; the natural key does not.
  Snowflake does not enforce UNIQUE, so the procedure has to. Comparing columns is
  NULL-safe, has no hash collisions and is readable. The refusals block stale,
  concurrent and half-loaded batches.

## D-022: Failed runs are re-exported, never resumed
- **Status:** decided
- **Decision:** Every run has a new `sync_id`, its own stage folder and its own
  staging rows. A new run ignores what a dead run left and exports from the
  watermark again.
- **Why:** Recovery is the normal path, so there is no separate code to get wrong.

## D-023: Export format
- **Status:** decided
- **Decision:** gzip CSV. NULL is an empty unquoted field and `''` is `""`. No
  escape characters. Timestamps are written with 6 digits into `TIMESTAMP_NTZ(6)`,
  `updated_at` as UTC.
- **Why:** Easy to inspect, and every type risk has an explicit rule instead of
  automatic detection. PUT and COPY cannot bind a stage path as a parameter; the
  only value placed there is our own `sync_id`, checked against a strict pattern.

## D-024: Reconciliation
- **Status:** decided
- **Decision:** Compare every row and business column in Python, and print counts
  and totals per pipeline and gas day. Rows changed after the watermark are
  `pending`, and fail the check once older than `SYNC_MAX_LAG_MINUTES` (60).
  `make sync` runs it after every sync. `sync --full` is the repair.
- **Why:** Totals hide errors that cancel out, and 5,530 rows are cheap to
  compare. The age limit stops a stalled sync from looking healthy.

## D-025: Snowflake access
- **Status:** decided
- **Decision:** A service user with key-pair login. `CRITERION_SYNC` owns the
  schemas of one database. `CRITERION_READER` can read only `FLOW_RAW_CURRENT`.
  All settings come from environment variables.
- **Why:** No password to leak, and service users cannot use one. Customers never
  see staging or deleted rows.

## D-026: Database access of the MCP server (Part 4)
- **Status:** decided
- **Decision:** A separate role, `criterion_mcp`, with `SELECT` on `flow_raw` only.
  `make mcp-setup` creates it and writes a generated password to `.env.mcp`. Three
  fixed queries; no tool accepts SQL. The server refuses a login that can write.
- **Why:** The guarantee must not depend on the model or on our own code. A separate
  file keeps the admin password out of the server and out of the client's config.

## D-027: What "most constrained" means (Part 4)
- **Status:** decided
- **Context:** On Tallgrass, 110 of 235 rated delivery points are at exactly 100 %
  (2026-12-21, ID1). At 42 of them the posted capacity changed within three gas days and
  equalled the scheduled quantity in every cycle.
- **Options:** rank by utilization (D-010) or by lowest available capacity; show those 42
  mixed in, hide them, or list them apart.
- **Decision:** Rank by utilization of the latest cycle, ties by operating capacity. List
  the 42 as their own group. Points with capacity 0 are not ranked, but listed when gas is
  scheduled there. Always return full counts.
- **Why:** Lowest available capacity favours tiny meters. Hiding points would act on a
  guess: that the 42 follow a posting convention is our inference, not published.
- **To check with a domain expert:** whether Tallgrass sets capacity to the nominations at
  these points.
