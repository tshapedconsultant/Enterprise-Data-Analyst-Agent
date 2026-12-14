"""
Supervisor agent — state assessment and deterministic routing.

The LLM (when enabled) may only emit confidence and task signals.
Routing is always performed by ``core.decision_engine`` after
``core.fallback_policy`` evaluates hard guards.
"""

import logging
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from config import DEFAULT_MODEL, LLM_TEMPERATURE, VALID_AGENTS
from core.confidence_gates import passes_execution_gate, should_trust_output
from core.kill_switch import KillSwitchEngaged, call_provider, get_kill_switch
from core.decision_engine import RoutingDecision, decide_next_step, normalize_agent
from core.fallback_policy import (
    ASK_FOR_CLARIFICATION,
    apply_fallback,
)
from core.state import AgentState
from core.state_signals import refresh_control_signals

logger = logging.getLogger(__name__)


class SupervisorSignals(BaseModel):
    """
    Optional LLM output: assessment signals only (never routing).

    The decision engine ignores ``suggested_next`` if present.
    """

    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence in current conversation progress (0-1).",
    )
    needs_strategy: bool = Field(
        default=False,
        description="Whether strategic recommendations are still needed.",
    )
    needs_repair: bool = Field(
        default=False,
        description="Whether analysis output looks broken or incomplete.",
    )
    notes: str = Field(default="", description="Brief assessment notes.")

    @field_validator("confidence")
    @classmethod
    def clamp_confidence(cls, v: float) -> float:
        return max(0.0, min(1.0, float(v)))


class RouteResponse(BaseModel):
    """Legacy schema kept for tests that mock structured LLM routing."""

    next: str = Field(description="Deprecated — not used for routing.")
    reasoning: str = Field(default="")


class SupervisorAgent:
    """
    Supervisor: refreshes control signals, applies fallback policy,
    then delegates routing to the deterministic decision engine.
    """

    def __init__(
        self,
        llm: Optional[object] = None,
        *,
        use_llm_assessment: bool = False,
        max_iterations: int = 10,
    ):
        if llm is None:
            from langchain_openai import ChatOpenAI

            self.llm = ChatOpenAI(
                model=DEFAULT_MODEL,
                temperature=LLM_TEMPERATURE,
            )
        else:
            self.llm = llm

        self.use_llm_assessment = use_llm_assessment
        self.max_iterations = max_iterations
        self._assessment_chain = (
            self._build_assessment_chain() if use_llm_assessment else None
        )

    def _build_assessment_chain(self):
        from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

        system_prompt = """You assess progress of a data-analysis team conversation.
Return ONLY structured signals (confidence, needs_strategy, needs_repair, notes).
Do NOT choose the next agent — routing is handled by a separate rules engine."""
        prompt = ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            MessagesPlaceholder(variable_name="messages"),
            ("system", "Assess conversation progress. Return structured signals only."),
        ])
        return prompt | self.llm.with_structured_output(SupervisorSignals)

    def _merge_assessment(
        self, state: AgentState, signals: SupervisorSignals
    ) -> dict:
        """Fold trusted LLM signals into control fields."""
        update: dict = {
            "llm_needs_strategy": signals.needs_strategy,
            "llm_needs_repair": signals.needs_repair,
        }
        if should_trust_output(signals.confidence):
            update["confidence_score"] = min(
                float(state.get("confidence_score", 1.0)),
                signals.confidence,
            )
        if signals.needs_repair:
            update["uncertainty_flags"] = list(
                state.get("uncertainty_flags", [])
            ) + ["llm_needs_repair"]
        return update

    def decide(self, state: AgentState) -> tuple[str, str]:
        """
        Refresh signals, apply fallbacks, return (next_agent, reasoning).

        No LLM routing — ``decision_engine.decide_next_step`` is authoritative.
        """
        try:
            partial = refresh_control_signals(state)
            working: AgentState = {**state, **partial}  # type: ignore[assignment]

            if self.use_llm_assessment and self._assessment_chain is not None:
                try:
                    assessment = call_provider(
                        "supervisor_llm",
                        lambda: self._assessment_chain.invoke(working),
                    )
                except KillSwitchEngaged:
                    logger.warning("Kill switch engaged. Supervisor model call refused.")
                else:
                    working = {**working, **self._merge_assessment(working, assessment)}

            fallback_action = apply_fallback(working)
            if fallback_action == ASK_FOR_CLARIFICATION:
                return (
                    "FINISH",
                    "Low confidence in the request. Please clarify your data "
                    "analysis question (metrics, time range, dataset).",
                )

            decision: RoutingDecision = decide_next_step(
                working,
                max_iterations=self.max_iterations,
            )
            next_agent = normalize_agent(decision.next_agent)

            if next_agent not in VALID_AGENTS:
                return (
                    "FINISH",
                    f"Invalid routing '{decision.next_agent}' detected. Forcing termination.",
                )

            if (
                next_agent == "Business_Strategist"
                and working.get("has_strategy")
            ):
                return "FINISH", "Strategy already completed. Task is finished."

            # Same function the LangGraph edge uses. Naming a worker here
            # still does not start it: route_after_supervisor checks again.
            if next_agent != "FINISH" and get_kill_switch().is_engaged():
                return "FINISH", "Kill switch is engaged. Worker dispatch is refused."

            if next_agent != "FINISH" and not passes_execution_gate(working):
                return (
                    "FINISH",
                    "Execution gate refused the next worker: a worker error is set, "
                    "confidence is below the trust minimum, or an uncertainty flag is present.",
                )

            return next_agent, decision.reasoning

        except Exception as e:
            logger.exception("Supervisor decision failed")
            return "FINISH", f"Supervisor error: {str(e)}"
