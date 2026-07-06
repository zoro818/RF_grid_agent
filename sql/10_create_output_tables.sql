-- Materialized output tables written by the daily 06:00 Grid RCA batch.
-- Mode B reads these (small, pre-filtered to poor grids + top cells) and connects
-- them into a verdict. All three are keyed by (circle_code, tech, date) so a run
-- can overwrite just its own partition (Delta replaceWhere).
--
-- TODO(schema): column names mirror the assumed source schema — reconcile if needed.

-- 1. Poor grids + their trend direction (get_poor_grids + get_grid_trend).
CREATE TABLE IF NOT EXISTS jio_mobility_prod.gold.grid_rca_poor_grids_trend (
    circle_code      STRING,
    tech             STRING,
    geohash7         STRING,
    date             DATE,
    avg_rsrp         DOUBLE,
    avg_throughput   DOUBLE,
    trend_direction  STRING,        -- worsening | improving | flat | unknown
    computed_at      TIMESTAMP
) USING DELTA;

-- 2. Top-N serving cells per grid (get_serving_cells).
CREATE TABLE IF NOT EXISTS jio_mobility_prod.gold.grid_rca_grid_serving_cells (
    circle_code      STRING,
    tech             STRING,
    geohash7         STRING,
    date             DATE,
    cell_id          STRING,
    session_count    BIGINT,
    rank             INT,           -- 1 = most sessions
    computed_at      TIMESTAMP
) USING DELTA;

-- 3. Cell KPIs for those serving cells, normalized to the metrics the classifier
--    uses, plus the derived health flag (get_cell_kpis + health assessment).
CREATE TABLE IF NOT EXISTS jio_mobility_prod.gold.grid_rca_cell_kpis (
    circle_code             STRING,
    tech                    STRING,
    date                    DATE,
    cell_id                 STRING,
    session_count           BIGINT,
    throughput_mbps         DOUBLE,
    rrc_setup_failure_pct   DOUBLE,
    prb_utilization_pct     DOUBLE,
    healthy                 BOOLEAN,
    kpi_summary             STRING,
    computed_at             TIMESTAMP
) USING DELTA;

-- 4. Circle-level daily briefing, written by the 08:00 summary run.
CREATE TABLE IF NOT EXISTS jio_mobility_prod.gold.grid_rca_daily_summary (
    circle_code       STRING,
    tech              STRING,
    date              DATE,
    total_poor_grids  INT,
    cell_issue        INT,
    coverage_issue    INT,
    multi_cell_issue  INT,
    insufficient_data INT,
    report_text       STRING,        -- the plain-language briefing (LLM)
    generated_at      TIMESTAMP
) USING DELTA;
