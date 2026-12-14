"""
Deterministic decision engine for multi-agent workflow routing.

No LLM calls — applies hard guards, completion checks, loop detection,
and sequential routing (analyst → strategist → finish).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Any, Optional

from config import MAX_ITERATIONS_DEFAULT, VALID_AGENTS
from core.confidence_gates import passes_execution_gate


@dataclass(frozen=True)
class RoutingDecision:
    """Result of a routing decision."""

    next_agent: str
    reasoning: str
    approved: bool = True


def decide_next_step(
    state: Mapping[str, Any],
    *,
    max_iterations: int = MAX_ITERATIONS_DEFAULT,
) -> RoutingDecision:
    """
    Choose the next agent using explicit control signals only.

    Order: hard stops → completion → loop guard → sequential routing.
    """
    iteration = int(state.get("iteration_count", 0))
    error_count = int(state.get("error_count", 0))

    if iteration >= max_iterations:
        return RoutingDecision(
            "FINISH",
            f"Maximum iterations ({max_iterations}) reached.",
        )

    if error_count >= 2:
        return RoutingDecision("FINISH", "Error threshold reached (>= 2 errors).")

    if state.get("has_sql_error"):
        return RoutingDecision(
            "FINISH",
            "SQL error flagged; supervisor workflow cannot repair SQL.",
        )

    if state.get("missing_schema_match"):
        return RoutingDecision(
            "FINISH",
            "Schema mismatch detected; cannot route safely.",
        )

    has_analysis = bool(state.get("has_analysis"))
    has_strategy = bool(state.get("has_strategy"))

    if has_analysis and has_strategy:
        return RoutingDecision(
            "FINISH",
            "Analysis and strategy tasks completed.",
        )

    stuck = _detect_stuck_loop(state, has_analysis, has_strategy)
    if stuck:
        return RoutingDecision(
            "FINISH",
            f"Prevented infinite loop: {stuck} repeated without completing its task.",
        )

    if has_strategy and not has_analysis:
        # Inconsistent state — finish rather than route backwards unpredictably.
        return RoutingDecision("FINISH", "Strategy without analysis; terminating.")

    if not has_analysis:
        return RoutingDecision(
            "Data_Analyst",
            "Analysis required before strategic recommendations.",
        )

    if has_analysis and not has_strategy:
        return RoutingDecision(
            "Business_Strategist",
            "Analysis complete; strategy recommendations required.",
        )

    return RoutingDecision("FINISH", "No further work required.")


def approve_execution(state: Mapping[str, Any]) -> bool:
    """Whether a worker may start. Same answer as ``passes_execution_gate``.

    An empty mapping is refused, because confidence is missing. Repeated
    errors still end the route in ``decide_next_step``; they do not form a
    second permission.
    """
    return passes_execution_gate(state)


def _detect_stuck_loop(
    state: Mapping[str, Any],
    has_analysis: bool,
    has_strategy: bool,
) -> Optional[str]:
    """Return agent name if the same route repeats without producing output."""
    routings = state.get("supervisor_routings")
    if not isinstance(routings, list) or len(routings) < 2:
        return None
    if len(set(routings[-2:])) != 1:
        return None
    agent = routings[-1]
    if agent == "FINISH":
        return None
    if agent == "Data_Analyst" and not has_analysis:
        return agent
    if agent == "Business_Strategist" and not has_strategy:
        return agent
    return None


def normalize_agent(name: str) -> str:
    """Map legacy/alias names to VALID_AGENTS members."""
    mapping = {
        "data_analyst": "Data_Analyst",
        "data analyst": "Data_Analyst",
        "analyst": "Data_Analyst",
        "business_strategist": "Business_Strategist",
        "business strategist": "Business_Strategist",
        "strategist": "Business_Strategist",
        "visualizer": "Business_Strategist",
        "finish": "FINISH",
        "end": "FINISH",
        "done": "FINISH",
        "complete": "FINISH",
    }
    normalized = mapping.get(name.strip().lower(), name.strip())
    if normalized not in VALID_AGENTS:
        return "FINISH"
    return normalized


def route_after_supervisor(state: Mapping[str, Any]) -> str:
    """LangGraph conditional edge: second authorization before a worker.

    ``next_agent`` in state is not enough. This re-checks ``VALID_AGENTS``
    and ``passes_execution_gate`` immediately before dispatch. An engaged
    kill switch fails that gate. The SQL pipeline does not use this edge;
    its executor checks the switch itself.
    """
    raw = state.get("next_agent")
    if not raw:
        return "FINISH"
    destination = normalize_agent(str(raw))
    if destination == "FINISH":
        return "FINISH"
    if not passes_execution_gate(state):
        return "FINISH"
    return destination
