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
KEY_SQL     := db/init/02_flow_raw_natural_key.sql

.PHONY: help up down reset psql psql-sample load-sample part2 test lint \
        setup migrate run replay fixtures

help:
	@echo "setup        install Python packages and the Chromium browser for Playwright"
	@echo "up           start Postgres and wait until healthy"
	@echo "migrate      add the flow_raw natural-key constraint to an existing database"
	@echo "run          run the Part 1 pipeline (needs make up; ARGS=\"--pipelines alatenn\")"
	@echo "replay       re-load the saved raw files of a run, no network (RUN=<run_id>)"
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

# db/init runs only on an empty volume. This applies the (idempotent) constraint
# script to a database that already exists, so no data has to be deleted.
migrate:
	$(EXEC) sh -c '$(PSQL_MAIN) -q' < $(KEY_SQL)
	@echo "Applied $(KEY_SQL)"

# Part 1: scrape both sites and load pipeline.flow_raw. Exit code 0 = all good,
# 1 = at least one unit failed, 2 = configuration or database not usable.
run:
	@[ -f .env ] || { echo ".env not found: cp .env.example .env and set a password"; exit 1; }
	@set -a; . ./.env; set +a; uv run python -m criterion_pipeline run $(ARGS)

replay:
	@[ -n "$(RUN)" ] || { echo "usage: make replay RUN=<run_id>"; exit 1; }
	@set -a; . ./.env; set +a; uv run python -m criterion_pipeline replay --run "$(RUN)"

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
