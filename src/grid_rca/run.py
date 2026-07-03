"""Entrypoint: on-demand single-grid or daily batch scan.

Examples:
    # single grid
    python -m grid_rca.run --circle Mumbai --tech 4g --date 2026-07-03 --geohash7 te7ug3x
    # daily batch scan of all poor grids in the circle
    python -m grid_rca.run --circle Mumbai --tech 4g --date 2026-07-03
    # skip the LLM summarizer (verdict JSON only)
    python -m grid_rca.run --circle Mumbai --tech 4g --date 2026-07-03 --no-summary
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import List

from . import config
from .agent import analyze_grid, scan_circle
from .schema import GridVerdict
from .tools import GridRcaTools


def _parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Grid RCA Agent runner")
    p.add_argument("--circle", required=True, help="Circle code, e.g. Mumbai")
    p.add_argument("--tech", required=True, choices=["4g", "5g"])
    p.add_argument("--date", required=True, help="Target date YYYY-MM-DD")
    p.add_argument("--geohash7", help="Analyze a single grid instead of a full scan")
    p.add_argument("--no-summary", action="store_true", help="Skip the LLM summarizer")
    p.add_argument("--config", help="Path to config YAML (overrides default)")
    return p.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = config.load_config(args.config)
    tools = GridRcaTools(cfg=cfg)

    if args.geohash7:
        verdicts: List[GridVerdict] = [
            analyze_grid(tools, circle=args.circle, tech=args.tech,
                         geohash7=args.geohash7, date=args.date, cfg=cfg)
        ]
    else:
        verdicts = scan_circle(tools, circle=args.circle, tech=args.tech,
                               date=args.date, cfg=cfg)

    payload = [v.model_dump() for v in verdicts]
    print(json.dumps(payload, indent=2, default=str))

    if not args.no_summary and verdicts:
        from .summarizer import summarize  # lazy: only import LLM stack when needed

        print("\n=== Summary ===", file=sys.stderr)
        print(summarize(verdicts, cfg=cfg), file=sys.stderr)

    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
