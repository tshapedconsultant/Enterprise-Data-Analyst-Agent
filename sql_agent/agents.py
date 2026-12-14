"""
LLM agents for the SQL analytics pipeline.

Three focused agents, each with a single responsibility and a structured
contract:

* :class:`PlannerAgent` - turns a natural-language question into a structured
  :class:`~sql_agent.state.QueryPlan`. **It never writes SQL.**
* :class:`SQLGeneratorAgent` - turns a plan (+ schema, + optional error
  feedback) into a single read-only SELECT.
* :class:`SynthesizerAgent` - turns query results into a grounded business
  insight, explicitly instructed not to invent data that is not present.

Agents use the same shared ``ChatOpenAI`` instance and structured-output
pattern as the rest of the codebase. Prompts are passed as explicit message
objects (not templates) to avoid brace-escaping pitfalls with schema text.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from langchain_core.messages import HumanMessage, SystemMessage

from config import DEFAULT_MODEL, LLM_TEMPERATURE
from core.kill_switch import get_kill_switch
from sql_agent.state import GeneratedSQL, QueryPlan

logger = logging.getLogger(__name__)


def _default_llm() -> Any:
    """Construct the default ChatOpenAI.

    ``langchain_openai`` is imported lazily so the agent classes can be imported
    (and the pipeline constructed with injected/fake LLMs) without pulling the
    full OpenAI stack - keeping the deterministic layers and tests lightweight.
    """
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(model=DEFAULT_MODEL, temperature=LLM_TEMPERATURE)


_PLANNER_SYSTEM = """You are the Planner in an enterprise SQL analytics pipeline.
Convert the user's question into a STRUCTURED QUERY PLAN. You DO NOT write SQL.

Given the database schema, identify:
- tables: only tables that are actually needed (use exact schema names)
- metrics: the measures/aggregations to compute (e.g. "SUM(quantity*unit_price)")
- filters: conditions to apply (e.g. "orders.status = 'completed'")
- joins: how the tables relate, using the declared foreign keys
- group_by / order_by: as needed by the question

Rules:
- Use ONLY tables and columns that exist in the provided schema.
- Prefer the minimal set of tables required.
- If the question needs data across tables, list the explicit join keys.
- Be precise; this plan is the only input the SQL generator receives."""

_GENERATOR_SYSTEM = """You are the SQL Generator in an enterprise analytics pipeline.
Generate ONE read-only SQL SELECT statement that fulfils the given query plan.

STRICT RULES:
1. Output a SINGLE SELECT statement only. Never INSERT/UPDATE/DELETE/DROP/ALTER/CREATE.
2. Use ONLY tables and columns present in the schema. Qualify columns with table
   aliases when multiple tables are involved.
3. Every JOIN MUST have an explicit ON condition using the declared foreign keys.
   Never produce a cartesian/cross join.
4. Apply the filters from the plan in a WHERE clause.
5. Target dialect: SQLite. Use standard SQL.
6. Do not add a trailing semicolon. Do not wrap the SQL in markdown fences.
7. If error feedback from a previous attempt is provided, FIX exactly that issue."""

_SYNTHESIZER_SYSTEM = """You are the Synthesizer in an enterprise analytics pipeline.
Turn SQL query results into a concise, business-ready insight.

STRICT RULES:
- Base your answer ONLY on the rows provided. Do NOT invent numbers, trends, or
  facts that are not in the data.
- If the result set is empty, say clearly that no matching data was found.
- Lead with the direct answer, then 1-2 supporting details if relevant.
- Keep it to a short paragraph. Quote concrete figures from the results."""


class PlannerAgent:
    """Question -> structured QueryPlan (no SQL)."""

    def __init__(self, llm: Optional[Any] = None):
        self.llm = llm or _default_llm()
        self.chain = self.llm.with_structured_output(QueryPlan)

    def plan(self, question: str, schema_text: str) -> QueryPlan:
        messages = [
            SystemMessage(content=_PLANNER_SYSTEM),
            HumanMessage(
                content=(
                    f"DATABASE SCHEMA:\n{schema_text}\n\n"
                    f"USER QUESTION:\n{question}\n\n"
                    "Produce the structured query plan."
                )
            ),
        ]
        get_kill_switch().refuse_or_raise("sql_planner")
        return self.chain.invoke(messages)


class SQLGeneratorAgent:
    """QueryPlan (+ schema, + optional feedback) -> single SELECT statement."""

    def __init__(self, llm: Optional[Any] = None):
        self.llm = llm or _default_llm()
        self.chain = self.llm.with_structured_output(GeneratedSQL)

    def generate(
        self,
        question: str,
        schema_text: str,
        plan: QueryPlan,
        feedback: Optional[str] = None,
        previous_sql: Optional[str] = None,
    ) -> GeneratedSQL:
        content = (
            f"DATABASE SCHEMA:\n{schema_text}\n\n"
            f"USER QUESTION:\n{question}\n\n"
            f"QUERY PLAN:\n{plan.to_prompt()}\n\n"
        )
        if feedback:
            content += (
                "A PREVIOUS ATTEMPT FAILED. Fix the SQL accordingly.\n"
                f"Previous SQL:\n{previous_sql}\n"
                f"Error feedback:\n{feedback}\n\n"
            )
        content += "Generate the corrected, valid SQL SELECT statement."
        messages = [
            SystemMessage(content=_GENERATOR_SYSTEM),
            HumanMessage(content=content),
        ]
        get_kill_switch().refuse_or_raise("sql_generator")
        return self.chain.invoke(messages)


class SynthesizerAgent:
    """Query results -> grounded business insight."""

    def __init__(self, llm: Optional[Any] = None):
        self.llm = llm or _default_llm()

    def synthesize(
        self,
        question: str,
        columns: list,
        rows: list,
        *,
        truncated: bool = False,
        max_rows: int = 50,
    ) -> str:
        preview = rows[:max_rows]
        records = [dict(zip(columns, r)) for r in preview]
        note = (
            f"\n(Note: results truncated; showing first {len(preview)} rows.)"
            if truncated or len(rows) > max_rows
            else ""
        )
        content = (
            f"USER QUESTION:\n{question}\n\n"
            f"COLUMNS: {columns}\n"
            f"RESULT ROWS ({len(rows)} total):\n"
            f"{json.dumps(records, default=str)}{note}\n\n"
            "Write the business insight grounded strictly in these results."
        )
        messages = [
            SystemMessage(content=_SYNTHESIZER_SYSTEM),
            HumanMessage(content=content),
        ]
        get_kill_switch().refuse_or_raise("sql_synthesizer")
        response = self.llm.invoke(messages)
        return getattr(response, "content", str(response))
