"""Interactive entry point — ask the tool-calling agent a question.

This is where the LLM agent decides *which tools to call and in what order*:
given a natural-language question, the LangGraph ReAct loop picks tools, reads
results, and reasons to a verdict. Contrast with run.py / materialize.py, which
call the tools in a fixed, deterministic sequence.

By default the agent reads the materialized tables (Mode B — fast, reflects the
06:00 refresh). Pass --raw to make it decide tools over the live source tables
instead (fresher, heavier).

Examples:
    python -m grid_rca.ask --question "why is grid te7ug3x poor in Mumbai on 4g today?"
    python -m grid_rca.ask --circle Mumbai --tech 4g --date 2026-07-06 --geohash7 te7ug3x
    python -m grid_rca.ask --raw --question "analyze the worst 4g grid in Mumbai for 2026-07-06"

Requires the agent extras (`pip install -e .[agent]`) and a configured LLM
endpoint in config/thresholds.yaml.
"""
from __future__ import annotations

import argparse
from typing import Any, List, Optional

from . import config


def _default_question(circle: str, tech: str, date: str, geohash7: Optional[str]) -> str:
    if geohash7:
        return (
            f"Analyze grid {geohash7} in {circle} on {tech} for {date}. "
            f"Decide whether it is a cell issue, coverage issue, or multi-cell issue, "
            f"and back it with the specific KPIs."
        )
    return (
        f"Summarize {circle} {tech} performance for {date}: how many grids are poor "
        f"and what the main causes are."
    )


def ask(question: str, *, raw: bool = False, cfg: Optional[dict] = None, agent: Any = None) -> str:
    """Run the tool-calling agent on a question and return its final answer text."""
    cfg = cfg or config.load_config()

    if agent is None:
        # Lazy: only import the LLM/LangGraph stack when actually invoking.
        from .agent import build_langgraph_agent, build_materialized_agent

        agent = build_langgraph_agent(cfg=cfg) if raw else build_materialized_agent(cfg=cfg)

    result = agent.invoke({"messages": [("user", question)]})
    messages = result.get("messages", []) if isinstance(result, dict) else []
    if messages:
        last = messages[-1]
        return getattr(last, "content", str(last))
    return str(result)


def _parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Ask the Grid RCA tool-calling agent")
    p.add_argument("--question", help="Free-text question for the agent")
    p.add_argument("--circle", default="Mumbai")
    p.add_argument("--tech", default="4g", choices=["4g", "5g"])
    p.add_argument("--date", help="Target date YYYY-MM-DD (for the default question)")
    p.add_argument("--geohash7", help="Focus the default question on one grid")
    p.add_argument("--raw", action="store_true",
                   help="Decide tools over live source tables instead of materialized")
    p.add_argument("--config", help="Config YAML override")
    return p.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = config.load_config(args.config)
    question = args.question or _default_question(args.circle, args.tech, args.date or "", args.geohash7)
    print(f"> {question}\n")
    print(ask(question, raw=args.raw, cfg=cfg))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
