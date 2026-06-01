"""
Deterministic fallback actions when LLM output is untrusted or limits are hit.

Returns symbolic action names; callers map them to FINISH messages or
pipeline-specific recovery (SQL hard reset, schema reload).
"""

from __future__ import annotations

from typing import Mapping, Any, Optional

from core.confidence_gates import CLARIFICATION_THRESHOLD, should_trust_output

# Symbolic fallback actions (not LangGraph node names unless wired).
ASK_FOR_CLARIFICATION = "ASK_FOR_CLARIFICATION"
HARD_RESET_SQL = "HARD_RESET_SQL"
SCHEMA_RELOAD = "SCHEMA_RELOAD"
FAIL_SAFE_RESPONSE = "FAIL_SAFE_RESPONSE"


def apply_fallback(state: Mapping[str, Any]) -> Optional[str]:
    """
    Evaluate fallback rules. Returns an action name or None to proceed normally.
    """
    confidence = float(state.get("confidence_score", 1.0))

    if confidence < CLARIFICATION_THRESHOLD and not state.get("has_analysis"):
        return ASK_FOR_CLARIFICATION

    if int(state.get("invalid_sql_attempts", 0)) > 1:
        return HARD_RESET_SQL

    if state.get("schema_conflict"):
        return SCHEMA_RELOAD

    if state.get("has_sql_error") and int(state.get("error_count", 0)) >= 2:
        return FAIL_SAFE_RESPONSE

    if not should_trust_output(confidence) and state.get("uncertainty_flags"):
        if not state.get("has_analysis"):
            return ASK_FOR_CLARIFICATION

    return None
