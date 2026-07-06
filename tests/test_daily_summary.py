"""Tests for the circle-level daily summary aggregation (no LLM, no Spark)."""
from grid_rca.daily_summary import build_circle_summary, circle_summary_question, run_daily_summary
from grid_rca.schema import GridVerdict, Owner, TrendDirection, Verdict

CFG = {"summary_top_grids": 3}


def _verdict(geohash7, verdict, owner, trend, confidence, evidence=None):
    return GridVerdict(
        circle="Mumbai", tech="4g", geohash7=geohash7, date="2026-07-06",
        trend_direction=trend, verdict=verdict, confidence=confidence,
        evidence=evidence or [f"{geohash7} reason"], recommended_owner=owner,
    )


def _sample():
    return [
        _verdict("G1", Verdict.CELL_ISSUE, Owner.CELL_TEAM, TrendDirection.WORSENING, 0.8),
        _verdict("G2", Verdict.CELL_ISSUE, Owner.CELL_TEAM, TrendDirection.FLAT, 0.8),
        _verdict("G3", Verdict.COVERAGE_ISSUE, Owner.PLANNING_TEAM, TrendDirection.FLAT, 0.75),
        _verdict("G4", Verdict.MULTI_CELL_ISSUE, Owner.ESCALATION, TrendDirection.WORSENING, 0.6),
        _verdict("G5", Verdict.INSUFFICIENT_DATA, Owner.NONE, TrendDirection.UNKNOWN, 0.0),
    ]


def test_counts():
    s = build_circle_summary(_sample(), circle="Mumbai", tech="4g", date="2026-07-06", cfg=CFG)
    assert s.total_poor_grids == 5
    assert s.by_verdict[Verdict.CELL_ISSUE.value] == 2
    assert s.by_verdict[Verdict.COVERAGE_ISSUE.value] == 1
    assert s.by_verdict[Verdict.MULTI_CELL_ISSUE.value] == 1
    assert s.by_verdict[Verdict.INSUFFICIENT_DATA.value] == 1
    assert s.by_owner[Owner.CELL_TEAM.value] == 2


def test_worst_grids_ranked_and_excludes_insufficient():
    s = build_circle_summary(_sample(), circle="Mumbai", tech="4g", date="2026-07-06", cfg=CFG)
    ids = [g.geohash7 for g in s.worst_grids]
    assert len(ids) == 3                       # summary_top_grids
    assert "G5" not in ids                     # insufficient_data excluded
    assert ids[0] == "G4"                      # multi_cell_issue ranks first (most severe)
    assert s.worst_grids[0].reason             # reason carried from evidence


def test_empty_circle():
    s = build_circle_summary([], circle="Mumbai", tech="4g", date="2026-07-06", cfg=CFG)
    assert s.total_poor_grids == 0
    assert s.by_verdict == {} and s.worst_grids == []


def test_summary_round_trips_json():
    s = build_circle_summary(_sample(), circle="Mumbai", tech="4g", date="2026-07-06", cfg=CFG)
    from grid_rca.schema import CircleSummary
    dumped = s.model_dump()
    assert CircleSummary(**dumped).model_dump() == dumped


def test_circle_summary_question_mentions_circle_tech_date():
    q = circle_summary_question("Mumbai", "4g", "2026-07-06")
    assert "Mumbai" in q and "4g" in q and "2026-07-06" in q and "tools" in q.lower()


class _FakeMTools:
    """No poor grids stored -> deterministic summary is empty, but the agent still runs."""

    def get_poor_grids(self, circle, tech, date):
        return []


class _FakeAgent:
    def __init__(self):
        self.seen = None

    def invoke(self, state):
        self.seen = state
        class Msg:
            content = "Mumbai 4g: 2 grids poor, 1 cell issue, 1 coverage issue. (agent)"
        return {"messages": [("user", "q"), Msg()]}


def test_agent_driven_summary_uses_agent_output(monkeypatch):
    agent = _FakeAgent()
    summary, report = run_daily_summary(
        circle="Mumbai", tech="4g", date="2026-07-06", cfg=CFG,
        mtools=_FakeMTools(), use_agent=True, agent=agent, write=False,
    )
    # The report text came from the agent, and the fixed question reached it.
    assert report == "Mumbai 4g: 2 grids poor, 1 cell issue, 1 coverage issue. (agent)"
    assert "Summarize Mumbai 4g" in agent.seen["messages"][0][1]
