"""Tests for the daily materialization batch and the Mode B connector that reads
the precomputed tables. No Spark / Databricks — fake in-memory executors."""
from grid_rca.agent import analyze_grid_materialized, list_poor_grids_materialized
from grid_rca.materialize import build_materialized_rows
from grid_rca.schema import Owner, TrendDirection, Verdict
from grid_rca.tools import GridRcaTools, MaterializedTools

CFG = {
    "tables": {
        "4g": {"grid_kpi": "g", "session": "s", "cell_kpi": "c"},
        "5g": {"grid_kpi": "g", "session": "s", "cell_kpi": "c"},
    },
    "functions_schema": "cat.sch",
    "materialized": {
        "top_cells": 3,
        "tables": {
            "poor_grids_trend": "cat.sch.grid_rca_poor_grids_trend",
            "grid_serving_cells": "cat.sch.grid_rca_grid_serving_cells",
            "cell_kpis": "cat.sch.grid_rca_cell_kpis",
        },
    },
    "max_serving_cells": 5,
    "trend": {"flat_band_dbm_per_day": 0.3},
    "cell_health": {
        "4g": {"min_throughput_mbps": 3.0, "max_rrc_setup_failure_pct": 5.0, "max_prb_utilization_pct": 90.0},
        "5g": {"min_throughput_mbps": 15.0, "max_rrc_setup_failure_pct": 5.0, "max_prb_utilization_pct": 90.0},
    },
    "thresholds": {"default": {"4g": {"rsrp_dbm": -110.0, "throughput_mbps": 5.0},
                               "5g": {"rsrp_dbm": -105.0, "throughput_mbps": 20.0}}},
}


# --- fake raw-source executor for the batch --------------------------------
class RawExecutor:
    def query(self, sql):
        if "get_poor_grids" in sql:
            return [{"geohash7": "G1", "avg_rsrp": -112.0, "avg_throughput": 2.0}]
        if "get_grid_trend" in sql:
            return [{"avg_rsrp": v} for v in (-100, -104, -108, -113)]  # worsening
        if "get_serving_cells" in sql:
            return [{"cell_id": "A", "session_count": 100},
                    {"cell_id": "B", "session_count": 60},
                    {"cell_id": "C", "session_count": 30}]
        if "get_cell_kpis" in sql:
            if "'A'" in sql:
                return [{"avg_throughput": 0.5}]   # degraded
            return [{"avg_throughput": 20.0}]       # healthy
        return []


def test_build_materialized_rows_shapes():
    tools = GridRcaTools(executor=RawExecutor(), cfg=CFG)
    rows = build_materialized_rows(tools, circle="Mumbai", tech="4g", date="2026-07-03", cfg=CFG)

    assert len(rows["poor_grids_trend"]) == 1
    assert rows["poor_grids_trend"][0]["trend_direction"] == TrendDirection.WORSENING.value
    assert len(rows["grid_serving_cells"]) == 3           # top-3
    assert [c["rank"] for c in rows["grid_serving_cells"]] == [1, 2, 3]

    kpis = {r["cell_id"]: r for r in rows["cell_kpis"]}
    assert kpis["A"]["healthy"] is False
    assert kpis["B"]["healthy"] is True and kpis["C"]["healthy"] is True


def test_top_cells_limit_is_respected():
    class ManyCells(RawExecutor):
        def query(self, sql):
            if "get_serving_cells" in sql:
                return [{"cell_id": f"C{i}", "session_count": 100 - i} for i in range(10)]
            return super().query(sql)

    tools = GridRcaTools(executor=ManyCells(), cfg=CFG)
    rows = build_materialized_rows(tools, circle="Mumbai", tech="4g", date="2026-07-03", cfg=CFG)
    assert len(rows["grid_serving_cells"]) == 3  # top_cells == 3


# --- fake materialized-table executor for Mode B ---------------------------
class MatExecutor:
    """Serves the rows produced by the batch above from the 'saved' tables."""

    def __init__(self, rows):
        self.rows = rows

    def query(self, sql):
        if "poor_grids_trend" in sql:
            import re
            grids = self.rows["poor_grids_trend"]
            m = re.search(r"geohash7 = '([^']+)'", sql)  # get_grid filters by geohash
            if m:
                return [g for g in grids if g["geohash7"] == m.group(1)]
            return grids  # get_poor_grids: whole circle/tech/date
        if "grid_serving_cells" in sql:
            return sorted(self.rows["grid_serving_cells"], key=lambda r: r["rank"])
        if "grid_rca_cell_kpis" in sql:
            for r in self.rows["cell_kpis"]:
                if f"'{r['cell_id']}'" in sql:
                    return [r]
            return []
        return []


def _materialized_from_batch():
    tools = GridRcaTools(executor=RawExecutor(), cfg=CFG)
    rows = build_materialized_rows(tools, circle="Mumbai", tech="4g", date="2026-07-03", cfg=CFG)
    return MaterializedTools(executor=MatExecutor(rows), cfg=CFG)


def test_mode_b_connects_to_cell_issue():
    mtools = _materialized_from_batch()
    v = analyze_grid_materialized(mtools, circle="Mumbai", tech="4g",
                                  geohash7="G1", date="2026-07-03")
    assert v.verdict == Verdict.CELL_ISSUE.value
    assert v.recommended_owner == Owner.CELL_TEAM.value
    assert v.trend_direction == TrendDirection.WORSENING.value
    # evidence must cite the actual degraded cell, not just the label
    assert any("A" in e for e in v.evidence)


def test_mode_b_insufficient_when_grid_absent():
    mtools = _materialized_from_batch()
    v = analyze_grid_materialized(mtools, circle="Mumbai", tech="4g",
                                  geohash7="NOPE", date="2026-07-03")
    assert v.verdict == Verdict.INSUFFICIENT_DATA.value


def test_list_poor_grids_materialized():
    mtools = _materialized_from_batch()
    verdicts = list_poor_grids_materialized(mtools, circle="Mumbai", tech="4g", date="2026-07-03")
    assert len(verdicts) == 1 and verdicts[0].geohash7 == "G1"
