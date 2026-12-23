# Local Postgres (Docker), the Part 1 pipeline and Part 2 helpers.
# Recipes are POSIX sh. All psql runs inside the container over the local socket,
# using the container's own POSTGRES_* env vars, and never prints credentials.
# The exceptions are `test`, `run` and `replay`: Python connects from the host,
# so those recipes export .env into the environment of that one process only
# (nothing is echoed). The Python code reads only os.environ.

COMPOSE     := docker compose
EXEC        := $(COMPOSE) exec -T db
SAMPLE_DB   := criterion_sample
SAMPLE_SQL  := sql/part2/00_sample_flow_records.sql
PSQL_MAIN   := psql -X -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"
PSQL_SAMPLE := psql -X -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d $(SAMPLE_DB)

.DEFAULT_GOAL := help
MIGRATIONS  := db/init/02_flow_raw_natural_key.sql db/init/03_flow_raw_change_tracking.sql

.PHONY: help up down reset psql psql-sample load-sample part2 test lint \
        setup migrate run replay fixtures \
        snowflake-setup sync reconcile verify-sync mcp-setup ask

help:
	@echo "setup        install Python packages and the Chromium browser for Playwright"
	@echo "up           start Postgres and wait until healthy"
	@echo "migrate      apply db/init/02 and 03 (key, change tracking) to an existing database"
	@echo "run          run the Part 1 pipeline (needs make up; ARGS=\"--pipelines alatenn\")"
	@echo "replay       re-load the saved raw files of a run, no network (RUN=<run_id>)"
	@echo "snowflake-setup  create the Snowflake tables and procedure (after sql/part3/00_setup.sql)"
	@echo "sync         send changes to Snowflake, then reconcile (ARGS=--full repairs and applies deletes)"
	@echo "reconcile    compare Postgres and Snowflake; exit 1 on any difference"
	@echo "verify-sync  prove the sync end to end in throwaway databases (needs Snowflake)"
	@echo "mcp-setup    create the read-only Postgres role of the MCP server and its .env.mcp"
	@echo "ask          ask Claude Code a question through the MCP server only (Q=\"...\")"
	@echo "fixtures     capture fresh test fixtures from the live sites (rarely needed)"
	@echo "down         stop Postgres (data kept)"
	@echo "reset        DELETE the data volume and restart (asks; CONFIRM=1 skips)"
	@echo "psql         psql shell on the main database"
	@echo "psql-sample  psql shell on $(SAMPLE_DB)"
	@echo "load-sample  drop, recreate and load $(SAMPLE_DB) from $(SAMPLE_SQL)"
	@echo "part2        load-sample, then run sql/part2/0[1-9]_*.sql in order"
	@echo "test         run pytest (needs make up; uses the criterion_test database)"
	@echo "lint         ruff check + ruff format --check"

setup:
	uv sync
	uv run playwright install chromium

up:
	$(COMPOSE) up -d --wait

# db/init runs only on an empty volume. This applies the (idempotent) scripts
# after 01 to a database that already exists, so no data has to be deleted. Each
# script is one transaction: it applies completely or not at all.
migrate:
	@for f in $(MIGRATIONS); do \
		$(EXEC) sh -c '$(PSQL_MAIN) -q --single-transaction' < "$$f" || exit 1; \
		echo "Applied $$f"; \
	done

# Part 1: scrape both sites and load pipeline.flow_raw. Exit code 0 = all good,
# 1 = at least one unit failed, 2 = configuration or database not usable.
run:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and set a password"; exit 1; }
	@set -a; . ./.env; set +a; uv run python -m criterion_pipeline run $(ARGS)

replay:
	@[ -n "$(RUN)" ] || { echo "usage: make replay RUN=<run_id>"; exit 1; }
	@set -a; . ./.env; set +a; uv run python -m criterion_pipeline replay --run "$(RUN)"

# Part 3: Snowflake (README, "Snowflake setup"). Exit codes as for `run`.
snowflake-setup reconcile:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and fill it in"; exit 1; }
	@set -a; . ./.env; set +a; uv run python -m criterion_pipeline $@

# Reconcile runs after every successful sync, so a mismatch fails this target.
sync:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and fill it in"; exit 1; }
	@set -a; . ./.env; set +a; \
		uv run python -m criterion_pipeline sync $(ARGS) && \
		uv run python -m criterion_pipeline reconcile

verify-sync:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and fill it in"; exit 1; }
	@set -a; . ./.env; set +a; uv run python scripts/verify_sync.py

# Part 4: the MCP server's own login. Generates the password; nothing to fill in.
mcp-setup:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and set a password"; exit 1; }
	@set -a; . ./.env; set +a; uv run python -m scripts.mcp_setup

# Needs the Claude Code CLI, signed in. Saves the transcript under docs/part4/.
ask:
	@uv run python -m scripts.ask_mcp "$(Q)"

#fixtures:
#	uv run python scripts/capture_fixtures.py

down:
	$(COMPOSE) down

reset:
	@if [ "$(CONFIRM)" != "1" ]; then \
		printf 'This deletes the Postgres volume and ALL its data. Continue? [y/N] '; \
		read ans; \
		case "$$ans" in y|Y) ;; *) echo "Aborted."; exit 1 ;; esac; \
	fi
	$(COMPOSE) down --volumes
	$(MAKE) up

psql:
	$(COMPOSE) exec db sh -c '$(PSQL_MAIN)'

psql-sample:
	$(COMPOSE) exec db sh -c '$(PSQL_SAMPLE)'

# criterion_sample is owned entirely by this target (D-001, D-008): it is
# recreated on every run, so the result is always exactly the source rows.
# DROP/CREATE DATABASE cannot run inside a transaction, so they go first as
# separate statements; the load itself is one transaction that stops on error.
load-sample:
	$(EXEC) sh -c '$(PSQL_MAIN) -q -c "DROP DATABASE IF EXISTS $(SAMPLE_DB) WITH (FORCE)" -c "CREATE DATABASE $(SAMPLE_DB)"'
	$(EXEC) sh -c '$(PSQL_SAMPLE) -q --single-transaction' < $(SAMPLE_SQL)
	@printf 'Loaded %s rows into %s.pipeline.flow_raw\n' \
		"$$($(EXEC) sh -c '$(PSQL_SAMPLE) -tA -c "SELECT count(*) FROM pipeline.flow_raw"')" $(SAMPLE_DB)

part2: load-sample
	@set -- sql/part2/0[1-9]_*.sql; \
	if [ ! -e "$$1" ]; then echo "No Part 2 queries yet."; exit 0; fi; \
	for f in "$$@"; do \
		echo "== $$f"; \
		$(EXEC) sh -c '$(PSQL_SAMPLE)' < "$$f" || exit 1; \
	done

# Tests run on the host and connect to Postgres on 127.0.0.1:POSTGRES_PORT.
# Each test works inside a rolled-back transaction in criterion_test.
# Extra pytest arguments: make test PYTEST_ARGS="-k latest -x"
test:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and set a password"; exit 1; }
	@set -a; . ./.env; set +a; uv run pytest $(PYTEST_ARGS)

lint:
	uv run ruff check .
	uv run ruff format --check .
