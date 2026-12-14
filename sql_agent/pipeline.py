"""
SQL analytics multi-agent pipeline (LangGraph).

Wires the five stages into an explicit state machine with a bounded
error-correction loop:

    cache_lookup
        | (miss)                         (hit)
        v                                  |
      plan --> generate --> validate <-----+
                   ^            |
                   |   (invalid & retries left)
                   |            v (valid)
                   +------- execute ----> synthesize --> END
                   ^            |
                   | (db error & retries left)
                   +------------+
                                | (out of retries, anywhere)
                                v
                          finalize_error --> END

The validator and executor never trust the generator: invalid SQL or runtime
errors are fed back (with the schema + the failing SQL) to the generator, up to
``max_retries`` times. LangSmith tracing (already configured in the repo) is
attached per run with SQL-pipeline tags and governance metadata.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, StateGraph

from sql_agent.agents import PlannerAgent, SQLGeneratorAgent, SynthesizerAgent
from sql_agent.cache import get_cache, make_question_key
from sql_agent.config import MAX_SQL_RETRIES
from sql_agent.database import build_demo_database, get_demo_schema_registry
from sql_agent.executor import QueryExecutionError, ReadOnlyQueryExecutor
from sql_agent.safety import validate_sql
from sql_agent.schema import SchemaRegistry
from sql_agent.decision_engine import (
    route_after_cache,
    route_after_execute,
    route_after_validate,
)
from sql_agent.state import GeneratedSQL, QueryPlan, SQLPipelineState
from core.kill_switch import (
    KillSwitchEngaged,
    bind_run_epoch,
    current_run_epoch,
    find_kill_switch,
    get_kill_switch,
)
from utils.observability import build_sql_run_config
from utils.security_guard import is_prompt_injection_attempt, sql_fingerprint

logger = logging.getLogger(__name__)


class SQLAnalyticsPipeline:
    """Enterprise SQL analytics pipeline: plan -> generate -> validate -> execute -> synthesize."""

    def __init__(
        self,
        *,
        registry: Optional[SchemaRegistry] = None,
        db_path: Optional[str] = None,
        max_retries: int = MAX_SQL_RETRIES,
        build_db_if_missing: bool = True,
        planner=None,
        generator=None,
        synthesizer=None,
        executor=None,
        cache=None,
    ):
        self.registry = registry or get_demo_schema_registry()
        self.schema_text = self.registry.to_llm_format()
        self.max_retries = max_retries

        if build_db_if_missing:
            self.db_path = build_demo_database(db_path) if db_path else build_demo_database()
        else:
            self.db_path = db_path

        # Agents/executor/cache are injectable so the orchestration (retry loops,
        # cache routing) can be tested deterministically without an LLM. When not
        # injected, the real LLM-backed agents are constructed lazily here.
        self.planner = planner or PlannerAgent()
        self.generator = generator or SQLGeneratorAgent()
        self.synthesizer = synthesizer or SynthesizerAgent()
        self.executor = executor or (
            ReadOnlyQueryExecutor(self.db_path, registry=self.registry)
            if self.db_path
            else ReadOnlyQueryExecutor(registry=self.registry)
        )
        self.cache = cache if cache is not None else get_cache()
        self.graph = self._build_graph()

    # -- nodes --------------------------------------------------------------

    def _cache_lookup_node(self, state: SQLPipelineState) -> dict:
        key = make_question_key(state["question"], self.schema_text[:64])
        cached = self.cache.get(key)
        history = list(state.get("history", []))
        if cached:
            history.append("cache_lookup: HIT")
            return {"sql": cached, "cache_hit": True, "history": history}
        history.append("cache_lookup: miss")
        return {"cache_hit": False, "history": history}

    def _plan_node(self, state: SQLPipelineState) -> dict:
        history = list(state.get("history", []))
        self._require_model_stage("sql_planner")
        plan = self.planner.plan(state["question"], self.schema_text)
        self._require_model_stage("sql_planner")
        history.append(f"plan: tables={plan.tables}")
        return {"plan": plan.model_dump(), "history": history}

    def _generate_node(self, state: SQLPipelineState) -> dict:
        history = list(state.get("history", []))
        plan = QueryPlan(**state["plan"]) if state.get("plan") else QueryPlan()
        feedback = state.get("last_feedback")
        schema_for_gen = (
            self.registry.to_llm_format(plan.tables)
            if plan.tables
            else self.schema_text
        )
        self._require_model_stage("sql_generator")
        result = self.generator.generate(
            question=state["question"],
            schema_text=schema_for_gen,
            plan=plan,
            feedback=feedback,
            previous_sql=state.get("sql"),
        )
        self._require_model_stage("sql_generator")
        attempts = state.get("attempts", 0) + 1
        history.append(
            f"generate(attempt {attempts}): {result.sql[:60]}"
        )
        return {
            "sql": result.sql,
            "sql_explanation": result.explanation,
            "attempts": attempts,
            "last_feedback": None,
            "history": history,
        }

    def _validate_node(self, state: SQLPipelineState) -> dict:
        history = list(state.get("history", []))
        result = validate_sql(state["sql"], self.registry)
        history.append(
            f"validate: {'OK' if result.is_valid else 'INVALID'} "
            f"({len(result.errors)} errors, {len(result.warnings)} warnings)"
        )
        update = {
            "validation": {
                "is_valid": result.is_valid,
                "errors": result.errors,
                "warnings": result.warnings,
                "statement_type": result.statement_type,
                "tables": result.tables,
            },
            "history": history,
        }
        if not result.is_valid:
            update["last_feedback"] = result.as_feedback()
        return update

    def _execute_node(self, state: SQLPipelineState) -> dict:
        history = list(state.get("history", []))
        try:
            qr = self.executor.execute(state["sql"])
        except QueryExecutionError as e:
            history.append(f"execute: ERROR {str(e)[:60]}")
            return {
                "execution_error": str(e),
                "last_feedback": f"Execution error: {e}",
                "history": history,
            }
        # Success: cache the question->SQL mapping for future runs.
        if not state.get("cache_hit"):
            self.cache.set(
                make_question_key(state["question"], self.schema_text[:64]),
                state["sql"],
            )
        history.append(f"execute: {qr.row_count} rows in {qr.elapsed_ms}ms")
        return {
            "execution_error": None,
            "result": {
                "columns": qr.columns,
                "rows": [list(r) for r in qr.rows],
                "row_count": qr.row_count,
                "truncated": qr.truncated,
                "sql_executed": qr.sql_executed,
                "elapsed_ms": qr.elapsed_ms,
            },
            "history": history,
        }

    def _synthesize_node(self, state: SQLPipelineState) -> dict:
        history = list(state.get("history", []))
        result = state["result"]
        self._require_model_stage("sql_synthesizer")
        insight = self.synthesizer.synthesize(
            state["question"],
            result["columns"],
            result["rows"],
            truncated=result.get("truncated", False),
        )
        self._require_model_stage("sql_synthesizer")
        history.append("synthesize: insight produced")
        return {"insight": insight, "status": "success", "history": history}

    def _require_model_stage(self, surface: str) -> None:
        """Refuse a stage when the switch is engaged or this run's epoch moved.

        Injected agents do not go through ``call_provider``, so the stage
        itself checks the run epoch before the call and again after it.
        """
        get_kill_switch().refuse_or_raise(surface)
        bound = current_run_epoch()
        if bound is not None and get_kill_switch().revoked_since(bound):
            raise KillSwitchEngaged(surface)

    def _finalize_error_node(self, state: SQLPipelineState) -> dict:
        history = list(state.get("history", []))
        feedback = state.get("last_feedback") or "unknown error"
        msg = (
            "Unable to produce a safe, valid query for this question after "
            f"{state.get('attempts', 0)} attempt(s). Last issue: {feedback}"
        )
        history.append("finalize_error")
        return {"insight": msg, "status": "failed", "history": history}

    # -- graph (routing via sql_agent.decision_engine — no LLM) ------------

    def _build_graph(self):
        g = StateGraph(SQLPipelineState)

        # Wrap nodes with LangSmith run names + tags for per-stage filterability.
        def node(fn, name):
            return RunnableLambda(fn).with_config(run_name=name, tags=[name])

        g.add_node("cache_lookup", node(self._cache_lookup_node, "cache_lookup"))
        g.add_node("plan", node(self._plan_node, "planner_agent"))
        g.add_node("generate", node(self._generate_node, "sql_generator"))
        g.add_node("validate", node(self._validate_node, "sql_validator"))
        g.add_node("execute", node(self._execute_node, "query_executor"))
        g.add_node("synthesize", node(self._synthesize_node, "synthesizer"))
        g.add_node("finalize_error", node(self._finalize_error_node, "finalize_error"))

        g.set_entry_point("cache_lookup")
        g.add_conditional_edges(
            "cache_lookup",
            route_after_cache,
            {"plan": "plan", "validate": "validate"},
        )
        g.add_edge("plan", "generate")
        g.add_edge("generate", "validate")
        g.add_conditional_edges(
            "validate",
            lambda s: route_after_validate(s, max_retries=self.max_retries),
            {
                "execute": "execute",
                "generate": "generate",
                "plan": "plan",
                "finalize_error": "finalize_error",
            },
        )
        g.add_conditional_edges(
            "execute",
            lambda s: route_after_execute(s, max_retries=self.max_retries),
            {
                "synthesize": "synthesize",
                "generate": "generate",
                "finalize_error": "finalize_error",
            },
        )
        g.add_edge("synthesize", END)
        g.add_edge("finalize_error", END)
        return g.compile()

    # -- public API ---------------------------------------------------------

    def run(self, question: str, *, session_id: Optional[str] = None) -> dict:
        """
        Execute the full pipeline for a question and return the final state.

        Returns a dict with at least: ``insight``, ``status``, ``sql``,
        ``result``, ``validation``, ``attempts``, and ``history``.
        """
        if get_kill_switch().refuse_if_engaged("sql_pipeline"):
            return {
                "question": question,
                "status": "failed",
                "insight": (
                    "Kill switch engaged. Pipeline stopped before the next model call."
                ),
                "history": ["kill_switch: sql_pipeline"],
                "attempts": 0,
                "cache_hit": False,
            }

        blocked, reason = is_prompt_injection_attempt(question)
        if blocked:
            return {
                "question": question,
                "status": "failed",
                "insight": f"Question rejected: {reason}",
                "history": ["input_guard: blocked"],
                "attempts": 0,
                "cache_hit": False,
            }

        initial: SQLPipelineState = {
            "question": question,
            "schema_text": self.schema_text,
            "attempts": 0,
            "max_retries": self.max_retries,
            "cache_hit": False,
            "history": [],
            "status": "pending",
        }
        run_config = build_sql_run_config(question, session_id=session_id)
        try:
            with bind_run_epoch():
                final_state = self.graph.invoke(initial, config=run_config)
        except Exception as exc:
            halted = find_kill_switch(exc)
            if halted is None:
                raise
            return {
                "question": question,
                "status": "failed",
                "insight": (
                    "Kill switch engaged. Pipeline stopped before the next model call."
                ),
                "history": [f"kill_switch: {halted.surface}"],
                "attempts": 0,
                "cache_hit": False,
            }
        sql = final_state.get("sql")
        if sql:
            final_state = dict(final_state)
            final_state["_sql_fingerprint"] = sql_fingerprint(sql)
        return dict(final_state)
