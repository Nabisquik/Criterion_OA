-- Change tracking for the Snowflake sync (D-004): pipeline.flow_raw.updated_at.
--
-- updated_at moves only when a business column changes, whoever writes the row.
-- load_date cannot do this job: it is now(), the transaction START time, so a
-- slow transaction can commit behind a watermark, and only load.py maintains it.
--
-- The trigger uses clock_timestamp(), read while the writer already holds its
-- table lock. The sync relies on that: it takes a SHARE lock (which waits for
-- every open writer) before it reads the upper bound of its window.
--
-- Additive and idempotent: runs on first start (empty volume) and through
-- `make migrate`, in one transaction, on an existing database. Existing rows get
-- the time of the migration; the first sync exports every row anyway.
--
-- Rollback:
--   DROP TRIGGER flow_raw_set_updated_at ON pipeline.flow_raw;
--   DROP FUNCTION pipeline.flow_raw_set_updated_at();
--   ALTER TABLE pipeline.flow_raw DROP COLUMN updated_at;

ALTER TABLE pipeline.flow_raw
    ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT clock_timestamp();

CREATE OR REPLACE FUNCTION pipeline.flow_raw_set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    -- Everything not listed here is a business column, so a column added later
    -- counts as one by default. Keep in step with sync/columns.py (tested).
    not_business CONSTANT text[] :=
        ARRAY['flow_uuid', 'scrape_date', 'file_name', 'load_date', 'updated_at'];
BEGIN
    IF TG_OP = 'UPDATE'
       AND (to_jsonb(NEW) - not_business) = (to_jsonb(OLD) - not_business) THEN
        NEW.updated_at := OLD.updated_at;  -- also undoes an attempt to set it by hand
    ELSE
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE TRIGGER flow_raw_set_updated_at
    BEFORE INSERT OR UPDATE ON pipeline.flow_raw
    FOR EACH ROW EXECUTE FUNCTION pipeline.flow_raw_set_updated_at();

CREATE INDEX IF NOT EXISTS ix_flow_raw_updated_at ON pipeline.flow_raw (updated_at);
