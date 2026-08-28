"""
Tests for deterministic routing (core + sql_agent decision engines).
"""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from core.decision_engine import decide_next_step, normalize_agent
from core.fallback_policy import ASK_FOR_CLARIFICATION, apply_fallback
from core.confidence_gates import should_trust_output
from core.state import create_initial_state
from core.state_signals import refresh_control_signals

import importlib.util
import sys
from pathlib import Path


def _load_supervisor_class():
    spec = importlib.util.spec_from_file_location(
        "supervisor_mod",
        Path(__file__).resolve().parents[1] / "agents" / "supervisor.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["supervisor_mod"] = mod
    spec.loader.exec_module(mod)
    return mod.SupervisorAgent
from sql_agent.decision_engine import (
    route_after_cache,
    route_after_validate,
    route_after_execute,
    should_fail_safe,
)


class TestConfidenceGates:
    def test_should_trust_output(self):
        assert should_trust_output(0.85)
        assert not should_trust_output(0.4)


class TestDecisionEngine:
    def test_routes_to_analyst_when_no_analysis(self):
        state = create_initial_state("Analyze revenue")
        signals = refresh_control_signals(state)
        decision = decide_next_step({**state, **signals})
        assert decision.next_agent == "Data_Analyst"

    def test_routes_to_strategist_after_analysis(self):
        state = create_initial_state("Q")
        state["messages"] = list(state["messages"]) + [
            AIMessage(content="ANALYSIS: Revenue up 10%"),
        ]
        signals = refresh_control_signals(state)
        decision = decide_next_step({**state, **signals})
        assert decision.next_agent == "Business_Strategist"

    def test_finish_when_both_complete(self):
        state = create_initial_state("Q")
        state["messages"] = list(state["messages"]) + [
            AIMessage(content="ANALYSIS: done"),
            AIMessage(content="STRATEGY: three actions"),
        ]
        signals = refresh_control_signals(state)
        decision = decide_next_step({**state, **signals})
        assert decision.next_agent == "FINISH"

    def test_finish_on_error_threshold(self):
        state = create_initial_state("Q")
        state["error_count"] = 2
        decision = decide_next_step(state)
        assert decision.next_agent == "FINISH"

    def test_normalize_invalid_agent(self):
        assert normalize_agent("bogus") == "FINISH"
        assert normalize_agent("data_analyst") == "Data_Analyst"


class TestFallbackPolicy:
    def test_clarification_on_low_confidence(self):
        state = create_initial_state("?")
        state["confidence_score"] = 0.3
        state["has_analysis"] = False
        assert apply_fallback(state) == ASK_FOR_CLARIFICATION

    def test_no_fallback_when_confident(self):
        state = create_initial_state("Analyze Q1 revenue")
        state["confidence_score"] = 0.9
        state["has_analysis"] = False
        assert apply_fallback(state) is None


class TestSupervisorDecide:
    """Supervisor.decide() without LLM assessment (no langchain_openai import)."""

    def test_routes_to_analyst(self, mock_llm):
        SupervisorAgent = _load_supervisor_class()
        supervisor = SupervisorAgent(llm=mock_llm, use_llm_assessment=False)
        state = create_initial_state("Analyze revenue")
        next_agent, reasoning = supervisor.decide(state)
        assert next_agent == "Data_Analyst"
        assert reasoning


class TestSQLDecisionEngine:
    def test_cache_hit_goes_to_validate(self):
        assert route_after_cache({"cache_hit": True}) == "validate"

    def test_cache_miss_goes_to_plan(self):
        assert route_after_cache({"cache_hit": False}) == "plan"

    def test_invalid_sql_retries_then_fails(self):
        base = {
            "validation": {"is_valid": False},
            "plan": {"tables": ["regions"]},
        }
        assert route_after_validate(
            {**base, "attempts": 1},
            max_retries=2,
        ) == "generate"
        assert route_after_validate(
            {**base, "attempts": 3},
            max_retries=2,
        ) == "finalize_error"

    def test_execute_error_retries(self):
        assert route_after_execute(
            {"execution_error": "boom", "attempts": 1},
            max_retries=2,
        ) == "generate"

    def test_should_fail_safe(self):
        assert should_fail_safe(sql_invalid=True, retry_count=3, max_retries=2)
