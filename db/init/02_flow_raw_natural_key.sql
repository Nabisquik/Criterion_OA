-- Natural key of pipeline.flow_raw (D-002): one row per pipeline, location,
-- direction, gas day and cycle. The Part 1 load upserts on it, so re-running the
-- pipeline cannot create duplicates.
--
-- NULLS NOT DISTINCT (Postgres 15+): two rows with the same NULL in a key column
-- also collide, so a NULL can never be used to slip a duplicate in.
--
-- Kept apart from 01_flow_raw.sql, which stays a verbatim copy of the Reference
-- DDL. The Part 2 tests build on 01 alone, because they need to insert duplicate
-- keys to prove the quality checks catch them.
--
-- Idempotent: runs on first start (empty volume) and again through `make migrate`
-- on an existing database.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'uq_flow_raw_natural_key'
          AND conrelid = 'pipeline.flow_raw'::regclass
    ) THEN
        ALTER TABLE pipeline.flow_raw
            ADD CONSTRAINT uq_flow_raw_natural_key
            UNIQUE NULLS NOT DISTINCT (tsp, loc, loc_qti, eff_gas_day, cycle_id);
    END IF;
END
$$;
