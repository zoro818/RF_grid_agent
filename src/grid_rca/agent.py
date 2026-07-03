"""The tool-calling agent.

Two entry points:

  * `analyze_grid(...)`   — deterministic orchestration for ONE grid. Calls the tools
    in the spec's sequence and applies `classifier` rules. This is the production
    path: reproducible, testable, and cheap (no LLM in the loop).

  * `build_langgraph_agent(...)` — a LangGraph ReAct agent that exposes the same UC
    tools to an LLM so it can decide the call sequence itself. Intended for the
    Databricks Playground / experimentation. Lazy-imports langgraph so the
    deterministic path and unit tests don't require it.

Both return / target the strict `GridVerdict` schema.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from . import config
from .classifier import assess_cell_health, classify, compute_trend
from .schema import GridVerdict, TrendDirection, Verdict, Owner
from .tools import GridRcaTools


# --------------------------------------------------------------------------- #
# Deterministic single-grid analysis (production path)
# --------------------------------------------------------------------------- #
def analyze_grid(
    tools: GridRcaTools,
    *,
    circle: str,
    tech: str,
    geohash7: str,
    date: str,
    grid_is_poor: bool = True,
    cfg: Optional[Dict[str, Any]] = None,
) -> GridVerdict:
    """Run the full RCA sequence for one flagged grid and return a strict verdict."""
    cfg = cfg or config.load_config()

    # 2. Trend over the last 7 days.
    try:
        trend_rows = tools.get_grid_trend(geohash7, tech, circle)
    except Exception as exc:  # tool failure -> insufficient data, not a guess
        return _insufficient(circle, tech, geohash7, date, TrendDirection.UNKNOWN,
                             f"get_grid_trend failed: {exc}")
    trend = compute_trend(trend_rows, cfg)

    # 3. Serving cells derived from real session data.
    serving_rows = tools.get_serving_cells(geohash7, tech, circle)
    if not serving_rows:
        return _insufficient(circle, tech, geohash7, date, trend,
                             "no serving cells derived from session data")

    # 4 + 5. Per-cell KPIs -> health assessment.
    serving_cells = []
    evidence: List[str] = []
    for r in serving_rows:
        cell_id = str(r.get("cell_id"))
        session_count = int(r.get("session_count", 0) or 0)
        kpi_rows = tools.get_cell_kpis(cell_id, tech, circle, date)
        cell, ev = assess_cell_health(cell_id, session_count, kpi_rows, tech, cfg)
        serving_cells.append(cell)
        evidence.extend(ev)

    # 6. Classify.
    return classify(
        circle=circle, tech=tech, geohash7=geohash7, date=date,
        grid_is_poor=grid_is_poor, trend=trend,
        serving_cells=serving_cells, extra_evidence=evidence,
    )


def _insufficient(circle, tech, geohash7, date, trend, reason) -> GridVerdict:
    return GridVerdict(
        circle=circle, tech=tech, geohash7=geohash7, date=date,
        trend_direction=trend, verdict=Verdict.INSUFFICIENT_DATA,
        confidence=0.0, serving_cells=[], evidence=[reason],
        recommended_owner=Owner.NONE,
    )


def scan_circle(
    tools: GridRcaTools,
    *,
    circle: str,
    tech: str,
    date: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> List[GridVerdict]:
    """Batch entry: flag poor grids for the circle, then analyze each one."""
    cfg = cfg or config.load_config()
    thresholds = config.grid_thresholds(circle, tech, cfg)
    poor = tools.get_poor_grids(tech, circle, thresholds["rsrp_dbm"], date)
    verdicts = []
    for row in poor:
        geohash7 = str(row.get("geohash7"))
        verdicts.append(
            analyze_grid(tools, circle=circle, tech=tech, geohash7=geohash7,
                         date=date, grid_is_poor=True, cfg=cfg)
        )
    return verdicts


# --------------------------------------------------------------------------- #
# LangGraph ReAct agent (playground / experimentation)
# --------------------------------------------------------------------------- #
_SYSTEM_PROMPT = """\
You are a radio-network root-cause analysis agent for a telecom circle.

Given a poor-performing geohash7 grid, decide the cause using ONLY the tools:
  1. get_grid_trend       — 7-day RSRP/throughput series for the grid.
  2. get_serving_cells    — the cells actually serving the grid, ranked by sessions.
  3. get_cell_kpis        — per-cell KPIs for a serving cell on the date.

Reasoning rules:
  * exactly ONE serving cell degraded while siblings are healthy -> cell_issue (cell_team)
  * ALL serving cells healthy but grid signal still weak         -> coverage_issue (planning_team)
  * MORE THAN ONE serving cell degraded                          -> multi_cell_issue (escalation)
  * no serving cells, or KPI data missing for the date           -> insufficient_data (none)

Always ground the verdict in specific data points in the `evidence` list — never just
the label. Never write to any table. Emit the final answer as JSON matching the
GridVerdict schema. If data is incomplete, say insufficient_data rather than guessing.
"""


def _make_langchain_tools(tools: GridRcaTools) -> List[Callable]:
    """Wrap GridRcaTools methods as LangChain @tool callables."""
    from langchain_core.tools import tool  # lazy import

    @tool
    def get_grid_trend(geohash7_val: str, tech: str, circle: str) -> list:
        """7-day RSRP/throughput series for a grid. Use to judge trend direction."""
        return tools.get_grid_trend(geohash7_val, tech, circle)

    @tool
    def get_serving_cells(geohash7_val: str, tech: str, circle: str) -> list:
        """Cells serving a grid, ranked by session count, from real session data."""
        return tools.get_serving_cells(geohash7_val, tech, circle)

    @tool
    def get_cell_kpis(cell_id_val: str, tech: str, circle: str, target_date: str) -> list:
        """Per-cell daily KPIs for one serving cell on a date (4g or 5g)."""
        return tools.get_cell_kpis(cell_id_val, tech, circle, target_date)

    return [get_grid_trend, get_serving_cells, get_cell_kpis]


def build_langgraph_agent(tools: Optional[GridRcaTools] = None, cfg: Optional[Dict[str, Any]] = None):
    """Build a LangGraph ReAct agent wired to the UC tools and a Databricks-served LLM."""
    from databricks_langchain import ChatDatabricks  # lazy import
    from langgraph.prebuilt import create_react_agent  # lazy import

    cfg = cfg or config.load_config()
    tools = tools or GridRcaTools(cfg=cfg)
    llm_cfg = config.llm_config(cfg)

    llm = ChatDatabricks(
        endpoint=llm_cfg["agent_endpoint"],
        temperature=llm_cfg.get("temperature", 0.0),
    )
    return create_react_agent(
        llm,
        tools=_make_langchain_tools(tools),
        prompt=_SYSTEM_PROMPT,
    )
