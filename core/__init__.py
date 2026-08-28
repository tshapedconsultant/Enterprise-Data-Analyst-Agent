"""
Core package for Multi-Agent Data Analysis with LangGraph Governance.

State, deterministic routing, confidence gates, and fallback policy.
"""

from core.state import (
    AgentState,
    create_initial_state,
    merge_partial_state,
)
from core.decision_engine import RoutingDecision, decide_next_step
from core.confidence_gates import should_trust_output, MIN_TRUST_CONFIDENCE
from core.fallback_policy import apply_fallback

__all__ = [
    "AgentState",
    "create_initial_state",
    "merge_partial_state",
    "RoutingDecision",
    "decide_next_step",
    "should_trust_output",
    "MIN_TRUST_CONFIDENCE",
    "apply_fallback",
]
