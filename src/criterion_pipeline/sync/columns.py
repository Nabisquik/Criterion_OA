"""The one list of synced columns, used by the export, the COPY and the reconciliation.

sql/part3/*.sql spells the same columns out, so a reviewer can read them there.
tests/part3 fails if the SQL, the Postgres table or the trigger disagrees with this
list.
"""

from __future__ import annotations

from criterion_pipeline.normalize import NATURAL_KEY

# flow_raw columns that describe the load, not the posting. A difference in these is
# never a change (the updated_at trigger ignores them too).
BOOKKEEPING = ("flow_uuid", "scrape_date", "file_name", "load_date")

# Every column of the assignment's flow_raw, in table order.
TABLE_COLUMNS = (
    "flow_uuid",
    "date_cycle_id",
    "nomination_id",
    "metadata_id",
    "tsp",
    "tsp_short",
    "tsp_name",
    "cycle_id",
    "hourly_cycle_id",
    "cycle_num",
    "cycle_desc",
    "eff_gas_day",
    "eff_gas_day_time",
    "end_eff_gas_day",
    "end_eff_gas_day_time",
    "post_date",
    "post_time",
    "cap_type_desc",
    "loc",
    "loc_prop",
    "loc_name",
    "loc_segment",
    "loc_zone",
    "flow_id",
    "flow_short",
    "loc_purp_desc",
    "loc_qti_id",
    "loc_qti_short",
    "loc_qti",
    "loc_qti_desc",
    "meas_basis_desc",
    "it_id",
    "it_num",
    "it_desc",
    "design_capacity",
    "operating_capacity",
    "scheduled_quantity",
    "operationally_available",
    "unsubscribed_capacity",
    "no_notice_quantity",
    "storage_capacity",
    "storage_quantity",
    "storage_pct_full",
    "design_description",
    "bidirectional",
    "source_type_id",
    "scrape_date",
    "loc_key",
    "file_name",
    "tsq_sign",
    "load_date",
)

KEY_COLUMNS = NATURAL_KEY  # D-002, D-021
VALUE_COLUMNS = tuple(c for c in TABLE_COLUMNS if c not in KEY_COLUMNS + BOOKKEEPING)

VERSION_COLUMN = "updated_at"  # D-004
SOURCE_COLUMNS = (*TABLE_COLUMNS, VERSION_COLUMN)
# Columns of the export file and of FLOW_RAW_STAGING, in file order.
EXPORT_COLUMNS = ("sync_id", "row_no", *SOURCE_COLUMNS)
