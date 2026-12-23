# CLAUDE.md — Criterion data engineer take-home

## Context
Production-grade data pipeline for a take-home exercise. Graders judge it on
correctness, AI fluency, production thinking and communication. Code that runs
is not enough: the data must match the source.

- Requirements: `docs/ASSIGNMENT.md` (the PDF in `docs/assignment/` is the
  source of truth). Read only the part you're working on.
- Decisions already made: `docs/DECISIONS.md`. Follow them. If a request
  conflicts with the spec or a decision, say so before writing code.

## Current focus
<!-- Update at the start of each session -->
Part: _ | Goal: _ | Done so far: _

## Parts
1. Scrape operationally available capacity (AlaTenn via Quorum, Tallgrass
   Interstate Gas Transmission) -> `pipeline.flow_raw` in local Postgres.
2. Data-quality SQL and a review of an AI-written query (Blue Lake sample).
3. Incremental, re-runnable sync Postgres -> Snowflake with a MERGE procedure
   and a reconciliation check.
4. A small read-only MCP server over `flow_raw`.

## Domain rules (never guess; ask)
- Cycle order within a gas day: Timely (cycle_id 1) < Evening (2) < ID1 (3)
  < ID2 (4) < ID3 (5). Later cycles supersede earlier ones.
- `cycle_id = 0` ("Criterion Estimate") is our own estimate, not a pipeline
  posting. Use it only when no pipeline cycle exists for that location,
  direction and gas day.
- Direction: Receipt = `loc_qti 'RPQ'`, Delivery = `'DPQ'`.
- `operationally_available` should equal `operating_capacity - scheduled_quantity`.
- Capacities and quantities are never negative, and scheduled_quantity should
  not exceed operating_capacity.
- `tsp`, `tsp_short` and `tsp_name` identify the pipeline. Columns a site
  doesn't publish stay NULL. Never fill them with guesses.
- Patterns in the sample data (`date_cycle_id`, `nomination_id` formats) are
  observations, not specs. Check them against the data before relying on them.

## Architecture (Part 1)
- `src/criterion_pipeline/adapters/<pipeline>.py`: site-specific fetch and
  parse only. Returns plain records. No DB code, no validation.
- `normalize.py`: one shared mapping from adapter records to `flow_raw` columns.
- `validate.py`: checks every row. Failures go to `rejects/` with a reason,
  never into the table.
- `load.py`: idempotent load on the natural key in DECISIONS.md. Running it
  twice must not create duplicates.
- Raw responses are saved before parsing:
  `raw/<pipeline>/<gas_day>/<cycle>_<direction>.<ext>`.
- Adding a third pipeline should mean one new adapter plus registering it.

## Hard rules
- Never invent a site's HTML structure, URL, parameters or API. Work only from
  saved fixtures or what I give you; otherwise ask.
- Never generate test assertions from the code's own output. Expected values
  come from the source site or from me.
- Tests use `tests/fixtures/` only, never live sites.
- Secrets come only from environment variables. Never read `.env`, and never
  hardcode, log or print credentials.
- No destructive SQL or git (DROP, TRUNCATE, unscoped DELETE, force push,
  `make reset`) without asking.
- No silent failures: every caught exception is logged with context or re-raised.

## Code conventions
- Python 3.12, `uv`, `ruff`, `pytest`, type hints everywhere.
- Structured logging per run: pipeline, gas_day, cycle, direction,
  rows_loaded, rows_rejected.
- Parameterized SQL only. No string-formatted queries.
- Small, focused functions. Add a dependency only with `uv add`, and say why.

## How to work with me
1. For anything beyond a small fix, propose a plan and wait for my OK.
2. Make small changes, one concern at a time.
3. After each change, say what changed, how to verify it, and what's still
   unverified or assumed.
4. Run `make test` and `make lint` before saying something is done.
5. When you make an assumption about the data or a site, say so explicitly so
   I can check it.
6. If you spot a decision that belongs in `docs/DECISIONS.md`, flag it. Don't
   decide it yourself.

## Commands
- `make up` / `make down`: start (waits for healthy) / stop Postgres in Docker;
  schema auto-created from reference on first start
- `make reset`: delete the data volume and restart (asks; `CONFIRM=1` skips)
- `make psql-sample`: psql shell on `criterion_sample`
- `make part2`: reload the sample, then run `sql/part2/0[1-9]_*.sql` in order
- `make load-sample`: (re)create `criterion_sample` and load the Blue Lake sample
- `make run`: run the full Part 1 pipeline
- `make snowflake-setup`: create the Snowflake tables and procedure
- `make sync` / `make reconcile`: Part 3 sync (then reconcile) / compare only
- `make verify-sync`: live proof of the sync in throwaway databases
- `make mcp-setup`: create the MCP server's read-only login (`.env.mcp`)
- `make ask Q="..."`: ask Claude Code through the MCP server, save the transcript
- `make test` / `make lint`
- `make psql`: open a psql shell

## Layout
- `docs/`: ASSIGNMENT.md, DECISIONS.md; original PDF in `docs/assignment/`
- `db/init/`: schema DDL
- `src/criterion_pipeline/`: Part 1 code; `sync/` is Part 3 (export, load, reconcile)
- `tests/`, `tests/fixtures/`: tests and saved responses
- `raw/`, `rejects/`: pipeline outputs (one full run is committed)
- `sql/part2/`: sample data, latest-value query, quality checks, corrected AI query
- `sql/part3/`: Snowflake setup, DDL and MERGE procedure
- `mcp_server/`: Part 4; its role is in `sql/part4/`, transcripts in `docs/part4/`
- `ai_history/`: transcripts and PROMPT_LOG.md