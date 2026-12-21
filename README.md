# Criterion data engineer take-home

Design decisions are recorded one by one in [docs/DECISIONS.md](docs/DECISIONS.md)
(referred to below as D-001, D-002, ...). This README currently covers setup and
Part 1; Parts 2 to 4 are added as they are completed.

## Setup

Needs Docker, [uv](https://docs.astral.sh/uv/) and `make`.

```sh
cp .env.example .env      # then set a password
make setup                # Python packages + Chromium for Playwright
make up                   # Postgres 16 in Docker; creates pipeline.flow_raw
make migrate              # only for a database created before Part 1 existed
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
2 pipelines x 3 gas days x 5 cycles x 2 directions = 60 units, about 95 seconds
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
two full runs: `20261221T184143Z-d618` (first load) and `20261221T184330Z-1a7d`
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

Both sites map into the same columns through one normalizer. The full table is in
D-007; the choices that needed a decision:

| Topic | AlaTenn | Tallgrass | Choice |
|---|---|---|---|
| Intraday 3 | site code 6 | site code 6 | `cycle_id` 5; `cycle_desc` is `TIM/EVE/ID1/ID2/ID3` for both (D-016) |
| Direction | in each row | not in the file | Tallgrass: taken from the request. AlaTenn: the row must match the request |
| Scheduled quantity | `TotalSchdQty` | `NET_SCHD_QTY` | The site's available = capacity - **net** scheduled on every row (D-015) |
| `tsp` | DUNS | DUNS | As published. `tsp_short` stays NULL: it is a Criterion code |
| Design capacity | `DesignCapQty` | NULL | Tallgrass `CAP_QTY` is unconfirmed, so it is not mapped |
| "Best Available" | - | dropdown option 0 | Never requested: it is not a cycle |

Columns a site does not publish stay NULL. Nothing is derived from the patterns in
the Part 2 sample (`nomination_id`, `date_cycle_id`, ...).

### Validation (D-014)

- **Rejected** (to `rejects.csv`, never loaded): missing key column, wrong type or
  format, value too long, unknown cycle or direction code, negative quantity,
  available greater than operating capacity, a row that is not for the requested
  gas day / cycle / direction, a key that appears twice in one file, and
  **negative capacity**: scheduled greater than operating capacity, so capacity -
  scheduled is below zero. AlaTenn posts these with available shown as 0 (for
  example 020071: 560 / 2113 / 0); the condition is negative capacity even though
  the posted number is not.
- **Flagged** (loaded, listed in `flags.csv`): available != capacity - scheduled.
- Rejects never stop a run. A unit with more than 20 % rejects is marked failed and
  none of it is loaded, because that points at a layout change, not at bad rows.
  Rows rejected only for negative capacity don't count toward that limit: they are
  real postings, not a broken file.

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
WARNING run_id=20261221T184143Z-d618 unit pipeline=alatenn gas_day=2026-12-20 cycle=TIM direction=delivery status=loaded rows_parsed=62 inserted=56 updated=0 unchanged=0 rejected=6 flagged=0 raw_file=runs/.../raw/alatenn/2026-12-20/1-TIM_delivery.json
INFO run_id=20261221T184143Z-d618 summary pipeline=alatenn cycle=TIM units=6 loaded=6 not_available=0 failed=0 rows_parsed=210 inserted=192 updated=0 unchanged=0 rejected=18 flagged=0
INFO run_id=20261221T184143Z-d618 run finished exit_code=0 units=60 loaded=48 not_available=12 failed=0 rows_parsed=4668 ...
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
   compares the form's cycle options, Receipt/Delivery options and Download button,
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

- Tallgrass `CAP_QTY` is not loaded until it is confirmed to be design capacity.
- `post_time` is stored as the site publishes it (site local time); `scrape_date`
  is UTC.
- Tallgrass rows have no direction column, so direction rests on the request. The
  guards in D-019 cover the one failure mode observed.
- No alert on unusual row counts yet (see above).
