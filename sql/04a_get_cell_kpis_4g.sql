-- get_cell_kpis_4g: per-cell daily 4G KPIs for one cell on a date.
-- Separate from the 5G variant because the two cell-master tables differ in schema
-- and SQL can't switch table names inside one function body.
-- TODO(schema): confirm cell_id / circle_code / date and the KPI columns the
--               classifier reads (throughput, RRC setup failure %, PRB utilization %).
-- Read-only.
CREATE OR REPLACE FUNCTION jio_mobility_prod.gold.get_cell_kpis_4g(
    cell_id_val  STRING,
    circle       STRING,
    target_date  DATE
)
RETURNS TABLE
COMMENT 'All daily 4G KPI columns for one cell on a date.'
RETURN
    SELECT *
    FROM jio_mobility_prod.gold.sm_4g_daily_cell_kpi_master
    WHERE cell_id = cell_id_val
      AND circle_code = circle
      AND date = target_date;
