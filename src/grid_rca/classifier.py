"""Deterministic classification logic for the Grid RCA Agent.

Kept as plain, testable functions so the verdict does not depend on LLM whims.
The agent gathers data via tools, then applies these rules to produce the
strict `GridVerdict`.

Rules (from the spec):
  * exactly one serving cell degraded, siblings healthy  -> cell_issue      / cell_team
  * all serving cells healthy but grid signal still weak -> coverage_issue  / planning_team
  * more than one serving cell degraded                  -> multi_cell_issue / escalation
  * no serving cells / missing KPI data                  -> insufficient_data / none
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from . import config
from .schema import GridVerdict, Owner, ServingCell, TrendDirection, Verdict

Row = Dict[str, Any]

# TODO(schema): candidate KPI column names per metric. The classifier picks the
# first key present in a cell KPI row. Correct these against DESCRIBE TABLE.
_METRIC_KEYS = {
    "throughput_mbps": ["avg_throughput", "throughput_mbps", "dl_throughput_mbps", "cell_throughput"],
    "rrc_setup_failure_pct": ["rrc_setup_failure_pct", "rrc_conn_setup_fail_pct", "rrc_failure_rate"],
    "prb_utilization_pct": ["prb_utilization_pct", "prb_util_pct", "avg_prb_utilization"],
}


def _first_present(row: Row, keys: List[str]) -> Optional[float]:
    for k in keys:
        if k in row and row[k] is not None:
            try:
                return float(row[k])
            except (TypeError, ValueError):
                return None
    return None


def extract_cell_metrics(row: Row) -> Dict[str, Optional[float]]:
    """Pull the classifier-relevant metrics out of a raw cell KPI row.

    Shared by the classifier and the materialization batch so the stored
    `cell_kpis` table and the health logic agree on which columns matter.
    """
    return {metric: _first_present(row, keys) for metric, keys in _METRIC_KEYS.items()}


def is_degraded(metrics: Dict[str, Optional[float]], tech: str, cfg: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    """Given already-extracted metrics, return (healthy, summary)."""
    cfg = cfg or config.load_config()
    limits = config.cell_health_limits(tech, cfg)
    breaches: List[str] = []
    tput = metrics.get("throughput_mbps")
    rrc = metrics.get("rrc_setup_failure_pct")
    prb = metrics.get("prb_utilization_pct")
    if tput is not None and tput < limits["min_throughput_mbps"]:
        breaches.append(f"throughput {tput:.1f} < {limits['min_throughput_mbps']} Mbps")
    if rrc is not None and rrc > limits["max_rrc_setup_failure_pct"]:
        breaches.append(f"RRC setup failure {rrc:.1f}% > {limits['max_rrc_setup_failure_pct']}%")
    if prb is not None and prb > limits["max_prb_utilization_pct"]:
        breaches.append(f"PRB utilization {prb:.1f}% > {limits['max_prb_utilization_pct']}%")
    return (not breaches, "healthy" if not breaches else "; ".join(breaches))


# --------------------------------------------------------------------------- #
# Trend
# --------------------------------------------------------------------------- #
def compute_trend(series: List[Row], cfg: Optional[Dict[str, Any]] = None) -> TrendDirection:
    """Trend direction of avg_rsrp over the 7-day series via least-squares slope."""
    cfg = cfg or config.load_config()
    band = float(cfg["trend"]["flat_band_dbm_per_day"])

    points = [
        float(r["avg_rsrp"])
        for r in series
        if r.get("avg_rsrp") is not None  # TODO(schema): avg_rsrp column name
    ]
    n = len(points)
    if n < 2:
        return TrendDirection.UNKNOWN

    xs = list(range(n))
    mean_x = sum(xs) / n
    mean_y = sum(points) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return TrendDirection.FLAT
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, points)) / denom

    if slope > band:
        return TrendDirection.IMPROVING  # RSRP rising (less negative) = improving
    if slope < -band:
        return TrendDirection.WORSENING
    return TrendDirection.FLAT


# --------------------------------------------------------------------------- #
# Cell health
# --------------------------------------------------------------------------- #
def assess_cell_health(
    cell_id: str,
    session_count: int,
    kpi_rows: List[Row],
    tech: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[ServingCell, List[str]]:
    """Return (ServingCell, evidence_lines). `healthy=False` on any breached limit.

    If no KPI row is returned for the cell, health is UNKNOWN -> treated as
    unhealthy=False AND flagged so the caller can fall to insufficient_data.
    """
    cfg = cfg or config.load_config()
    evidence: List[str] = []

    if not kpi_rows:
        return (
            ServingCell(
                cell_id=cell_id,
                session_count=session_count,
                kpi_summary="no KPI row for date",
                healthy=True,  # unknown; not counted as degraded (see classify())
            ),
            [f"cell {cell_id}: no KPI data for the target date"],
        )

    metrics = extract_cell_metrics(kpi_rows[0])
    healthy, summary = is_degraded(metrics, tech, cfg)
    if not healthy:
        evidence.append(f"cell {cell_id} degraded: {summary}")

    return (
        ServingCell(
            cell_id=cell_id,
            session_count=session_count,
            kpi_summary=summary,
            healthy=healthy,
        ),
        evidence,
    )


# --------------------------------------------------------------------------- #
# Final classification
# --------------------------------------------------------------------------- #
def classify(
    *,
    circle: str,
    tech: str,
    geohash7: str,
    date: str,
    grid_is_poor: bool,
    trend: TrendDirection,
    serving_cells: List[ServingCell],
    extra_evidence: Optional[List[str]] = None,
) -> GridVerdict:
    """Apply the routing rules to gathered, already-assessed data."""
    evidence: List[str] = list(extra_evidence or [])
    evidence.append(f"trend over last 7 days: {trend.value}")

    # No serving cells derived -> can't attribute cause.
    if not serving_cells:
        return GridVerdict(
            circle=circle, tech=tech, geohash7=geohash7, date=date,
            trend_direction=trend, verdict=Verdict.INSUFFICIENT_DATA,
            confidence=0.0, serving_cells=[],
            evidence=evidence + ["no serving cells derived from session data"],
            recommended_owner=Owner.NONE,
        )

    # Cells with no KPI row for the date are "unknown", not degraded.
    known = [c for c in serving_cells if c.kpi_summary != "no KPI row for date"]
    if not known:
        return GridVerdict(
            circle=circle, tech=tech, geohash7=geohash7, date=date,
            trend_direction=trend, verdict=Verdict.INSUFFICIENT_DATA,
            confidence=0.0, serving_cells=serving_cells,
            evidence=evidence + ["no cell KPI data available for the date"],
            recommended_owner=Owner.NONE,
        )

    degraded = [c for c in known if not c.healthy]
    n_degraded = len(degraded)

    if n_degraded == 1:
        bad = degraded[0]
        evidence.append(
            f"single degraded serving cell {bad.cell_id} ({bad.kpi_summary}); "
            f"{len(known) - 1} sibling cell(s) healthy"
        )
        return GridVerdict(
            circle=circle, tech=tech, geohash7=geohash7, date=date,
            trend_direction=trend, verdict=Verdict.CELL_ISSUE,
            confidence=0.8, serving_cells=serving_cells,
            evidence=evidence, recommended_owner=Owner.CELL_TEAM,
        )

    if n_degraded == 0:
        if grid_is_poor:
            evidence.append("all serving cells healthy but grid signal still weak")
            return GridVerdict(
                circle=circle, tech=tech, geohash7=geohash7, date=date,
                trend_direction=trend, verdict=Verdict.COVERAGE_ISSUE,
                confidence=0.75, serving_cells=serving_cells,
                evidence=evidence, recommended_owner=Owner.PLANNING_TEAM,
            )
        # Grid not actually poor and no degraded cells — nothing to route.
        evidence.append("grid not flagged as poor and all serving cells healthy")
        return GridVerdict(
            circle=circle, tech=tech, geohash7=geohash7, date=date,
            trend_direction=trend, verdict=Verdict.INSUFFICIENT_DATA,
            confidence=0.3, serving_cells=serving_cells,
            evidence=evidence, recommended_owner=Owner.NONE,
        )

    # n_degraded > 1
    # TODO(logic): multi_cell_issue handling is unresolved in the spec. Defaulting to
    #              escalation. Change here if a dedicated third routing path is chosen.
    evidence.append(
        f"{n_degraded} serving cells degraded: "
        + ", ".join(f"{c.cell_id} ({c.kpi_summary})" for c in degraded)
    )
    return GridVerdict(
        circle=circle, tech=tech, geohash7=geohash7, date=date,
        trend_direction=trend, verdict=Verdict.MULTI_CELL_ISSUE,
        confidence=0.6, serving_cells=serving_cells,
        evidence=evidence, recommended_owner=Owner.ESCALATION,
    )
