"""
Enterprise SQL analytics multi-agent subsystem.

A production-style pipeline that converts a natural-language question into a
safe, schema-validated, read-only SQL query and a grounded business insight:

    Planner -> SQL Generator -> SQL Validator -> Query Executor -> Synthesizer

The deterministic safety/schema/execution/cache layers are importable without
LangChain/LangGraph installed; the LLM-driven pipeline is imported lazily via
``get_pipeline()`` so those heavier dependencies are only required when the
pipeline is actually run.
"""

from sql_agent.cache import get_cache, make_question_key
from sql_agent.database import build_demo_database, get_demo_schema_registry
from sql_agent.executor import QueryExecutionError, QueryResult, ReadOnlyQueryExecutor
from sql_agent.safety import SQLValidationResult, validate_sql
from sql_agent.schema import Column, ForeignKey, SchemaRegistry, Table

__all__ = [
    "validate_sql",
    "SQLValidationResult",
    "ReadOnlyQueryExecutor",
    "QueryResult",
    "QueryExecutionError",
    "SchemaRegistry",
    "Table",
    "Column",
    "ForeignKey",
    "build_demo_database",
    "get_demo_schema_registry",
    "get_cache",
    "make_question_key",
    "get_pipeline",
    "SQLAnalyticsPipeline",
]


def get_pipeline(**kwargs):
    """Lazily construct and return a :class:`SQLAnalyticsPipeline`.

    Importing here (rather than at module top level) keeps the deterministic
    layers usable in environments without langgraph/langchain installed.
    """
    from sql_agent.pipeline import SQLAnalyticsPipeline

    return SQLAnalyticsPipeline(**kwargs)


def __getattr__(name: str):
    # PEP 562 lazy attribute: expose SQLAnalyticsPipeline without importing
    # langgraph at package import time.
    if name == "SQLAnalyticsPipeline":
        from sql_agent.pipeline import SQLAnalyticsPipeline

        return SQLAnalyticsPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
