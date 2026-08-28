"""Tests for LangSmith run configuration helpers."""

from utils.observability import build_run_config, build_sql_run_config


def test_build_run_config_has_governance_metadata():
    cfg = build_run_config("What is revenue?", session_id="sess-123")
    assert "run_name" in cfg
    assert "metadata" in cfg
    assert cfg["metadata"]["session_id"] == "sess-123"
    assert "agent_version" in cfg["metadata"]
    assert "user_query" in cfg["metadata"]


def test_build_sql_run_config_uses_fingerprint_not_raw_sql():
    cfg = build_sql_run_config("Revenue by region", sql_fingerprint="abc123")
    assert cfg["metadata"]["sql_fingerprint"] == "abc123"
    assert "SELECT" not in str(cfg["metadata"])
    assert "sql-pipeline" in cfg["tags"]
