"""
Observability helpers for LangSmith tracing.

This module builds the LangSmith run configuration (run name, tags, and
governance metadata) that is attached to every workflow execution. It is
purely additive: when LangSmith tracing is disabled the configuration is still
produced and simply ignored by LangChain, so agent behaviour is unchanged.

Tracing itself is auto-instrumented by LangChain/LangGraph whenever the
``LANGCHAIN_TRACING_V2`` environment variable is ``true`` - this module only
enriches the resulting traces so they are filterable and audit-friendly in the
LangSmith dashboard.
"""

import os
import uuid
from datetime import datetime, timezone
from typing import Optional

from config import AGENT_VERSION
from utils.security_guard import sanitize_for_trace

# Maximum number of characters of the user query persisted as metadata. The
# query is truncated for privacy/minimisation so traces never store an
# unbounded amount of (potentially sensitive) user-supplied text.
QUERY_METADATA_MAX_CHARS = 200

# Tags applied to the whole run so it can be filtered in the LangSmith
# dashboard. Workflow-level tags identify the system; agent tags mirror the
# graph nodes so individual agent steps remain filterable.
WORKFLOW_TAGS = ["enterprise-data-analyst", "multi-agent-workflow"]
AGENT_TAGS = ["supervisor", "data_analyst", "business_strategist"]

SQL_PIPELINE_TAGS = [
    "enterprise-data-analyst",
    "sql-pipeline",
    "planner",
    "sql_generator",
    "sql_validator",
    "query_executor",
    "synthesizer",
]


def tracing_enabled() -> bool:
    """Return True when LangSmith tracing is enabled via the environment."""
    return os.getenv("LANGCHAIN_TRACING_V2", "").strip().lower() in {
        "true",
        "1",
        "yes",
    }


def build_run_config(query: str, session_id: Optional[str] = None) -> dict:
    """
    Build the LangSmith run configuration for a workflow execution.

    The returned dict is passed straight to ``graph.stream(state, config=...)``.
    It gives every run a distinguishable name, filterable tags, and structured
    governance metadata (truncated query, session id, agent version, timestamp)
    that supports auditability of multi-agent decisions.

    Args:
        query: The user query driving the workflow.
        session_id: Optional caller-supplied session identifier. A UUID is
            generated when not provided so every run is uniquely traceable.

    Returns:
        A RunnableConfig-compatible dict with ``run_name``, ``tags``, and
        ``metadata`` keys.
    """
    session_id = session_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    return {
        "run_name": f"data-analysis-{now.strftime('%Y%m%dT%H%M%SZ')}-{session_id[:8]}",
        "tags": [*WORKFLOW_TAGS, *AGENT_TAGS],
        "metadata": {
            "user_query": sanitize_for_trace(query, max_chars=QUERY_METADATA_MAX_CHARS),
            "session_id": session_id,
            "agent_version": AGENT_VERSION,
            "timestamp": now.isoformat(),
        },
    }


def build_sql_run_config(
    question: str,
    session_id: Optional[str] = None,
    *,
    sql_fingerprint: Optional[str] = None,
) -> dict:
    """
    LangSmith run config for the SQL analytics pipeline (governance-aligned).

    Stores a sanitized question and an optional SQL fingerprint — never the
    full generated SQL — in trace metadata.
    """
    session_id = session_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    metadata = {
        "user_query": sanitize_for_trace(question, max_chars=QUERY_METADATA_MAX_CHARS),
        "session_id": session_id,
        "agent_version": AGENT_VERSION,
        "timestamp": now.isoformat(),
        "pipeline": "sql_analytics",
    }
    if sql_fingerprint:
        metadata["sql_fingerprint"] = sql_fingerprint

    return {
        "run_name": f"sql-analytics-{now.strftime('%Y%m%dT%H%M%SZ')}-{session_id[:8]}",
        "tags": SQL_PIPELINE_TAGS,
        "metadata": metadata,
        "recursion_limit": 25,
    }
