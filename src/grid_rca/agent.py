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
from .schema import GridVerdict, ServingCell, TrendDirection, Verdict, Owner
from .tools import GridRcaTools, MaterializedTools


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
# Mode B connector — build a verdict from the MATERIALIZED tables (no recompute)
# --------------------------------------------------------------------------- #
def _trend_from_str(value: Any) -> TrendDirection:
    try:
        return TrendDirection(str(value))
    except ValueError:
        return TrendDirection.UNKNOWN


def analyze_grid_materialized(
    mtools: MaterializedTools,
    *,
    circle: str,
    tech: str,
    geohash7: str,
    date: str,
) -> GridVerdict:
    """Connect the three precomputed tables (grid -> serving cells -> cell KPIs)
    into a verdict. This is the deterministic core of Mode B: cheap lookups only.
    """
    grid = mtools.get_grid(geohash7, tech, circle, date)
    if grid is None:
        # Not in the poor-grids table for that day => nothing precomputed.
        return _insufficient(circle, tech, geohash7, date, TrendDirection.UNKNOWN,
                             "grid not present in materialized poor_grids_trend for the date")

    trend = _trend_from_str(grid.get("trend_direction"))
    serving_rows = mtools.get_serving_cells(geohash7, tech, circle, date)
    if not serving_rows:
        return _insufficient(circle, tech, geohash7, date, trend,
                             "no serving cells stored for this grid")

    serving_cells: List[ServingCell] = []
    for s in serving_rows:
        cell_id = str(s.get("cell_id"))
        kpi_rows = mtools.get_cell_kpis(cell_id, tech, circle, date)
        if kpi_rows:
            k = kpi_rows[0]
            serving_cells.append(ServingCell(
                cell_id=cell_id,
                session_count=int(s.get("session_count", 0) or 0),
                kpi_summary=str(k.get("kpi_summary", "")),
                healthy=bool(k.get("healthy", True)),
            ))
        else:
            serving_cells.append(ServingCell(
                cell_id=cell_id,
                session_count=int(s.get("session_count", 0) or 0),
                kpi_summary="no KPI row for date", healthy=True,
            ))

    return classify(
        circle=circle, tech=tech, geohash7=geohash7, date=date,
        grid_is_poor=True, trend=trend, serving_cells=serving_cells,
    )


def list_poor_grids_materialized(
    mtools: MaterializedTools, *, circle: str, tech: str, date: str
) -> List[GridVerdict]:
    """Connect a verdict for every poor grid stored for the circle/tech/date."""
    grids = mtools.get_poor_grids(circle, tech, date)
    return [
        analyze_grid_materialized(mtools, circle=circle, tech=tech,
                                  geohash7=str(g.get("geohash7")), date=date)
        for g in grids
    ]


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


# --------------------------------------------------------------------------- #
# Mode B agent — LLM answering questions over the MATERIALIZED tables
# --------------------------------------------------------------------------- #
_MATERIALIZED_SYSTEM_PROMPT = """\
You answer natural-language questions about poor-performing radio grids using ONLY
these lookup tools, which read pre-computed tables (refreshed daily at 06:00):
  1. list_poor_grids      — all poor grids (with trend) for a circle/tech/date.
  2. get_grid             — the trend row for one grid.
  3. get_serving_cells    — the stored top serving cells for a grid.
  4. get_cell_kpis        — stored KPIs + health flag for a serving cell.

You do NOT recompute anything from raw data — only read and connect these rows.
Connect them the same way the RCA rules dictate:
  * exactly ONE serving cell unhealthy, siblings healthy -> cell_issue (cell_team)
  * ALL serving cells healthy but grid still poor         -> coverage_issue (planning_team)
  * MORE THAN ONE serving cell unhealthy                  -> multi_cell_issue (escalation)
  * grid missing from the tables / no KPIs stored         -> insufficient_data (none)

Always cite the specific stored values (trend, cell ids, KPIs) as evidence. If the
data is not in the tables for that date, say so — do not guess. Note that answers
reflect the last 06:00 refresh and may not include intraday changes.
"""


def _make_materialized_tools(mtools: MaterializedTools) -> List[Callable]:
    from langchain_core.tools import tool  # lazy import

    @tool
    def list_poor_grids(circle: str, tech: str, date: str) -> list:
        """All poor grids with trend for a circle/tech/date (from the daily table)."""
        return mtools.get_poor_grids(circle, tech, date)

    @tool
    def get_grid(geohash7_val: str, tech: str, circle: str, date: str) -> dict:
        """Stored poor-grid + trend row for one grid, or empty if absent."""
        return mtools.get_grid(geohash7_val, tech, circle, date) or {}

    @tool
    def get_serving_cells(geohash7_val: str, tech: str, circle: str, date: str) -> list:
        """Stored top serving cells for a grid, by rank."""
        return mtools.get_serving_cells(geohash7_val, tech, circle, date)

    @tool
    def get_cell_kpis(cell_id_val: str, tech: str, circle: str, date: str) -> list:
        """Stored normalized KPIs + health for one serving cell."""
        return mtools.get_cell_kpis(cell_id_val, tech, circle, date)

    return [list_poor_grids, get_grid, get_serving_cells, get_cell_kpis]


def build_materialized_agent(
    mtools: Optional[MaterializedTools] = None, cfg: Optional[Dict[str, Any]] = None
):
    """Mode B: a LangGraph agent that answers questions by reading the materialized
    tables (no recompute). This is the interactive path fronted by the AI Gateway."""
    from databricks_langchain import ChatDatabricks  # lazy import
    from langgraph.prebuilt import create_react_agent  # lazy import

    cfg = cfg or config.load_config()
    mtools = mtools or MaterializedTools(cfg=cfg)
    llm_cfg = config.llm_config(cfg)

    llm = ChatDatabricks(
        endpoint=llm_cfg["agent_endpoint"],
        temperature=llm_cfg.get("temperature", 0.0),
    )
    return create_react_agent(
        llm,
        tools=_make_materialized_tools(mtools),
        prompt=_MATERIALIZED_SYSTEM_PROMPT,
    )
