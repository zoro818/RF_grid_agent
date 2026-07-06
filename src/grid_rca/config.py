"""Load and access Grid RCA configuration (table names + thresholds)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# config/thresholds.yaml lives at the repo root; this file is src/grid_rca/config.py.
_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"


@lru_cache(maxsize=None)
def load_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Load the YAML config. Override the path with GRID_RCA_CONFIG or the `path` arg."""
    resolved = Path(path or os.environ.get("GRID_RCA_CONFIG") or _DEFAULT_CONFIG_PATH)
    if not resolved.exists():
        raise FileNotFoundError(f"Grid RCA config not found: {resolved}")
    with resolved.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _validate_tech(tech: str) -> str:
    tech = tech.lower()
    if tech not in ("4g", "5g"):
        raise ValueError(f"tech must be '4g' or '5g', got {tech!r}")
    return tech


def tables_for(tech: str, cfg: dict[str, Any] | None = None) -> dict[str, str]:
    """Return the {grid_kpi, session, cell_kpi} table names for a tech."""
    cfg = cfg or load_config()
    return cfg["tables"][_validate_tech(tech)]


def functions_schema(cfg: dict[str, Any] | None = None) -> str:
    """UC schema where the tool functions are deployed (e.g. jio_mobility_prod.gold)."""
    cfg = cfg or load_config()
    return cfg["functions_schema"]


def grid_thresholds(circle: str, tech: str, cfg: dict[str, Any] | None = None) -> dict[str, float]:
    """Grid-level RSRP/throughput thresholds, with circle override then default."""
    cfg = cfg or load_config()
    tech = _validate_tech(tech)
    thresholds = cfg["thresholds"]
    circle_block = thresholds.get(circle, {})
    if tech in circle_block:
        return circle_block[tech]
    return thresholds["default"][tech]


def cell_health_limits(tech: str, cfg: dict[str, Any] | None = None) -> dict[str, float]:
    """Cell-level 'degraded' limits used by the classifier."""
    cfg = cfg or load_config()
    return cfg["cell_health"][_validate_tech(tech)]


def materialized_tables(cfg: dict[str, Any] | None = None) -> dict[str, str]:
    """Names of the precomputed tables written by the daily batch."""
    cfg = cfg or load_config()
    return cfg["materialized"]["tables"]


def top_cells(cfg: dict[str, Any] | None = None) -> int:
    """How many top serving cells per grid to materialize."""
    cfg = cfg or load_config()
    return int(cfg["materialized"]["top_cells"])


def summary_top_grids(cfg: dict[str, Any] | None = None) -> int:
    """How many worst grids to name in the daily circle summary."""
    cfg = cfg or load_config()
    return int(cfg.get("summary_top_grids", 5))


def llm_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    return cfg["llm"]
