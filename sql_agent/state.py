"""
Pipeline state and structured agent I/O models.

``SQLPipelineState`` is the single object threaded through the LangGraph
pipeline. The Pydantic models define the *structured* contracts between stages
so each agent returns a validated object rather than free-form text.
"""

from __future__ import annotations

from typing import List, Optional, TypedDict

from pydantic import BaseModel, Field


class QueryPlan(BaseModel):
    """Structured query plan produced by the Planner. Contains NO SQL."""

    tables: List[str] = Field(
        default_factory=list,
        description="Tables required to answer the question (registry names).",
    )
    metrics: List[str] = Field(
        default_factory=list,
        description="Metrics/aggregations to compute, e.g. 'SUM of revenue'.",
    )
    filters: List[str] = Field(
        default_factory=list,
        description="Filters to apply, e.g. \"status = 'completed'\".",
    )
    joins: List[str] = Field(
        default_factory=list,
        description="Join relationships, e.g. 'orders.customer_id = customers.customer_id'.",
    )
    group_by: List[str] = Field(default_factory=list)
    order_by: List[str] = Field(default_factory=list)
    reasoning: str = Field(
        default="", description="Short explanation of the plan."
    )

    def to_prompt(self) -> str:
        """Render the plan as plain text for the SQL generator prompt."""
        lines = [
            f"Tables: {', '.join(self.tables) or '-'}",
            f"Metrics: {', '.join(self.metrics) or '-'}",
            f"Filters: {', '.join(self.filters) or '-'}",
            f"Joins: {', '.join(self.joins) or '-'}",
            f"Group by: {', '.join(self.group_by) or '-'}",
            f"Order by: {', '.join(self.order_by) or '-'}",
        ]
        return "\n".join(lines)


class GeneratedSQL(BaseModel):
    """SQL produced by the SQL Generator from a query plan."""

    sql: str = Field(description="A single read-only SELECT statement.")
    explanation: str = Field(
        default="", description="One-sentence explanation of the query."
    )


class SQLPipelineState(TypedDict, total=False):
    """State threaded through the LangGraph SQL pipeline."""

    question: str
    schema_text: str

    plan: Optional[dict]          # serialized QueryPlan
    sql: Optional[str]            # current candidate SQL
    sql_explanation: Optional[str]

    validation: Optional[dict]    # serialized SQLValidationResult
    execution_error: Optional[str]
    result: Optional[dict]        # {columns, rows, row_count, truncated, ...}
    insight: Optional[str]        # final business insight

    attempts: int                 # SQL (re)generation attempts so far
    max_retries: int
    last_feedback: Optional[str]  # error/validation feedback for regeneration
    cache_hit: bool
    history: List[str]            # audit trail of stage transitions
    status: str                   # 'success' | 'failed'
