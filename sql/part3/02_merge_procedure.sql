-- Part 3: merge one staged batch into FLOW_RAW (D-020, D-021).
--
-- One transaction: the rows, the watermark and the SYNC_RUNS entry are saved together
-- or not at all. Calling it again with the same sync id changes nothing.
--
--   P_SYNC_ID             the batch in FLOW_RAW_STAGING
--   P_EXPECTED_WATERMARK  the watermark the export started from (NULL = never synced)
--   P_NEW_WATERMARK       the export's upper bound
--   P_EXPECTED_ROWS       rows in the export file (Postgres has one per key)
--   P_MODE                'incremental', or 'full' = the batch is all of Postgres, so
--                         production rows missing from it are marked deleted (D-005)

CREATE OR REPLACE PROCEDURE MERGE_FLOW_RAW(
    P_SYNC_ID            VARCHAR,
    P_EXPECTED_WATERMARK TIMESTAMP_NTZ,
    P_NEW_WATERMARK      TIMESTAMP_NTZ,
    P_EXPECTED_ROWS      NUMBER,
    P_MODE               VARCHAR
)
RETURNS VARIANT
LANGUAGE SQL
EXECUTE AS OWNER
AS
$$
DECLARE
    v_watermark     TIMESTAMP_NTZ;
    v_done          NUMBER DEFAULT 0;
    v_staged        NUMBER DEFAULT 0;
    v_keys          NUMBER DEFAULT 0;
    v_stale         NUMBER DEFAULT 0;
    v_inserted      NUMBER DEFAULT 0;
    v_updated       NUMBER DEFAULT 0;
    v_deleted       NUMBER DEFAULT 0;
    v_result        VARIANT;
    bad_mode        EXCEPTION (-20001, 'P_MODE must be incremental or full');
    wrong_watermark EXCEPTION (-20002, 'Batch does not start at the current watermark: another sync has merged since it was exported');
    wrong_count     EXCEPTION (-20003, 'Staged keys do not match the number of exported rows: the load is incomplete');
    empty_full      EXCEPTION (-20004, 'A full batch with no rows would mark everything deleted');
BEGIN
    BEGIN TRANSACTION;

    IF (P_MODE NOT IN ('incremental', 'full')) THEN
        RAISE bad_mode;
    END IF;

    -- Take the lock first and read in a new statement, so that a sync that waited here
    -- sees what the other one committed.
    UPDATE SYNC_STATE SET TABLE_NAME = TABLE_NAME WHERE TABLE_NAME = 'FLOW_RAW';
    SELECT WATERMARK INTO :v_watermark FROM SYNC_STATE WHERE TABLE_NAME = 'FLOW_RAW';

    SELECT COUNT(*) INTO :v_done
    FROM SYNC_RUNS WHERE SYNC_ID = :P_SYNC_ID AND STATUS = 'succeeded';
    IF (v_done > 0) THEN
        SELECT OBJECT_CONSTRUCT(
                   'status', 'already_applied', 'staged', ROWS_STAGED, 'duplicates', DUPLICATES,
                   'inserted', INSERTED, 'updated', UPDATED, 'deleted', DELETED,
                   'unchanged', UNCHANGED, 'stale_skipped', STALE_SKIPPED)
        INTO :v_result
        FROM SYNC_RUNS WHERE SYNC_ID = :P_SYNC_ID AND STATUS = 'succeeded';
        ROLLBACK;
        RETURN v_result;
    END IF;

    IF (v_watermark IS DISTINCT FROM P_EXPECTED_WATERMARK) THEN
        RAISE wrong_watermark;
    END IF;

    SELECT COUNT(*) INTO :v_staged FROM FLOW_RAW_STAGING WHERE SYNC_ID = :P_SYNC_ID;
    SELECT COUNT(*) INTO :v_keys FROM (
        SELECT DISTINCT TSP, LOC, LOC_QTI, EFF_GAS_DAY, CYCLE_ID
        FROM FLOW_RAW_STAGING WHERE SYNC_ID = :P_SYNC_ID
    );
    IF (v_keys <> P_EXPECTED_ROWS) THEN
        RAISE wrong_count;
    END IF;
    IF (P_MODE = 'full' AND v_keys = 0) THEN
        RAISE empty_full;
    END IF;

    -- Staged rows older than production. Impossible in a normal run; reported if seen.
    SELECT COUNT(*) INTO :v_stale
    FROM (
        SELECT TSP, LOC, LOC_QTI, EFF_GAS_DAY, CYCLE_ID, MAX(UPDATED_AT) AS UPDATED_AT
        FROM FLOW_RAW_STAGING WHERE SYNC_ID = :P_SYNC_ID
        GROUP BY TSP, LOC, LOC_QTI, EFF_GAS_DAY, CYCLE_ID
    ) s
    JOIN FLOW_RAW t
      ON t.TSP IS NOT DISTINCT FROM s.TSP
     AND t.LOC IS NOT DISTINCT FROM s.LOC
     AND t.LOC_QTI IS NOT DISTINCT FROM s.LOC_QTI
     AND t.EFF_GAS_DAY IS NOT DISTINCT FROM s.EFF_GAS_DAY
     AND t.CYCLE_ID IS NOT DISTINCT FROM s.CYCLE_ID
    WHERE s.UPDATED_AT < t.UPDATED_AT;

    MERGE INTO FLOW_RAW t
    USING (
        -- Latest version of each key. The order is total, so ties always resolve the
        -- same way.
        SELECT *
        FROM FLOW_RAW_STAGING
        WHERE SYNC_ID = :P_SYNC_ID
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY TSP, LOC, LOC_QTI, EFF_GAS_DAY, CYCLE_ID
            ORDER BY UPDATED_AT DESC, LOAD_DATE DESC NULLS LAST, SCRAPE_DATE DESC NULLS LAST,
                     FLOW_UUID DESC, ROW_NO DESC
        ) = 1
    ) s
       ON t.TSP IS NOT DISTINCT FROM s.TSP
      AND t.LOC IS NOT DISTINCT FROM s.LOC
      AND t.LOC_QTI IS NOT DISTINCT FROM s.LOC_QTI
      AND t.EFF_GAS_DAY IS NOT DISTINCT FROM s.EFF_GAS_DAY
      AND t.CYCLE_ID IS NOT DISTINCT FROM s.CYCLE_ID
    WHEN MATCHED
        AND s.UPDATED_AT >= t.UPDATED_AT  -- "=": a full sync repairs a row changed only here
        AND (
            t.IS_DELETED
            OR s.DATE_CYCLE_ID IS DISTINCT FROM t.DATE_CYCLE_ID
            OR s.NOMINATION_ID IS DISTINCT FROM t.NOMINATION_ID
            OR s.METADATA_ID IS DISTINCT FROM t.METADATA_ID
            OR s.TSP_SHORT IS DISTINCT FROM t.TSP_SHORT
            OR s.TSP_NAME IS DISTINCT FROM t.TSP_NAME
            OR s.HOURLY_CYCLE_ID IS DISTINCT FROM t.HOURLY_CYCLE_ID
            OR s.CYCLE_NUM IS DISTINCT FROM t.CYCLE_NUM
            OR s.CYCLE_DESC IS DISTINCT FROM t.CYCLE_DESC
            OR s.EFF_GAS_DAY_TIME IS DISTINCT FROM t.EFF_GAS_DAY_TIME
            OR s.END_EFF_GAS_DAY IS DISTINCT FROM t.END_EFF_GAS_DAY
            OR s.END_EFF_GAS_DAY_TIME IS DISTINCT FROM t.END_EFF_GAS_DAY_TIME
            OR s.POST_DATE IS DISTINCT FROM t.POST_DATE
            OR s.POST_TIME IS DISTINCT FROM t.POST_TIME
            OR s.CAP_TYPE_DESC IS DISTINCT FROM t.CAP_TYPE_DESC
            OR s.LOC_PROP IS DISTINCT FROM t.LOC_PROP
            OR s.LOC_NAME IS DISTINCT FROM t.LOC_NAME
            OR s.LOC_SEGMENT IS DISTINCT FROM t.LOC_SEGMENT
            OR s.LOC_ZONE IS DISTINCT FROM t.LOC_ZONE
            OR s.FLOW_ID IS DISTINCT FROM t.FLOW_ID
            OR s.FLOW_SHORT IS DISTINCT FROM t.FLOW_SHORT
            OR s.LOC_PURP_DESC IS DISTINCT FROM t.LOC_PURP_DESC
            OR s.LOC_QTI_ID IS DISTINCT FROM t.LOC_QTI_ID
            OR s.LOC_QTI_SHORT IS DISTINCT FROM t.LOC_QTI_SHORT
            OR s.LOC_QTI_DESC IS DISTINCT FROM t.LOC_QTI_DESC
            OR s.MEAS_BASIS_DESC IS DISTINCT FROM t.MEAS_BASIS_DESC
            OR s.IT_ID IS DISTINCT FROM t.IT_ID
            OR s.IT_NUM IS DISTINCT FROM t.IT_NUM
            OR s.IT_DESC IS DISTINCT FROM t.IT_DESC
            OR s.DESIGN_CAPACITY IS DISTINCT FROM t.DESIGN_CAPACITY
            OR s.OPERATING_CAPACITY IS DISTINCT FROM t.OPERATING_CAPACITY
            OR s.SCHEDULED_QUANTITY IS DISTINCT FROM t.SCHEDULED_QUANTITY
            OR s.OPERATIONALLY_AVAILABLE IS DISTINCT FROM t.OPERATIONALLY_AVAILABLE
            OR s.UNSUBSCRIBED_CAPACITY IS DISTINCT FROM t.UNSUBSCRIBED_CAPACITY
            OR s.NO_NOTICE_QUANTITY IS DISTINCT FROM t.NO_NOTICE_QUANTITY
            OR s.STORAGE_CAPACITY IS DISTINCT FROM t.STORAGE_CAPACITY
            OR s.STORAGE_QUANTITY IS DISTINCT FROM t.STORAGE_QUANTITY
            OR s.STORAGE_PCT_FULL IS DISTINCT FROM t.STORAGE_PCT_FULL
            OR s.DESIGN_DESCRIPTION IS DISTINCT FROM t.DESIGN_DESCRIPTION
            OR s.BIDIRECTIONAL IS DISTINCT FROM t.BIDIRECTIONAL
            OR s.SOURCE_TYPE_ID IS DISTINCT FROM t.SOURCE_TYPE_ID
            OR s.LOC_KEY IS DISTINCT FROM t.LOC_KEY
            OR s.TSQ_SIGN IS DISTINCT FROM t.TSQ_SIGN
        )
    THEN UPDATE SET
        DATE_CYCLE_ID = s.DATE_CYCLE_ID,
        NOMINATION_ID = s.NOMINATION_ID,
        METADATA_ID = s.METADATA_ID,
        TSP_SHORT = s.TSP_SHORT,
        TSP_NAME = s.TSP_NAME,
        HOURLY_CYCLE_ID = s.HOURLY_CYCLE_ID,
        CYCLE_NUM = s.CYCLE_NUM,
        CYCLE_DESC = s.CYCLE_DESC,
        EFF_GAS_DAY_TIME = s.EFF_GAS_DAY_TIME,
        END_EFF_GAS_DAY = s.END_EFF_GAS_DAY,
        END_EFF_GAS_DAY_TIME = s.END_EFF_GAS_DAY_TIME,
        POST_DATE = s.POST_DATE,
        POST_TIME = s.POST_TIME,
        CAP_TYPE_DESC = s.CAP_TYPE_DESC,
        LOC_PROP = s.LOC_PROP,
        LOC_NAME = s.LOC_NAME,
        LOC_SEGMENT = s.LOC_SEGMENT,
        LOC_ZONE = s.LOC_ZONE,
        FLOW_ID = s.FLOW_ID,
        FLOW_SHORT = s.FLOW_SHORT,
        LOC_PURP_DESC = s.LOC_PURP_DESC,
        LOC_QTI_ID = s.LOC_QTI_ID,
        LOC_QTI_SHORT = s.LOC_QTI_SHORT,
        LOC_QTI_DESC = s.LOC_QTI_DESC,
        MEAS_BASIS_DESC = s.MEAS_BASIS_DESC,
        IT_ID = s.IT_ID,
        IT_NUM = s.IT_NUM,
        IT_DESC = s.IT_DESC,
        DESIGN_CAPACITY = s.DESIGN_CAPACITY,
        OPERATING_CAPACITY = s.OPERATING_CAPACITY,
        SCHEDULED_QUANTITY = s.SCHEDULED_QUANTITY,
        OPERATIONALLY_AVAILABLE = s.OPERATIONALLY_AVAILABLE,
        UNSUBSCRIBED_CAPACITY = s.UNSUBSCRIBED_CAPACITY,
        NO_NOTICE_QUANTITY = s.NO_NOTICE_QUANTITY,
        STORAGE_CAPACITY = s.STORAGE_CAPACITY,
        STORAGE_QUANTITY = s.STORAGE_QUANTITY,
        STORAGE_PCT_FULL = s.STORAGE_PCT_FULL,
        DESIGN_DESCRIPTION = s.DESIGN_DESCRIPTION,
        BIDIRECTIONAL = s.BIDIRECTIONAL,
        SOURCE_TYPE_ID = s.SOURCE_TYPE_ID,
        LOC_KEY = s.LOC_KEY,
        TSQ_SIGN = s.TSQ_SIGN,
        FLOW_UUID = s.FLOW_UUID,
        SCRAPE_DATE = s.SCRAPE_DATE,
        FILE_NAME = s.FILE_NAME,
        LOAD_DATE = s.LOAD_DATE,
        UPDATED_AT = s.UPDATED_AT,
        IS_DELETED = FALSE,
        DELETED_AT = NULL
    WHEN NOT MATCHED THEN INSERT (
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
    ) VALUES (
        s.FLOW_UUID,
        s.DATE_CYCLE_ID,
        s.NOMINATION_ID,
        s.METADATA_ID,
        s.TSP,
        s.TSP_SHORT,
        s.TSP_NAME,
        s.CYCLE_ID,
        s.HOURLY_CYCLE_ID,
        s.CYCLE_NUM,
        s.CYCLE_DESC,
        s.EFF_GAS_DAY,
        s.EFF_GAS_DAY_TIME,
        s.END_EFF_GAS_DAY,
        s.END_EFF_GAS_DAY_TIME,
        s.POST_DATE,
        s.POST_TIME,
        s.CAP_TYPE_DESC,
        s.LOC,
        s.LOC_PROP,
        s.LOC_NAME,
        s.LOC_SEGMENT,
        s.LOC_ZONE,
        s.FLOW_ID,
        s.FLOW_SHORT,
        s.LOC_PURP_DESC,
        s.LOC_QTI_ID,
        s.LOC_QTI_SHORT,
        s.LOC_QTI,
        s.LOC_QTI_DESC,
        s.MEAS_BASIS_DESC,
        s.IT_ID,
        s.IT_NUM,
        s.IT_DESC,
        s.DESIGN_CAPACITY,
        s.OPERATING_CAPACITY,
        s.SCHEDULED_QUANTITY,
        s.OPERATIONALLY_AVAILABLE,
        s.UNSUBSCRIBED_CAPACITY,
        s.NO_NOTICE_QUANTITY,
        s.STORAGE_CAPACITY,
        s.STORAGE_QUANTITY,
        s.STORAGE_PCT_FULL,
        s.DESIGN_DESCRIPTION,
        s.BIDIRECTIONAL,
        s.SOURCE_TYPE_ID,
        s.SCRAPE_DATE,
        s.LOC_KEY,
        s.FILE_NAME,
        s.TSQ_SIGN,
        s.LOAD_DATE,
        s.UPDATED_AT
    );
    SELECT "number of rows inserted", "number of rows updated" INTO :v_inserted, :v_updated
    FROM TABLE(RESULT_SCAN(LAST_QUERY_ID()));

    IF (P_MODE = 'full') THEN
        UPDATE FLOW_RAW t
        SET IS_DELETED = TRUE, DELETED_AT = SYSDATE()
        FROM (
            SELECT TSP, LOC, LOC_QTI, EFF_GAS_DAY, CYCLE_ID FROM FLOW_RAW WHERE NOT IS_DELETED
            MINUS  -- treats NULLs as equal, like the merge
            SELECT TSP, LOC, LOC_QTI, EFF_GAS_DAY, CYCLE_ID
            FROM FLOW_RAW_STAGING WHERE SYNC_ID = :P_SYNC_ID
        ) gone
        WHERE t.TSP IS NOT DISTINCT FROM gone.TSP
          AND t.LOC IS NOT DISTINCT FROM gone.LOC
          AND t.LOC_QTI IS NOT DISTINCT FROM gone.LOC_QTI
          AND t.EFF_GAS_DAY IS NOT DISTINCT FROM gone.EFF_GAS_DAY
          AND t.CYCLE_ID IS NOT DISTINCT FROM gone.CYCLE_ID;
        v_deleted := SQLROWCOUNT;
    END IF;

    UPDATE SYNC_STATE SET WATERMARK = :P_NEW_WATERMARK, SYNC_ID = :P_SYNC_ID
    WHERE TABLE_NAME = 'FLOW_RAW';

    INSERT INTO SYNC_RUNS (
        SYNC_ID, MODE, STATUS, WINDOW_LOW, WINDOW_HIGH, ROWS_EXPORTED, ROWS_STAGED, DUPLICATES,
        INSERTED, UPDATED, DELETED, UNCHANGED, STALE_SKIPPED, FINISHED_AT
    )
    SELECT
        :P_SYNC_ID, :P_MODE, 'succeeded', IFF(:P_MODE = 'full', NULL, :P_EXPECTED_WATERMARK),
        :P_NEW_WATERMARK, :P_EXPECTED_ROWS, :v_staged, :v_staged - :v_keys,
        :v_inserted, :v_updated, :v_deleted,
        :v_keys - :v_inserted - :v_updated - :v_stale, :v_stale, SYSDATE();

    -- This batch, and whatever runs that died before their merge left behind (D-022).
    -- DELETE, not TRUNCATE: TRUNCATE forgets which files were loaded and commits.
    DELETE FROM FLOW_RAW_STAGING;

    COMMIT;

    RETURN OBJECT_CONSTRUCT(
        'status', 'merged', 'staged', v_staged, 'duplicates', v_staged - v_keys,
        'inserted', v_inserted, 'updated', v_updated, 'deleted', v_deleted,
        'unchanged', v_keys - v_inserted - v_updated - v_stale, 'stale_skipped', v_stale);
EXCEPTION
    WHEN OTHER THEN
        ROLLBACK;
        RAISE;
END;
$$;
