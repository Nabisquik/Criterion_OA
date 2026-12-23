-- Part 3, one-time account setup. Run it once in a Snowsight worksheet, as a user
-- with the ACCOUNTADMIN role: select everything, then Run.
--
-- BEFORE RUNNING: replace <PASTE_PUBLIC_KEY> below, in the worksheet only, with the
-- one-line public key (README, "Snowflake setup"). Do not commit it here.
--
-- Safe to run again. The tables and the procedure come from 01 and 02, which
-- `make snowflake-setup` applies as the service user.

USE ROLE ACCOUNTADMIN;

CREATE WAREHOUSE IF NOT EXISTS CRITERION_WH
    WAREHOUSE_SIZE = XSMALL
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE;

CREATE DATABASE IF NOT EXISTS CRITERION;

-- CRITERION_SYNC loads the data and owns the schemas it creates in this database.
-- CRITERION_READER is for customers: 01_tables.sql lets it read one view.
CREATE ROLE IF NOT EXISTS CRITERION_SYNC;
CREATE ROLE IF NOT EXISTS CRITERION_READER;
GRANT ROLE CRITERION_SYNC TO ROLE SYSADMIN;
GRANT ROLE CRITERION_READER TO ROLE SYSADMIN;

GRANT USAGE ON WAREHOUSE CRITERION_WH TO ROLE CRITERION_SYNC;
GRANT USAGE ON WAREHOUSE CRITERION_WH TO ROLE CRITERION_READER;
GRANT USAGE, CREATE SCHEMA ON DATABASE CRITERION TO ROLE CRITERION_SYNC;
GRANT USAGE ON DATABASE CRITERION TO ROLE CRITERION_READER;

-- TYPE = SERVICE: no password and no Snowsight login, key pair only.
CREATE USER IF NOT EXISTS CRITERION_SYNC_SVC
    TYPE = SERVICE
    DEFAULT_ROLE = CRITERION_SYNC
    DEFAULT_WAREHOUSE = CRITERION_WH
    COMMENT = 'Part 3 sync from Postgres';
ALTER USER CRITERION_SYNC_SVC SET RSA_PUBLIC_KEY = '<PASTE_PUBLIC_KEY>';
GRANT ROLE CRITERION_SYNC TO USER CRITERION_SYNC_SVC;

-- Shows RSA_PUBLIC_KEY_FP (the key's fingerprint) when the key was accepted.
DESCRIBE USER CRITERION_SYNC_SVC;
