-- Part 3: Snowflake objects of the sync. Applied by `make snowflake-setup` as
-- CRITERION_SYNC, into the schema SNOWFLAKE_SCHEMA. Safe to run again: nothing that
-- holds data is replaced.
--
-- Types: every timestamp is TIMESTAMP_NTZ, so no session setting can shift it.
-- FLOAT is a double, like Postgres `double precision`. CHAR(3) does not pad, so values are kept as sent.

-- The production table. One row per natural key (TSP, LOC, LOC_QTI, EFF_GAS_DAY,
-- CYCLE_ID). Snowflake does not enforce UNIQUE, so MERGE_FLOW_RAW is the only
-- writer, and the reconciliation checks for duplicates.
CREATE TABLE IF NOT EXISTS FLOW_RAW (
    FLOW_UUID               VARCHAR(36),
    DATE_CYCLE_ID           NUMBER(19,0),
    NOMINATION_ID           VARCHAR(36),
    METADATA_ID             VARCHAR(30),
    TSP                     VARCHAR(15),
    TSP_SHORT               CHAR(3),
    TSP_NAME                VARCHAR(100),
    CYCLE_ID                NUMBER(5,0),
    HOURLY_CYCLE_ID         NUMBER(10,0),
    CYCLE_NUM               NUMBER(5,0),
    CYCLE_DESC              VARCHAR(30),
    EFF_GAS_DAY             DATE,
    EFF_GAS_DAY_TIME        VARCHAR(15),
    END_EFF_GAS_DAY         DATE,
    END_EFF_GAS_DAY_TIME    VARCHAR(15),
    POST_DATE               DATE,
    POST_TIME               VARCHAR(25),
    CAP_TYPE_DESC           VARCHAR(75),
    LOC                     VARCHAR(15),
    LOC_PROP                VARCHAR(15),
    LOC_NAME                VARCHAR(150),
    LOC_SEGMENT             VARCHAR(25),
    LOC_ZONE                VARCHAR(25),
    FLOW_ID                 NUMBER(5,0),
    FLOW_SHORT              VARCHAR(25),
    LOC_PURP_DESC           VARCHAR(50),
    LOC_QTI_ID              NUMBER(5,0),
    LOC_QTI_SHORT           CHAR(3),
    LOC_QTI                 VARCHAR(10),
    LOC_QTI_DESC            VARCHAR(75),
    MEAS_BASIS_DESC         VARCHAR(75),
    IT_ID                   NUMBER(5,0),
    IT_NUM                  NUMBER(5,0),
    IT_DESC                 VARCHAR(75),
    DESIGN_CAPACITY         FLOAT,
    OPERATING_CAPACITY      FLOAT,
    SCHEDULED_QUANTITY      FLOAT,
    OPERATIONALLY_AVAILABLE FLOAT,
    UNSUBSCRIBED_CAPACITY   FLOAT,
    NO_NOTICE_QUANTITY      FLOAT,
    STORAGE_CAPACITY        FLOAT,
    STORAGE_QUANTITY        FLOAT,
    STORAGE_PCT_FULL        NUMBER(3,2),
    DESIGN_DESCRIPTION      VARCHAR(25),
    BIDIRECTIONAL           VARCHAR(25),
    SOURCE_TYPE_ID          NUMBER(10,0),
    SCRAPE_DATE             TIMESTAMP_NTZ(6),
    LOC_KEY                 VARCHAR(20),
    FILE_NAME               VARCHAR(255),
    TSQ_SIGN                NUMBER(5,0),
    LOAD_DATE               TIMESTAMP_NTZ(6),
    UPDATED_AT              TIMESTAMP_NTZ(6) NOT NULL COMMENT 'Postgres updated_at, UTC (D-004)',
    IS_DELETED              BOOLEAN NOT NULL DEFAULT FALSE COMMENT 'Row no longer in Postgres (D-005)',
    DELETED_AT              TIMESTAMP_NTZ(6) COMMENT 'UTC'
);

-- What customers read: no deleted rows.
CREATE OR REPLACE VIEW FLOW_RAW_CURRENT COPY GRANTS AS
SELECT
    FLOW_UUID,
    DATE_CYCLE_ID,
    NOMINATION_ID,
    METADATA_ID,
    TSP,
    TSP_SHORT,
    TSP_NAME,
    CYCLE_ID,
    HOURLY_CYCLE_ID,
    CYCLE_NUM,
    CYCLE_DESC,
    EFF_GAS_DAY,
    EFF_GAS_DAY_TIME,
    END_EFF_GAS_DAY,
    END_EFF_GAS_DAY_TIME,
    POST_DATE,
    POST_TIME,
    CAP_TYPE_DESC,
    LOC,
    LOC_PROP,
    LOC_NAME,
    LOC_SEGMENT,
    LOC_ZONE,
    FLOW_ID,
    FLOW_SHORT,
    LOC_PURP_DESC,
    LOC_QTI_ID,
    LOC_QTI_SHORT,
    LOC_QTI,
    LOC_QTI_DESC,
    MEAS_BASIS_DESC,
    IT_ID,
    IT_NUM,
    IT_DESC,
    DESIGN_CAPACITY,
    OPERATING_CAPACITY,
    SCHEDULED_QUANTITY,
    OPERATIONALLY_AVAILABLE,
    UNSUBSCRIBED_CAPACITY,
    NO_NOTICE_QUANTITY,
    STORAGE_CAPACITY,
    STORAGE_QUANTITY,
    STORAGE_PCT_FULL,
    DESIGN_DESCRIPTION,
    BIDIRECTIONAL,
    SOURCE_TYPE_ID,
    SCRAPE_DATE,
    LOC_KEY,
    FILE_NAME,
    TSQ_SIGN,
    LOAD_DATE,
    UPDATED_AT
FROM FLOW_RAW
WHERE NOT IS_DELETED;

-- Rows of one or more sync runs, waiting for the merge. SYNC_ID and ROW_NO come from
-- the export file. Transient: it can always be exported again.
CREATE TRANSIENT TABLE IF NOT EXISTS FLOW_RAW_STAGING (
    SYNC_ID                 VARCHAR(30) NOT NULL,
    ROW_NO                  NUMBER(19,0) NOT NULL,
    FLOW_UUID               VARCHAR(36),
    DATE_CYCLE_ID           NUMBER(19,0),
    NOMINATION_ID           VARCHAR(36),
    METADATA_ID             VARCHAR(30),
    TSP                     VARCHAR(15),
    TSP_SHORT               CHAR(3),
    TSP_NAME                VARCHAR(100),
    CYCLE_ID                NUMBER(5,0),
    HOURLY_CYCLE_ID         NUMBER(10,0),
    CYCLE_NUM               NUMBER(5,0),
    CYCLE_DESC              VARCHAR(30),
    EFF_GAS_DAY             DATE,
    EFF_GAS_DAY_TIME        VARCHAR(15),
    END_EFF_GAS_DAY         DATE,
    END_EFF_GAS_DAY_TIME    VARCHAR(15),
    POST_DATE               DATE,
    POST_TIME               VARCHAR(25),
    CAP_TYPE_DESC           VARCHAR(75),
    LOC                     VARCHAR(15),
    LOC_PROP                VARCHAR(15),
    LOC_NAME                VARCHAR(150),
    LOC_SEGMENT             VARCHAR(25),
    LOC_ZONE                VARCHAR(25),
    FLOW_ID                 NUMBER(5,0),
    FLOW_SHORT              VARCHAR(25),
    LOC_PURP_DESC           VARCHAR(50),
    LOC_QTI_ID              NUMBER(5,0),
    LOC_QTI_SHORT           CHAR(3),
    LOC_QTI                 VARCHAR(10),
    LOC_QTI_DESC            VARCHAR(75),
    MEAS_BASIS_DESC         VARCHAR(75),
    IT_ID                   NUMBER(5,0),
    IT_NUM                  NUMBER(5,0),
    IT_DESC                 VARCHAR(75),
    DESIGN_CAPACITY         FLOAT,
    OPERATING_CAPACITY      FLOAT,
    SCHEDULED_QUANTITY      FLOAT,
    OPERATIONALLY_AVAILABLE FLOAT,
    UNSUBSCRIBED_CAPACITY   FLOAT,
    NO_NOTICE_QUANTITY      FLOAT,
    STORAGE_CAPACITY        FLOAT,
    STORAGE_QUANTITY        FLOAT,
    STORAGE_PCT_FULL        NUMBER(3,2),
    DESIGN_DESCRIPTION      VARCHAR(25),
    BIDIRECTIONAL           VARCHAR(25),
    SOURCE_TYPE_ID          NUMBER(10,0),
    SCRAPE_DATE             TIMESTAMP_NTZ(6),
    LOC_KEY                 VARCHAR(20),
    FILE_NAME               VARCHAR(255),
    TSQ_SIGN                NUMBER(5,0),
    LOAD_DATE               TIMESTAMP_NTZ(6),
    UPDATED_AT              TIMESTAMP_NTZ(6) NOT NULL
)
DATA_RETENTION_TIME_IN_DAYS = 0;

-- How far production has got (D-020). NULL = never synced.
CREATE TABLE IF NOT EXISTS SYNC_STATE (
    TABLE_NAME              VARCHAR(30) NOT NULL,
    WATERMARK               TIMESTAMP_NTZ(6) COMMENT 'UTC; every change up to and including it is merged',
    SYNC_ID                 VARCHAR(30) COMMENT 'Run that set it'
);
INSERT INTO SYNC_STATE (TABLE_NAME)
SELECT 'FLOW_RAW' WHERE NOT EXISTS (SELECT 1 FROM SYNC_STATE WHERE TABLE_NAME = 'FLOW_RAW');

-- One row per run. Successes are written by MERGE_FLOW_RAW, in the merge's own
-- transaction; failures by the Python side when Snowflake is reachable.
CREATE TABLE IF NOT EXISTS SYNC_RUNS (
    SYNC_ID                 VARCHAR(30) NOT NULL,
    MODE                    VARCHAR(12) NOT NULL,
    STATUS                  VARCHAR(10) NOT NULL,
    WINDOW_LOW              TIMESTAMP_NTZ(6),
    WINDOW_HIGH             TIMESTAMP_NTZ(6),
    ROWS_EXPORTED           NUMBER,
    ROWS_STAGED             NUMBER,
    DUPLICATES              NUMBER,
    INSERTED                NUMBER,
    UPDATED                 NUMBER,
    DELETED                 NUMBER,
    UNCHANGED               NUMBER,
    STALE_SKIPPED           NUMBER,
    FAILED_STEP             VARCHAR(20),
    ERROR                   VARCHAR(2000),
    FINISHED_AT             TIMESTAMP_NTZ(6) NOT NULL
);

CREATE STAGE IF NOT EXISTS SYNC_STAGE;

-- Reads what sync/export.py writes (D-023): an unquoted empty field is NULL, "" is an
-- empty string, and a backslash is only a backslash.
CREATE OR REPLACE FILE FORMAT FLOW_RAW_CSV
    TYPE = CSV
    COMPRESSION = GZIP
    ENCODING = 'UTF8'
    FIELD_OPTIONALLY_ENCLOSED_BY = '"'
    EMPTY_FIELD_AS_NULL = TRUE
    NULL_IF = ()
    ESCAPE = NONE
    ESCAPE_UNENCLOSED_FIELD = NONE
    TRIM_SPACE = FALSE
    ERROR_ON_COLUMN_COUNT_MISMATCH = TRUE
    DATE_FORMAT = 'YYYY-MM-DD'
    TIMESTAMP_FORMAT = 'YYYY-MM-DD HH24:MI:SS.FF6';

-- Customers get the view and nothing else in this schema.
EXECUTE IMMEDIATE $$
BEGIN
    EXECUTE IMMEDIATE 'GRANT USAGE ON SCHEMA ' || CURRENT_SCHEMA() || ' TO ROLE CRITERION_READER';
    GRANT SELECT ON VIEW FLOW_RAW_CURRENT TO ROLE CRITERION_READER;
END;
$$;
