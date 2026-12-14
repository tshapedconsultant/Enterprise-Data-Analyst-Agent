"""
``passes_execution_gate`` is the team-graph permission to start a worker.

``should_trust_output`` compares a confidence number with a minimum. The gate
uses that comparison, and also refuses a worker error, any uncertainty flag,
or an engaged process-local kill switch. ``approve_execution`` returns this
same answer. LangGraph calls the gate from ``route_after_supervisor``.

The SQL pipeline does not call this function. ``sql_agent/executor.py`` checks
the kill switch on its own, immediately before a statement runs.
"""

from __future__ import annotations

from typing import Mapping, Any

from core.kill_switch import get_kill_switch

# Minimum confidence to treat worker/supervisor LLM signals as trustworthy.
MIN_TRUST_CONFIDENCE: float = 0.7

# Below this, fallback policy may request clarification instead of routing.
CLARIFICATION_THRESHOLD: float = 0.5


def should_trust_output(confidence: float, *, minimum: float = MIN_TRUST_CONFIDENCE) -> bool:
    """Return True when confidence meets the trust gate."""
    return confidence >= minimum


def passes_execution_gate(state: Mapping[str, Any]) -> bool:
    """
    Whether the workflow may proceed to the next worker without fallback.

    Uses explicit control signals, the confidence score, and the kill switch.
    """
    if get_kill_switch().refuse_if_engaged("worker_dispatch"):
        return False
    if state.get("last_error"):
        return False
    if not should_trust_output(float(state.get("confidence_score", 0.0))):
        return False
    if state.get("uncertainty_flags"):
        return False
    return True
