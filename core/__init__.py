"""
Core package for Multi-Agent Data Analysis with LangGraph Governance.

State, deterministic routing, confidence gates, and fallback policy.
"""

from core.state import (
    AgentState,
    create_initial_state,
    merge_partial_state,
)
from core.decision_engine import (
    RoutingDecision,
    approve_execution,
    decide_next_step,
    route_after_supervisor,
)
from core.confidence_gates import (
    MIN_TRUST_CONFIDENCE,
    passes_execution_gate,
    should_trust_output,
)
from core.fallback_policy import apply_fallback

__all__ = [
    "AgentState",
    "create_initial_state",
    "merge_partial_state",
    "RoutingDecision",
    "decide_next_step",
    "approve_execution",
    "route_after_supervisor",
    "should_trust_output",
    "passes_execution_gate",
    "MIN_TRUST_CONFIDENCE",
    "apply_fallback",
]

