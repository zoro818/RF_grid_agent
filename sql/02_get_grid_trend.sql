-- get_grid_trend: 7-day RSRP / throughput series for one grid (for trend direction).
--
-- Tech switch via UNION ALL + `tech = '<lit>'` guard (SQL can't parametrize tables).
-- TODO(schema): confirm date / avg_rsrp / avg_throughput / geohash7 / circle_code.
-- Read-only.
CREATE OR REPLACE FUNCTION jio_mobility_prod.gold.get_grid_trend(
    geohash7_val  STRING,
    tech          STRING,
    circle        STRING
)
RETURNS TABLE (date DATE, avg_rsrp DOUBLE, avg_throughput DOUBLE)
COMMENT 'Last 7 days of RSRP/throughput for one grid, ordered by date.'
RETURN
    SELECT * FROM (
        SELECT date, avg_rsrp, avg_throughput
        FROM jio_mobility_prod.gold.gridx_network_kpi_4g_grids_unique_po
        WHERE tech = '4g'
          AND geohash7 = geohash7_val
          AND circle_code = circle
          AND date BETWEEN date_sub(current_date(), 7) AND current_date()
        UNION ALL
        SELECT date, avg_rsrp, avg_throughput
        FROM jio_mobility_prod.gold.gridx_network_kpi_5g_grids_unique_po
        WHERE tech = '5g'
          AND geohash7 = geohash7_val
          AND circle_code = circle
          AND date BETWEEN date_sub(current_date(), 7) AND current_date()
    )
    ORDER BY date;
