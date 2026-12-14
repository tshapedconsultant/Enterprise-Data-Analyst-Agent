"""
Tests for deterministic routing (core + sql_agent decision engines).
"""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from core.decision_engine import (
    approve_execution,
    decide_next_step,
    normalize_agent,
    route_after_supervisor,
)
from core.fallback_policy import ASK_FOR_CLARIFICATION, apply_fallback
from core.confidence_gates import passes_execution_gate, should_trust_output
from core.kill_switch import get_kill_switch, reset_kill_switch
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
        assert should_trust_output(0.7)
        assert not should_trust_output(0.4)
        assert should_trust_output(0.6, minimum=0.5)
        assert not should_trust_output(0.6)

    def test_execution_gate_requires_trust_and_clean_signals(self):
        trusted = {"confidence_score": 0.91}
        assert passes_execution_gate(trusted) is True
        assert passes_execution_gate({"confidence_score": 0.91, "last_error": "worker failed"}) is False
        assert passes_execution_gate({"confidence_score": 0.2}) is False
        assert passes_execution_gate({}) is False
        assert passes_execution_gate({"confidence_score": 0.95, "uncertainty_flags": ["thin evidence"]}) is False

    def test_passes_execution_gate(self):
        state = create_initial_state("Analyze revenue")
        assert passes_execution_gate(state)
        blocked = {**state, "last_error": "boom"}
        assert not passes_execution_gate(blocked)
        uncertain = {**state, "uncertainty_flags": ["llm_needs_repair"]}
        assert not passes_execution_gate(uncertain)
        low = {**state, "confidence_score": 0.4}
        assert not passes_execution_gate(low)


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

    def test_finish_on_iteration_cap(self):
        decision = decide_next_step({"iteration_count": 3}, max_iterations=3)
        assert decision.next_agent == "FINISH"
        assert "Maximum iterations" in decision.reasoning

    def test_finish_on_sql_error(self):
        decision = decide_next_step({"has_sql_error": True})
        assert decision.next_agent == "FINISH"
        assert "SQL error" in decision.reasoning

    def test_finish_on_schema_mismatch(self):
        decision = decide_next_step({"missing_schema_match": True})
        assert "Schema mismatch" in decision.reasoning

    def test_finish_when_strategy_has_no_analysis(self):
        decision = decide_next_step({"has_strategy": True, "has_analysis": False})
        assert "Strategy without analysis" in decision.reasoning

    def test_stuck_analyst_loop_finishes(self):
        decision = decide_next_step(
            {
                "has_analysis": False,
                "supervisor_routings": ["Data_Analyst", "Data_Analyst"],
            }
        )
        assert "infinite loop" in decision.reasoning

    def test_stuck_strategist_loop_finishes(self):
        decision = decide_next_step(
            {
                "has_analysis": True,
                "has_strategy": False,
                "supervisor_routings": ["Business_Strategist", "Business_Strategist"],
            }
        )
        assert decision.next_agent == "FINISH"

    def test_repeated_finish_is_not_a_stuck_worker(self):
        decision = decide_next_step(
            {
                "has_analysis": False,
                "supervisor_routings": ["FINISH", "FINISH"],
            }
        )
        assert decision.next_agent == "Data_Analyst"

    def test_unrelated_repeat_does_not_stop_routing(self):
        decision = decide_next_step(
            {
                "has_analysis": False,
                "supervisor_routings": ["Other", "Other"],
            }
        )
        assert decision.next_agent == "Data_Analyst"

    def test_approve_execution_is_the_execution_gate(self):
        assert approve_execution({}) is False
        assert approve_execution({}) is passes_execution_gate({})
        assert approve_execution({"confidence_score": 0.91}) is True
        assert approve_execution({"confidence_score": 0.91, "last_error": "worker failed"}) is False
        assert approve_execution({"confidence_score": 0.2}) is False
        assert approve_execution({"confidence_score": 0.95, "uncertainty_flags": ["thin evidence"]}) is False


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


class TestRouteAfterSupervisor:
    def test_dispatches_when_authorized(self):
        state = create_initial_state("Analyze revenue")
        state["next_agent"] = "Data_Analyst"
        assert route_after_supervisor(state) == "Data_Analyst"

    def test_second_authorization_blocks_stale_next_agent(self):
        state = create_initial_state("Analyze revenue")
        state["next_agent"] = "Data_Analyst"
        state["last_error"] = "tool failed"
        assert route_after_supervisor(state) == "FINISH"

    def test_kill_switch_refuses_an_otherwise_authorized_worker(self):
        state = create_initial_state("Analyze revenue")
        state["next_agent"] = "Data_Analyst"
        state["confidence_score"] = 0.9
        get_kill_switch().engage(actor="ops", reason="halt")
        try:
            assert route_after_supervisor(state) == "FINISH"
            assert passes_execution_gate(state) is False
        finally:
            reset_kill_switch()

    def test_invalid_or_missing_destination_finishes(self):
        state = create_initial_state("Analyze revenue")
        assert route_after_supervisor(state) == "FINISH"
        state["next_agent"] = "not_an_agent"
        assert route_after_supervisor(state) == "FINISH"


class TestSupervisorDecide:
    """Supervisor.decide() without LLM assessment (no langchain_openai import)."""

    def test_routes_to_analyst(self, mock_llm):
        SupervisorAgent = _load_supervisor_class()
        supervisor = SupervisorAgent(llm=mock_llm, use_llm_assessment=False)
        state = create_initial_state("Analyze revenue")
        next_agent, reasoning = supervisor.decide(state)
        assert next_agent == "Data_Analyst"
        assert reasoning

    def test_execution_gate_blocks_the_next_worker_after_an_error(self, mock_llm):
        SupervisorAgent = _load_supervisor_class()
        supervisor = SupervisorAgent(llm=mock_llm, use_llm_assessment=False)
        state = create_initial_state("Q")
        state["messages"] = list(state["messages"]) + [
            AIMessage(content="ANALYSIS: done"),
        ]
        state["last_error"] = "worker failed"
        next_agent, reasoning = supervisor.decide(state)
        assert next_agent == "FINISH"
        assert "Execution gate refused" in reasoning

    def test_execution_gate_blocks_when_the_analysis_need_is_unclear(self, mock_llm):
        SupervisorAgent = _load_supervisor_class()
        supervisor = SupervisorAgent(llm=mock_llm, use_llm_assessment=False)
        state = create_initial_state("Analyze revenue")
        state["needs_analysis"] = False
        next_agent, reasoning = supervisor.decide(state)
        assert next_agent == "FINISH"
        assert "Execution gate refused" in reasoning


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
