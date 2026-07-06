"""Summarizer — a plain LLM call (NOT an agent).

Takes one or many strict `GridVerdict` objects and renders human-readable report
text for the dashboard / alert. No tools, no decisions, no data fetching.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Union

from . import config
from .schema import CircleSummary, GridVerdict

_SUMMARY_SYSTEM = """\
You write short, factual root-cause summaries for a telecom NOC dashboard.
You receive a final RCA verdict as JSON (already decided — do not second-guess it).
Write 2-4 sentences per grid in plain language:
  * state the grid, circle, tech, and how it has been trending,
  * name the root cause using the specific evidence provided,
  * end with the recommended owner/action.
Do not invent numbers or causes beyond the evidence given. No preamble, no bullet lists.
"""


def _verdict_to_json(v: Union[GridVerdict, Dict[str, Any]]) -> Dict[str, Any]:
    return v.model_dump() if isinstance(v, GridVerdict) else v


def build_prompt(verdicts: List[Union[GridVerdict, Dict[str, Any]]]) -> str:
    payload = [_verdict_to_json(v) for v in verdicts]
    return (
        "Here are the final verdicts. Write one short paragraph per grid.\n\n"
        + json.dumps(payload, indent=2, default=str)
    )


def summarize(
    verdicts: Union[GridVerdict, Dict[str, Any], List[Union[GridVerdict, Dict[str, Any]]]],
    cfg: Optional[Dict[str, Any]] = None,
    llm: Any | None = None,
) -> str:
    """Generate the report text. Pass `llm` to inject a client (tests); else Databricks."""
    if isinstance(verdicts, (GridVerdict, dict)):
        verdicts = [verdicts]
    cfg = cfg or config.load_config()

    if llm is None:
        from databricks_langchain import ChatDatabricks  # lazy import

        llm_cfg = config.llm_config(cfg)
        llm = ChatDatabricks(
            endpoint=llm_cfg["summarizer_endpoint"],
            temperature=llm_cfg.get("temperature", 0.0),
        )

    from langchain_core.messages import HumanMessage, SystemMessage  # lazy import

    resp = llm.invoke(
        [SystemMessage(content=_SUMMARY_SYSTEM), HumanMessage(content=build_prompt(verdicts))]
    )
    return getattr(resp, "content", str(resp))


_CIRCLE_SUMMARY_SYSTEM = """\
You write a short daily network-health briefing for a telecom circle, for the NOC.
You receive an aggregated summary (already computed — do not recount) with the total
number of poor-performing grids and breakdowns by root cause, owner, and trend, plus
a list of the worst grids.

Write 3-6 sentences of plain prose:
  * lead with the headline — how many grids are poor today and the overall picture,
  * break down the causes (how many are cell issues vs coverage issues vs multi-cell),
  * call out who should act (cell ops vs planning vs escalation) and the worst grids by name.
Use only the numbers provided. No bullet lists, no preamble, no invented figures.
"""


def summarize_circle(
    summary: Union[CircleSummary, Dict[str, Any]],
    cfg: Optional[Dict[str, Any]] = None,
    llm: Any | None = None,
) -> str:
    """Generate the circle-level daily briefing from an aggregated CircleSummary."""
    payload = summary.model_dump() if isinstance(summary, CircleSummary) else summary
    cfg = cfg or config.load_config()

    if llm is None:
        from databricks_langchain import ChatDatabricks  # lazy import

        llm_cfg = config.llm_config(cfg)
        llm = ChatDatabricks(
            endpoint=llm_cfg["summarizer_endpoint"],
            temperature=llm_cfg.get("temperature", 0.0),
        )

    from langchain_core.messages import HumanMessage, SystemMessage  # lazy import

    prompt = "Daily circle summary to brief:\n\n" + json.dumps(payload, indent=2, default=str)
    resp = llm.invoke(
        [SystemMessage(content=_CIRCLE_SUMMARY_SYSTEM), HumanMessage(content=prompt)]
    )
    return getattr(resp, "content", str(resp))
