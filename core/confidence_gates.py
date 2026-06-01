"""
Confidence thresholds for trusting LLM-produced signals.

Routing and execution approval use deterministic rules; confidence gates
decide whether optional LLM assessments may influence fallback behavior.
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
