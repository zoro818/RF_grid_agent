-- get_serving_cells: derive the real serving cells for a grid from session data,
-- ranked by distinct-IMSI session count over the last 7 days.
--
-- Tech switch via UNION ALL + `tech = '<lit>'` guard.
-- TODO(schema): the session tables key on `geohash` (not geohash7) per the spec —
--               confirm the exact column, plus cell_id / imsi / circle_code / date.
-- TODO(5g-nsa): confirm 5G sessions here are not anchored through 4G cells in a way
--               that distorts serving-cell derivation for 5G grids.
-- Read-only.
CREATE OR REPLACE FUNCTION jio_mobility_prod.gold.get_serving_cells(
    geohash7_val  STRING,
    tech          STRING,
    circle        STRING
)
RETURNS TABLE (cell_id STRING, session_count BIGINT)
COMMENT 'Cell ids serving a grid, ranked by distinct-IMSI session count (7 days).'
RETURN
    SELECT cell_id, session_count FROM (
        SELECT cell_id, count(DISTINCT imsi) AS session_count
        FROM jio_mobility_prod.silver.nmhc_4g_intermediate_po
        WHERE tech = '4g'
          AND geohash = geohash7_val
          AND circle_code = circle
          AND date >= date_sub(current_date(), 7)
        GROUP BY cell_id
        UNION ALL
        SELECT cell_id, count(DISTINCT imsi) AS session_count
        FROM jio_mobility_prod.silver.nmhc_5g_intermediate_po
        WHERE tech = '5g'
          AND geohash = geohash7_val
          AND circle_code = circle
          AND date >= date_sub(current_date(), 7)
        GROUP BY cell_id
    )
    ORDER BY session_count DESC;
