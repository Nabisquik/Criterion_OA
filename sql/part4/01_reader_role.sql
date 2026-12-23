-- Part 4: the login role of the MCP server (D-026). Applied by `make mcp-setup`, which
-- also sets the password; no secret belongs in this file.
--
-- The grants are the read-only guarantee. The role settings below them are a second
-- layer: a session could switch them off, but it would still hold no write privilege.
--
-- Idempotent, one transaction. Rollback:
--   DROP OWNED BY criterion_mcp;
--   DROP ROLE criterion_mcp;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'criterion_mcp') THEN
        CREATE ROLE criterion_mcp;
    END IF;
END
$$;

ALTER ROLE criterion_mcp WITH
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT
    CONNECTION LIMIT 10;

ALTER ROLE criterion_mcp SET default_transaction_read_only = on;
ALTER ROLE criterion_mcp SET statement_timeout = '5s';
ALTER ROLE criterion_mcp SET lock_timeout = '2s';
ALTER ROLE criterion_mcp SET idle_in_transaction_session_timeout = '10s';

-- Start from nothing, so a privilege granted by hand does not survive a re-run.
REVOKE ALL ON ALL TABLES IN SCHEMA pipeline FROM criterion_mcp;
REVOKE ALL ON SCHEMA pipeline FROM criterion_mcp;

GRANT USAGE ON SCHEMA pipeline TO criterion_mcp;
GRANT SELECT ON pipeline.flow_raw TO criterion_mcp;
