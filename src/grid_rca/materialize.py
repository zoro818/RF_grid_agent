"""Daily batch: compute the RCA evidence for a whole circle and store it in the
three materialized tables that Mode B reads.

Runs at 06:00 (see jobs/daily_scan_job.yml):
    get_poor_grids  -> for each grid: get_grid_trend, get_serving_cells (top-N),
                       get_cell_kpis  ->  write poor_grids_trend / grid_serving_cells /
                       cell_kpis.

`build_materialized_rows` is a pure function (testable with a fake executor);
`write_materialized` is the thin Spark/Delta write.
"""
from __future__ import annotations

import argparse
import datetime as _dt
from typing import Any, Dict, List, Optional

from . import config
from .classifier import compute_trend, extract_cell_metrics, is_degraded
from .tools import GridRcaTools

Rows = Dict[str, List[Dict[str, Any]]]


def build_materialized_rows(
    tools: GridRcaTools,
    *,
    circle: str,
    tech: str,
    date: str,
    cfg: Optional[Dict[str, Any]] = None,
    now: Optional[_dt.datetime] = None,
) -> Rows:
    """Compute rows for the three output tables. No writes, no Spark."""
    cfg = cfg or config.load_config()
    now = now or _dt.datetime.utcnow()
    d = _dt.date.fromisoformat(date)
    n_cells = config.top_cells(cfg)
    thresholds = config.grid_thresholds(circle, tech, cfg)

    poor = tools.get_poor_grids(tech, circle, thresholds["rsrp_dbm"], date)

    grids_out: List[Dict[str, Any]] = []
    cells_out: List[Dict[str, Any]] = []
    kpis_by_cell: Dict[str, Dict[str, Any]] = {}  # dedupe: a cell can serve many grids

    for g in poor:
        geohash7 = str(g.get("geohash7"))
        trend = compute_trend(tools.get_grid_trend(geohash7, tech, circle), cfg)
        grids_out.append({
            "circle_code": circle, "tech": tech, "geohash7": geohash7, "date": d,
            "avg_rsrp": _as_float(g.get("avg_rsrp")),
            "avg_throughput": _as_float(g.get("avg_throughput")),
            "trend_direction": trend.value, "computed_at": now,
        })

        serving = tools.get_serving_cells(geohash7, tech, circle)[:n_cells]
        for rank, s in enumerate(serving, start=1):
            cell_id = str(s.get("cell_id"))
            session_count = int(s.get("session_count", 0) or 0)
            cells_out.append({
                "circle_code": circle, "tech": tech, "geohash7": geohash7, "date": d,
                "cell_id": cell_id, "session_count": session_count,
                "rank": rank, "computed_at": now,
            })

            if cell_id in kpis_by_cell:
                continue  # already assessed for this run
            kpi_rows = tools.get_cell_kpis(cell_id, tech, circle, date)
            if kpi_rows:
                metrics = extract_cell_metrics(kpi_rows[0])
                healthy, summary = is_degraded(metrics, tech, cfg)
            else:
                metrics = {k: None for k in ("throughput_mbps", "rrc_setup_failure_pct", "prb_utilization_pct")}
                healthy, summary = True, "no KPI row for date"
            kpis_by_cell[cell_id] = {
                "circle_code": circle, "tech": tech, "date": d, "cell_id": cell_id,
                "session_count": session_count,
                "throughput_mbps": metrics["throughput_mbps"],
                "rrc_setup_failure_pct": metrics["rrc_setup_failure_pct"],
                "prb_utilization_pct": metrics["prb_utilization_pct"],
                "healthy": healthy, "kpi_summary": summary, "computed_at": now,
            }

    return {
        "poor_grids_trend": grids_out,
        "grid_serving_cells": cells_out,
        "cell_kpis": list(kpis_by_cell.values()),
    }


def _as_float(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def write_materialized(
    spark: Any, rows: Rows, *, circle: str, tech: str, date: str, cfg: Optional[Dict[str, Any]] = None
) -> None:
    """Overwrite this run's (circle, tech, date) slice in each Delta table."""
    cfg = cfg or config.load_config()
    tables = config.materialized_tables(cfg)
    # Idempotent per-day overwrite. TODO: when a slice has zero rows, this leaves any
    # prior data in place — add an explicit DELETE if empty runs must clear the slice.
    where = f"circle_code = '{circle}' AND tech = '{tech}' AND date = DATE'{date}'"
    for key, table in tables.items():
        table_rows = rows.get(key, [])
        if not table_rows:
            continue
        df = spark.createDataFrame(table_rows)
        (
            df.write.format("delta")
            .mode("overwrite")
            .option("replaceWhere", where)
            .saveAsTable(table)
        )


def run_materialize(
    *, circle: str, tech: str, date: str, cfg: Optional[Dict[str, Any]] = None,
    spark: Any | None = None, tools: Optional[GridRcaTools] = None,
) -> Rows:
    """Compute + write. Returns the rows written (for logging / tests)."""
    cfg = cfg or config.load_config()
    tools = tools or GridRcaTools(cfg=cfg)
    rows = build_materialized_rows(tools, circle=circle, tech=tech, date=date, cfg=cfg)

    if spark is None:
        from pyspark.sql import SparkSession  # lazy: only needed to write

        spark = SparkSession.getActiveSession()
    if spark is None:
        raise RuntimeError("No active Spark session available to write materialized tables.")

    write_materialized(spark, rows, circle=circle, tech=tech, date=date, cfg=cfg)
    return rows


def _parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Grid RCA daily materialization batch")
    p.add_argument("--circle", required=True)
    p.add_argument("--tech", required=True, choices=["4g", "5g"])
    p.add_argument("--date", required=True, help="Target date YYYY-MM-DD")
    p.add_argument("--config", help="Config YAML override")
    return p.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = config.load_config(args.config)
    rows = run_materialize(circle=args.circle, tech=args.tech, date=args.date, cfg=cfg)
    counts = {k: len(v) for k, v in rows.items()}
    print(f"Materialized {args.circle}/{args.tech}/{args.date}: {counts}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
