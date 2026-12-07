"""Tests for the read-only query executor (sql_agent.executor)."""

import os
import tempfile

import pytest

from sql_agent.database import build_demo_database, get_demo_schema_registry
from sql_agent.executor import QueryExecutionError, ReadOnlyQueryExecutor


@pytest.fixture(scope="module")
def db_path():
    path = os.path.join(tempfile.gettempdir(), "warehouse_test.db")
    build_demo_database(path, force=True)
    yield path
    if os.path.exists(path):
        os.remove(path)


@pytest.fixture
def executor(db_path):
    return ReadOnlyQueryExecutor(db_path, default_limit=1000, max_limit=10000)


def test_basic_select(executor):
    result = executor.execute("SELECT region_name FROM regions ORDER BY region_id")
    assert "region_name" in result.columns
    assert result.row_count == 4


def test_join_aggregation(executor):
    sql = (
        "SELECT r.region_name, "
        "SUM(oi.quantity*oi.unit_price*(1-oi.discount)) AS revenue "
        "FROM order_items oi "
        "JOIN orders o ON o.order_id = oi.order_id "
        "JOIN customers c ON c.customer_id = o.customer_id "
        "JOIN regions r ON r.region_id = c.region_id "
        "WHERE o.status = 'completed' "
        "GROUP BY r.region_name ORDER BY revenue DESC"
    )
    result = executor.execute(sql)
    assert result.row_count == 4
    # North America should be the top region in the seeded data.
    assert result.rows[0][0] == "North America"


def test_limit_injected_when_missing(executor):
    sql, effective = executor.enforce_limit("SELECT * FROM customers")
    assert "LIMIT 1000" in sql
    assert effective == 1000


def test_limit_clamped_to_max(executor):
    _, effective = executor.enforce_limit("SELECT * FROM customers LIMIT 999999")
    assert effective == 10000


def test_reparse_failure_keeps_the_statement_and_the_default_limit(executor, monkeypatch):
    def _boom(*args, **kwargs):
        raise ValueError("unparseable")

    monkeypatch.setattr("sql_agent.executor.sqlglot.parse_one", _boom)
    sql = "SELECT region_name FROM regions"
    rewritten, effective = executor.enforce_limit(sql)
    assert rewritten == sql
    assert effective == 1000


def test_pre_validation_blocks_invalid_sql(db_path):
    reg = get_demo_schema_registry()
    ex = ReadOnlyQueryExecutor(db_path, registry=reg)
    with pytest.raises(QueryExecutionError, match="Pre-execution validation failed"):
        ex.execute("SELECT bogus_col FROM regions")


def test_writes_blocked_by_engine(executor):
    with pytest.raises(QueryExecutionError):
        executor.execute("UPDATE customers SET segment = 'x'")


def test_bad_column_raises(executor):
    with pytest.raises(QueryExecutionError):
        executor.execute("SELECT does_not_exist FROM customers")


def test_to_records(executor):
    result = executor.execute("SELECT region_id, region_name FROM regions LIMIT 2")
    records = result.to_records()
    assert isinstance(records, list)
    assert set(records[0].keys()) == {"region_id", "region_name"}
