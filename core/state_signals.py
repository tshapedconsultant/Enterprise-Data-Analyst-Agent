"""
Derive deterministic control signals from workflow state and messages.

No LLM calls — scans conversation content and error counters only.
"""

from __future__ import annotations

import re
from typing import Optional

from langchain_core.messages import BaseMessage, HumanMessage

from core.state import AgentState


def _message_text(messages: list[BaseMessage], *, tail: int = 12) -> str:
    recent = messages[-tail:] if len(messages) > tail else messages
    parts = []
    for msg in recent:
        if hasattr(msg, "content") and msg.content:
            parts.append(str(msg.content))
    return " ".join(parts)


def _extract_user_query(messages: list[BaseMessage]) -> str:
    for msg in messages:
        if isinstance(msg, HumanMessage) and msg.content:
            return str(msg.content)
    if messages and hasattr(messages[0], "content"):
        return str(messages[0].content)
    return ""


def _supervisor_routings(messages: list[BaseMessage], *, tail: int = 8) -> list[str]:
    recent = messages[-tail:] if len(messages) > tail else messages
    routings: list[str] = []
    for msg in recent:
        if not hasattr(msg, "content") or not msg.content:
            continue
        content = str(msg.content)
        if "[Supervisor]" in content and "Routing to" in content:
            match = re.search(r"Routing to\s+([^.]+)", content)
            if match:
                routings.append(match.group(1).strip())
    return routings


def refresh_control_signals(state: AgentState) -> dict:
    """
    Recompute boolean control signals and confidence from the current state.

    Returns a partial state update suitable for merge_partial_state.
    """
    messages = list(state.get("messages", []))
    text = _message_text(messages)

    has_analysis = "ANALYSIS:" in text
    has_strategy = "STRATEGY:" in text
    has_error_msg = any(
        hasattr(m, "content") and m.content and str(m.content).startswith("ERROR:")
        for m in messages[-5:]
    )

    error_count = int(state.get("error_count", 0))
    if state.get("last_error") or has_error_msg:
        error_count = max(error_count, 1)
        if has_error_msg:
            error_count = max(error_count, 2)

    confidence = _compute_confidence(
        has_analysis=has_analysis,
        has_strategy=has_strategy,
        error_count=error_count,
        last_error=state.get("last_error"),
    )

    uncertainty_flags: list[str] = []
    if not has_analysis and not state.get("needs_analysis", True):
        uncertainty_flags.append("needs_analysis_unclear")
    if confidence < 0.7 and not has_analysis:
        uncertainty_flags.append("low_confidence_pre_analysis")

    routings = _supervisor_routings(messages)

    return {
        "user_query": _extract_user_query(messages),
        "has_analysis": has_analysis,
        "has_strategy": has_strategy,
        "needs_analysis": not has_analysis,
        "needs_strategy": has_analysis and not has_strategy,
        "error_count": error_count,
        "confidence_score": confidence,
        "uncertainty_flags": uncertainty_flags,
        "last_agent": state.get("last_agent"),
        "supervisor_routings": routings,
    }


def _compute_confidence(
    *,
    has_analysis: bool,
    has_strategy: bool,
    error_count: int,
    last_error: Optional[str],
) -> float:
    if last_error or error_count >= 2:
        return 0.25
    if error_count >= 1:
        return 0.45
    if has_analysis and has_strategy:
        return 1.0
    if has_analysis:
        return 0.88
    return 0.78
