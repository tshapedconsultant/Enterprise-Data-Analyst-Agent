"""
Deterministic routing for the SQL analytics LangGraph pipeline.

LLM agents only produce plans/SQL/insights; retry and fail-safe edges
are decided here from validation and attempt counters.
"""

from __future__ import annotations

from typing import Mapping, Any

FAIL_SAFE_RESPONSE = "finalize_error"
REGENERATE_SQL = "generate"
REPLAN = "plan"
EXECUTE = "execute"
SYNTHESIZE = "synthesize"
VALIDATE = "validate"


def route_after_cache(state: Mapping[str, Any]) -> str:
    return VALIDATE if state.get("cache_hit") else REPLAN


def route_after_validate(state: Mapping[str, Any], *, max_retries: int) -> str:
    if state.get("validation", {}).get("is_valid"):
        return EXECUTE
    if not state.get("plan"):
        return REPLAN
    if int(state.get("attempts", 0)) <= max_retries:
        return REGENERATE_SQL
    return FAIL_SAFE_RESPONSE


def route_after_execute(state: Mapping[str, Any], *, max_retries: int) -> str:
    if not state.get("execution_error"):
        return SYNTHESIZE
    if int(state.get("attempts", 0)) <= max_retries:
        return REGENERATE_SQL
    return FAIL_SAFE_RESPONSE


def should_fail_safe(
    *,
    sql_invalid: bool,
    retry_count: int,
    max_retries: int,
) -> bool:
    """True when invalid SQL has exhausted regeneration attempts."""
    return sql_invalid and retry_count > max_retries
