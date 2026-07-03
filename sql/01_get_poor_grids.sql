-- get_poor_grids: flag poor-performing geohash7 grids for a circle on a date.
--
-- SQL cannot parametrize a table name, so the tech switch is done with a
-- UNION ALL where a `tech = '<lit>'` guard makes exactly one branch active.
--
-- TODO(schema): confirm geohash7 / circle_code / date / avg_rsrp / avg_throughput
--               against DESCRIBE TABLE on both gridx tables.
-- Read-only.
CREATE OR REPLACE FUNCTION jio_mobility_prod.gold.get_poor_grids(
    tech            STRING,
    circle          STRING,
    rsrp_threshold  DOUBLE,
    target_date     DATE
)
RETURNS TABLE (geohash7 STRING, avg_rsrp DOUBLE, avg_throughput DOUBLE)
COMMENT 'Flagged geohash7 grids below the RSRP threshold for a circle/tech/date.'
RETURN
    SELECT geohash7, avg_rsrp, avg_throughput
    FROM jio_mobility_prod.gold.gridx_network_kpi_4g_grids_unique_po
    WHERE tech = '4g'
      AND circle_code = circle
      AND date = target_date
      AND avg_rsrp < rsrp_threshold
    UNION ALL
    SELECT geohash7, avg_rsrp, avg_throughput
    FROM jio_mobility_prod.gold.gridx_network_kpi_5g_grids_unique_po
    WHERE tech = '5g'
      AND circle_code = circle
      AND date = target_date
      AND avg_rsrp < rsrp_threshold;
