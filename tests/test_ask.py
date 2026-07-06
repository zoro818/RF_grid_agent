"""Tests for the interactive ask entry point (fake agent — no LLM)."""
from grid_rca.ask import _default_question, ask


class FakeAgent:
    """Stands in for a LangGraph agent: echoes the question it was invoked with."""

    def __init__(self):
        self.seen = None

    def invoke(self, state):
        self.seen = state
        # LangGraph agents return {"messages": [...]} with the answer last.
        class Msg:
            content = "verdict: cell_issue (fake)"
        return {"messages": [("user", "q"), Msg()]}


def test_default_question_single_grid():
    q = _default_question("Mumbai", "4g", "2026-07-06", "te7ug3x")
    assert "te7ug3x" in q and "Mumbai" in q and "4g" in q


def test_default_question_circle_summary():
    q = _default_question("Mumbai", "5g", "2026-07-06", None)
    assert "how many grids are poor" in q and "5g" in q


def test_ask_uses_injected_agent_and_returns_answer():
    agent = FakeAgent()
    out = ask("why is grid X poor?", agent=agent, cfg={})
    assert out == "verdict: cell_issue (fake)"
    # the question was passed through to the agent as a user message
    assert agent.seen["messages"][0] == ("user", "why is grid X poor?")
