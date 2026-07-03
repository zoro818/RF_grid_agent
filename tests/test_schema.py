"""Tests for the strict output schema and the deterministic analyze_grid pipeline
(using a fake in-memory SQL executor — no Databricks needed)."""
import pytest
from pydantic import ValidationError

from grid_rca.agent import analyze_grid
from grid_rca.schema import GridVerdict, Owner, TrendDirection, Verdict
from grid_rca.tools import GridRcaTools

CFG = {
    "tables": {
        "4g": {"grid_kpi": "g", "session": "s", "cell_kpi": "c"},
        "5g": {"grid_kpi": "g", "session": "s", "cell_kpi": "c"},
    },
    "functions_schema": "cat.sch",
    "max_serving_cells": 5,
    "trend": {"flat_band_dbm_per_day": 0.3},
    "cell_health": {
        "4g": {"min_throughput_mbps": 3.0, "max_rrc_setup_failure_pct": 5.0, "max_prb_utilization_pct": 90.0},
        "5g": {"min_throughput_mbps": 15.0, "max_rrc_setup_failure_pct": 5.0, "max_prb_utilization_pct": 90.0},
    },
    "thresholds": {"default": {"4g": {"rsrp_dbm": -110.0, "throughput_mbps": 5.0},
                               "5g": {"rsrp_dbm": -105.0, "throughput_mbps": 20.0}}},
}


# --- schema strictness ------------------------------------------------------
def test_schema_rejects_bad_confidence():
    with pytest.raises(ValidationError):
        GridVerdict(circle="M", tech="4g", geohash7="g", date="d",
                    trend_direction=TrendDirection.FLAT, verdict=Verdict.CELL_ISSUE,
                    confidence=1.5, recommended_owner=Owner.CELL_TEAM)


def test_schema_forbids_extra_fields():
    with pytest.raises(ValidationError):
        GridVerdict(circle="M", tech="4g", geohash7="g", date="d",
                    trend_direction=TrendDirection.FLAT, verdict=Verdict.CELL_ISSUE,
                    confidence=0.5, recommended_owner=Owner.CELL_TEAM, oops="x")


# --- analyze_grid with a fake executor -------------------------------------
class FakeExecutor:
    """Routes SQL by the UC function name embedded in the query string."""

    def __init__(self, trend, serving, cell_kpis):
        self.trend, self.serving, self.cell_kpis = trend, serving, cell_kpis

    def query(self, sql):
        if "get_grid_trend" in sql:
            return self.trend
        if "get_serving_cells" in sql:
            return self.serving
        if "get_cell_kpis" in sql:
            # naive: return the kpi list keyed by whichever cell id appears in sql
            for cid, rows in self.cell_kpis.items():
                if f"'{cid}'" in sql:
                    return rows
            return []
        return []


def _tools(trend, serving, cell_kpis):
    return GridRcaTools(executor=FakeExecutor(trend, serving, cell_kpis), cfg=CFG)


def test_analyze_grid_cell_issue():
    trend = [{"avg_rsrp": v} for v in (-95, -100, -105, -111)]
    serving = [{"cell_id": "A", "session_count": 100},
               {"cell_id": "B", "session_count": 40}]
    cell_kpis = {"A": [{"avg_throughput": 0.5}], "B": [{"avg_throughput": 20.0}]}
    v = analyze_grid(_tools(trend, serving, cell_kpis),
                     circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03", cfg=CFG)
    assert v.verdict == Verdict.CELL_ISSUE.value
    assert v.trend_direction == TrendDirection.WORSENING.value
    assert v.recommended_owner == Owner.CELL_TEAM.value


def test_analyze_grid_coverage_issue():
    trend = [{"avg_rsrp": v} for v in (-108, -108, -108, -108)]
    serving = [{"cell_id": "A", "session_count": 100},
               {"cell_id": "B", "session_count": 40}]
    cell_kpis = {"A": [{"avg_throughput": 20.0}], "B": [{"avg_throughput": 25.0}]}
    v = analyze_grid(_tools(trend, serving, cell_kpis),
                     circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03", cfg=CFG)
    assert v.verdict == Verdict.COVERAGE_ISSUE.value
    assert v.recommended_owner == Owner.PLANNING_TEAM.value


def test_analyze_grid_insufficient_when_no_serving_cells():
    v = analyze_grid(_tools([{"avg_rsrp": -108}], [], {}),
                     circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03", cfg=CFG)
    assert v.verdict == Verdict.INSUFFICIENT_DATA.value


def test_verdict_round_trips_json():
    v = analyze_grid(_tools([{"avg_rsrp": -108}], [], {}),
                     circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03", cfg=CFG)
    dumped = v.model_dump()
    assert GridVerdict(**dumped).model_dump() == dumped
