-- get_cell_kpis_5g: per-cell daily 5G KPIs for one cell on a date.
-- Separate from the 4G variant (different schema; SQL can't switch tables).
-- TODO(schema): confirm cell_id / circle_code / date and the KPI columns the
--               classifier reads (throughput, spectral efficiency, reliability).
-- Read-only.
CREATE OR REPLACE FUNCTION jio_mobility_prod.gold.get_cell_kpis_5g(
    cell_id_val  STRING,
    circle       STRING,
    target_date  DATE
)
RETURNS TABLE
COMMENT 'All daily 5G KPI columns for one cell on a date.'
RETURN
    SELECT *
    FROM jio_mobility_prod.gold.er_5g_daily_cell_kpi_master
    WHERE cell_id = cell_id_val
      AND circle_code = circle
      AND date = target_date;
