# Local Postgres (Docker) and Part 2 helpers.
# Recipes are POSIX sh. All psql runs inside the container over the local socket,
# using the container's own POSTGRES_* env vars, and never prints credentials.
# The one exception is `test`: pytest connects from the host, so that recipe
# exports .env into the environment of the pytest process only (nothing is
# echoed). The Python code reads only os.environ.

COMPOSE     := docker compose
EXEC        := $(COMPOSE) exec -T db
SAMPLE_DB   := criterion_sample
SAMPLE_SQL  := sql/part2/00_sample_flow_records.sql
PSQL_MAIN   := psql -X -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"
PSQL_SAMPLE := psql -X -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d $(SAMPLE_DB)

.DEFAULT_GOAL := help
.PHONY: help up down reset psql psql-sample load-sample part2 test lint

help:
	@echo "up           start Postgres and wait until healthy"
	@echo "down         stop Postgres (data kept)"
	@echo "reset        DELETE the data volume and restart (asks; CONFIRM=1 skips)"
	@echo "psql         psql shell on the main database"
	@echo "psql-sample  psql shell on $(SAMPLE_DB)"
	@echo "load-sample  drop, recreate and load $(SAMPLE_DB) from $(SAMPLE_SQL)"
	@echo "part2        load-sample, then run sql/part2/0[1-9]_*.sql in order"
	@echo "test         run pytest (needs make up; uses the criterion_test database)"
	@echo "lint         ruff check + ruff format --check"

up:
	$(COMPOSE) up -d --wait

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
