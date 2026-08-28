"""
State management for the multi-agent workflow.

This module defines the state schema and state management utilities used
throughout the LangGraph workflow.
"""

from typing import Sequence, Optional, TypedDict
from langchain_core.messages import BaseMessage


class AgentState(TypedDict, total=False):
    """
    State schema for the multi-agent workflow.

    LangGraph nodes return partial updates conforming to this schema.
    Control-signal fields are refreshed by ``state_signals.refresh_control_signals``
    before each routing decision; routing is applied by ``decision_engine``.
    """

    # Conversation (overwrite channel — nodes return full accumulated list)
    messages: Sequence[BaseMessage]

    # Routing output (set by supervisor node)
    next_agent: Optional[str]
    iteration_count: int
    last_error: Optional[str]
    reasoning: Optional[str]
    raw_data: Optional[dict]

    # Deterministic control signals (updated without LLM)
    user_query: str
    has_analysis: bool
    has_strategy: bool
    has_sql_error: bool
    missing_schema_match: bool
    needs_analysis: bool
    needs_strategy: bool
    error_count: int
    confidence_score: float
    uncertainty_flags: list[str]
    last_agent: Optional[str]
    supervisor_routings: list[str]

    # SQL-adjacent counters (used when unified with SQL workflow / fallbacks)
    invalid_sql_attempts: int
    schema_conflict: bool

    # Optional LLM assessment (signals only — not routing)
    llm_needs_strategy: Optional[bool]
    llm_needs_repair: Optional[bool]


def create_initial_state(query: str) -> AgentState:
    """
    Create initial workflow state from a user query.

    Args:
        query: Initial user query string

    Returns:
        AgentState dictionary with initialized values
    """
    from langchain_core.messages import HumanMessage

    return {
        "messages": [HumanMessage(content=query)],
        "next_agent": None,
        "iteration_count": 0,
        "last_error": None,
        "reasoning": None,
        "raw_data": None,
        "user_query": query,
        "has_analysis": False,
        "has_strategy": False,
        "has_sql_error": False,
        "missing_schema_match": False,
        "needs_analysis": True,
        "needs_strategy": False,
        "error_count": 0,
        "confidence_score": 0.78,
        "uncertainty_flags": [],
        "last_agent": None,
        "supervisor_routings": [],
        "invalid_sql_attempts": 0,
        "schema_conflict": False,
        "llm_needs_strategy": None,
        "llm_needs_repair": None,
    }


def merge_partial_state(state: AgentState, partial: dict) -> AgentState:
    """
    Safely merge a partial state update into the full state.

    Args:
        state: Current full state
        partial: Partial state update from a node

    Returns:
        Updated state with partial changes applied
    """
    updated = dict(state)

    scalar_keys = (
        "next_agent",
        "iteration_count",
        "last_error",
        "reasoning",
        "raw_data",
        "user_query",
        "has_analysis",
        "has_strategy",
        "has_sql_error",
        "missing_schema_match",
        "needs_analysis",
        "needs_strategy",
        "error_count",
        "confidence_score",
        "last_agent",
        "invalid_sql_attempts",
        "schema_conflict",
        "llm_needs_strategy",
        "llm_needs_repair",
    )
    for key in scalar_keys:
        if key in partial:
            updated[key] = partial[key]

    if "messages" in partial:
        updated["messages"] = list(partial["messages"])

    if "uncertainty_flags" in partial:
        updated["uncertainty_flags"] = list(partial["uncertainty_flags"])

    if "supervisor_routings" in partial:
        updated["supervisor_routings"] = list(partial["supervisor_routings"])

    return updated  # type: ignore[return-value]
