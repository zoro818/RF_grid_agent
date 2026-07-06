"""Daily circle-level summary — the 08:00 run.

After the 06:00 batch has materialized the intermediate tables, this run asks the
fixed question "how did <circle> perform today?": it reads the precomputed tables,
connects a verdict for every poor grid (no recompute), aggregates them, and the
summarizer turns the aggregate into a plain-language NOC briefing.

    get materialized verdicts  ->  aggregate (counts, worst grids)  ->  LLM briefing
                                                                          -> store / print

`build_circle_summary` is pure (testable); the Spark write is thin and optional.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .agent import list_poor_grids_materialized
from .schema import CircleSummary, GridHeadline, GridVerdict, Verdict
from .tools import MaterializedTools

# Order for ranking the "worst" grids: most actionable / severe first.
_SEVERITY = {
    Verdict.MULTI_CELL_ISSUE.value: 0,
    Verdict.CELL_ISSUE.value: 1,
    Verdict.COVERAGE_ISSUE.value: 2,
    Verdict.INSUFFICIENT_DATA.value: 3,
}


def circle_summary_question(circle: str, tech: str, date: str) -> str:
    """The fixed question sent to the tool-calling agent at 08:00."""
    return (
        f"Summarize {circle} {tech} network performance for {date}. "
        f"How many grids are performing poorly and what are the main root causes "
        f"(cell issues vs coverage issues vs multi-cell)? Name the worst grids and "
        f"who should act. Use the tools to gather the data before answering."
    )


def build_circle_summary(
    verdicts: List[GridVerdict],
    *,
    circle: str,
    tech: str,
    date: str,
    cfg: Optional[Dict[str, Any]] = None,
    now: Optional[_dt.datetime] = None,
) -> CircleSummary:
    """Aggregate per-grid verdicts into a circle-level summary. No LLM, no IO."""
    cfg = cfg or config.load_config()
    now = now or _dt.datetime.utcnow()
    top_n = config.summary_top_grids(cfg)

    by_verdict = Counter(v.verdict for v in verdicts)
    by_owner = Counter(v.recommended_owner for v in verdicts)
    by_trend = Counter(v.trend_direction for v in verdicts)

    # Worst grids: real issues first, worsening ahead of flat, higher confidence first.
    def _key(v: GridVerdict):
        worsening = 0 if v.trend_direction == "worsening" else 1
        return (_SEVERITY.get(v.verdict, 9), worsening, -v.confidence)

    actionable = [v for v in verdicts if v.verdict != Verdict.INSUFFICIENT_DATA.value]
    worst = [
        GridHeadline(
            geohash7=v.geohash7, verdict=v.verdict, trend_direction=v.trend_direction,
            confidence=v.confidence, reason=(v.evidence[-1] if v.evidence else ""),
        )
        for v in sorted(actionable, key=_key)[:top_n]
    ]

    return CircleSummary(
        circle=circle, tech=tech, date=date, generated_at=now.isoformat(),
        total_poor_grids=len(verdicts),
        by_verdict=dict(by_verdict), by_owner=dict(by_owner), by_trend=dict(by_trend),
        worst_grids=worst,
    )


def write_summary(
    spark: Any, summary: CircleSummary, report_text: str, cfg: Optional[Dict[str, Any]] = None
) -> None:
    """Overwrite this circle/tech/date row in the daily_summary Delta table."""
    cfg = cfg or config.load_config()
    table = config.materialized_tables(cfg)["daily_summary"]
    bv = summary.by_verdict
    row = {
        "circle_code": summary.circle, "tech": summary.tech,
        "date": _dt.date.fromisoformat(summary.date),
        "total_poor_grids": summary.total_poor_grids,
        "cell_issue": bv.get(Verdict.CELL_ISSUE.value, 0),
        "coverage_issue": bv.get(Verdict.COVERAGE_ISSUE.value, 0),
        "multi_cell_issue": bv.get(Verdict.MULTI_CELL_ISSUE.value, 0),
        "insufficient_data": bv.get(Verdict.INSUFFICIENT_DATA.value, 0),
        "report_text": report_text,
        "generated_at": _dt.datetime.fromisoformat(summary.generated_at),
    }
    where = (
        f"circle_code = '{summary.circle}' AND tech = '{summary.tech}' "
        f"AND date = DATE'{summary.date}'"
    )
    (
        spark.createDataFrame([row]).write.format("delta")
        .mode("overwrite").option("replaceWhere", where).saveAsTable(table)
    )


def run_daily_summary(
    *, circle: str, tech: str, date: str, cfg: Optional[Dict[str, Any]] = None,
    mtools: Optional[MaterializedTools] = None, spark: Any | None = None,
    with_prose: bool = True, write: bool = True,
    use_agent: bool = False, agent: Any = None,
) -> Tuple[CircleSummary, str]:
    """Read materialized verdicts, aggregate, generate the briefing, optionally store.

    Two ways to produce the briefing text:
      * use_agent=True  — send the fixed circle question to the tool-calling agent;
                          the AGENT decides which tools to call and writes the summary.
                          (This is the 08:00 scheduled behaviour.)
      * use_agent=False — deterministic aggregation + a plain summarize_circle LLM call.

    Either way the numeric columns (counts by cause) are computed deterministically
    from the materialized tables so the summary table stays queryable.
    """
    cfg = cfg or config.load_config()
    mtools = mtools or MaterializedTools(cfg=cfg)

    verdicts = list_poor_grids_materialized(mtools, circle=circle, tech=tech, date=date)
    summary = build_circle_summary(verdicts, circle=circle, tech=tech, date=date, cfg=cfg)

    report_text = ""
    if use_agent:
        from .ask import ask  # lazy: only import LLM/LangGraph stack when needed

        question = circle_summary_question(circle, tech, date)
        report_text = ask(question, cfg=cfg, agent=agent)
    elif with_prose:
        from .summarizer import summarize_circle  # lazy: only import LLM stack when needed

        report_text = summarize_circle(summary, cfg=cfg)

    if write:
        if spark is None:
            from pyspark.sql import SparkSession  # lazy

            spark = SparkSession.getActiveSession()
        if spark is not None:
            write_summary(spark, summary, report_text, cfg=cfg)

    return summary, report_text


def _parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Grid RCA daily circle summary (08:00 run)")
    p.add_argument("--circle", required=True)
    p.add_argument("--tech", required=True, choices=["4g", "5g"])
    p.add_argument("--date", required=True, help="Target date YYYY-MM-DD")
    p.add_argument("--agent", action="store_true",
                   help="Let the tool-calling agent decide tools and write the summary (08:00 default)")
    p.add_argument("--no-prose", action="store_true", help="Skip the LLM briefing")
    p.add_argument("--no-write", action="store_true", help="Do not write the summary table")
    p.add_argument("--config", help="Config YAML override")
    return p.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = config.load_config(args.config)
    summary, report = run_daily_summary(
        circle=args.circle, tech=args.tech, date=args.date, cfg=cfg,
        with_prose=not args.no_prose, write=not args.no_write, use_agent=args.agent,
    )
    print(json.dumps(summary.model_dump(), indent=2, default=str))
    if report:
        print("\n=== Briefing ===\n" + report)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
