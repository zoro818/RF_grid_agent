"""Strict output schema for the tool-calling agent's verdict.

This is the contract between the agent and the summarizer. The agent must emit
exactly this shape; the summarizer only ever reads it.
"""
from __future__ import annotations

from enum import Enum
from typing import Dict, List

from pydantic import BaseModel, ConfigDict, Field


class TrendDirection(str, Enum):
    WORSENING = "worsening"
    IMPROVING = "improving"
    FLAT = "flat"
    UNKNOWN = "unknown"  # e.g. too few points to fit a trend


class Verdict(str, Enum):
    CELL_ISSUE = "cell_issue"
    COVERAGE_ISSUE = "coverage_issue"
    MULTI_CELL_ISSUE = "multi_cell_issue"
    INSUFFICIENT_DATA = "insufficient_data"


class Owner(str, Enum):
    CELL_TEAM = "cell_team"
    PLANNING_TEAM = "planning_team"
    ESCALATION = "escalation"
    NONE = "none"  # insufficient_data → nobody to route to yet


class ServingCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cell_id: str
    session_count: int = Field(0, ge=0)
    kpi_summary: str = ""
    healthy: bool = True


class GridVerdict(BaseModel):
    """The strict, enforced verdict for one grid. Serialize with `.model_dump()`."""

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    circle: str
    tech: str
    geohash7: str
    date: str

    trend_direction: TrendDirection
    verdict: Verdict
    confidence: float = Field(ge=0.0, le=1.0)

    serving_cells: List[ServingCell] = Field(default_factory=list)
    # Specific data points that led to the verdict — never just the label.
    evidence: List[str] = Field(default_factory=list)
    recommended_owner: Owner


class GridHeadline(BaseModel):
    """One line in the circle summary's "worst grids" list."""

    model_config = ConfigDict(extra="forbid")

    geohash7: str
    verdict: str
    trend_direction: str
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = ""  # the leading evidence line for this grid


class CircleSummary(BaseModel):
    """Aggregated daily performance summary for a whole circle/tech/date.

    Produced by aggregating every poor grid's GridVerdict; the summarizer turns
    it into prose. Counts are keyed by the verdict / owner / trend enum values.
    """

    model_config = ConfigDict(extra="forbid")

    circle: str
    tech: str
    date: str
    generated_at: str

    total_poor_grids: int = Field(ge=0)
    by_verdict: Dict[str, int] = Field(default_factory=dict)
    by_owner: Dict[str, int] = Field(default_factory=dict)
    by_trend: Dict[str, int] = Field(default_factory=dict)
    worst_grids: List[GridHeadline] = Field(default_factory=list)
