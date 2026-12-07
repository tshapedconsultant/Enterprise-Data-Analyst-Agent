"""
Three separate checks. They are not substitutes for each other.

``should_trust_output`` compares a confidence number with a minimum. It does
not choose an agent and it does not authorize a worker.

``passes_execution_gate`` is the workflow gate. ``SupervisorAgent.decide``
calls it after fallback and after routing, and only when the next step would
be a worker. It refuses a worker error, confidence below the trust minimum,
or any uncertainty flag.

Fallback clarification is ``apply_fallback`` in ``fallback_policy``. Repeated
errors are ``approve_execution`` in ``decision_engine``. Neither function is
this gate, and this gate does not call them.
"""

from __future__ import annotations

from typing import Mapping, Any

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

    Uses explicit control signals plus the confidence score.
    """
    if state.get("last_error"):
        return False
    if not should_trust_output(float(state.get("confidence_score", 0.0))):
        return False
    if state.get("uncertainty_flags"):
        return False
    return True
