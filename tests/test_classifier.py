"""Unit tests for the deterministic classification logic (no LLM, no Databricks)."""
from grid_rca.classifier import assess_cell_health, classify, compute_trend
from grid_rca.schema import Owner, ServingCell, TrendDirection, Verdict

CFG = {
    "trend": {"flat_band_dbm_per_day": 0.3},
    "cell_health": {
        "4g": {
            "min_throughput_mbps": 3.0,
            "max_rrc_setup_failure_pct": 5.0,
            "max_prb_utilization_pct": 90.0,
        }
    },
}


def _series(values):
    return [{"avg_rsrp": v} for v in values]


# --- trend -----------------------------------------------------------------
def test_trend_worsening():
    assert compute_trend(_series([-95, -98, -102, -108]), CFG) == TrendDirection.WORSENING


def test_trend_improving():
    assert compute_trend(_series([-110, -106, -101, -96]), CFG) == TrendDirection.IMPROVING


def test_trend_flat():
    assert compute_trend(_series([-100, -100.1, -99.9, -100]), CFG) == TrendDirection.FLAT


def test_trend_unknown_too_few_points():
    assert compute_trend(_series([-100]), CFG) == TrendDirection.UNKNOWN


# --- cell health -----------------------------------------------------------
def test_cell_healthy():
    cell, ev = assess_cell_health("C1", 50, [{"avg_throughput": 10.0}], "4g", CFG)
    assert cell.healthy is True and ev == []


def test_cell_degraded_low_throughput():
    cell, ev = assess_cell_health("C1", 50, [{"avg_throughput": 1.0}], "4g", CFG)
    assert cell.healthy is False and "throughput" in cell.kpi_summary and ev


def test_cell_no_kpi_row_is_unknown_not_degraded():
    cell, ev = assess_cell_health("C1", 50, [], "4g", CFG)
    assert cell.healthy is True and cell.kpi_summary == "no KPI row for date"


# --- classify --------------------------------------------------------------
def _cell(cid, healthy, summary="healthy"):
    return ServingCell(cell_id=cid, session_count=10, kpi_summary=summary, healthy=healthy)


def test_classify_cell_issue():
    cells = [_cell("A", False, "throughput low"), _cell("B", True), _cell("C", True)]
    v = classify(circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03",
                 grid_is_poor=True, trend=TrendDirection.WORSENING, serving_cells=cells)
    assert v.verdict == Verdict.CELL_ISSUE.value
    assert v.recommended_owner == Owner.CELL_TEAM.value


def test_classify_coverage_issue():
    cells = [_cell("A", True), _cell("B", True)]
    v = classify(circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03",
                 grid_is_poor=True, trend=TrendDirection.FLAT, serving_cells=cells)
    assert v.verdict == Verdict.COVERAGE_ISSUE.value
    assert v.recommended_owner == Owner.PLANNING_TEAM.value


def test_classify_multi_cell_issue_escalates():
    cells = [_cell("A", False, "x"), _cell("B", False, "y"), _cell("C", True)]
    v = classify(circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03",
                 grid_is_poor=True, trend=TrendDirection.WORSENING, serving_cells=cells)
    assert v.verdict == Verdict.MULTI_CELL_ISSUE.value
    assert v.recommended_owner == Owner.ESCALATION.value


def test_classify_insufficient_when_no_serving_cells():
    v = classify(circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03",
                 grid_is_poor=True, trend=TrendDirection.UNKNOWN, serving_cells=[])
    assert v.verdict == Verdict.INSUFFICIENT_DATA.value
    assert v.recommended_owner == Owner.NONE.value


def test_classify_insufficient_when_all_cells_unknown():
    cells = [_cell("A", True, "no KPI row for date"), _cell("B", True, "no KPI row for date")]
    v = classify(circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03",
                 grid_is_poor=True, trend=TrendDirection.FLAT, serving_cells=cells)
    assert v.verdict == Verdict.INSUFFICIENT_DATA.value


def test_evidence_is_populated_not_just_label():
    cells = [_cell("A", False, "throughput 1.0 < 3.0 Mbps"), _cell("B", True)]
    v = classify(circle="Mumbai", tech="4g", geohash7="g", date="2026-07-03",
                 grid_is_poor=True, trend=TrendDirection.WORSENING, serving_cells=cells)
    assert v.evidence and any("A" in e for e in v.evidence)
