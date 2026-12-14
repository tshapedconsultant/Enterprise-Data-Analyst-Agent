"""Tests for the read-only query executor (sql_agent.executor)."""

import os
import sqlite3
import tempfile

import pytest

from core.kill_switch import get_kill_switch, reset_kill_switch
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


def test_non_numeric_limit_uses_the_default(executor):
    sql, effective = executor.enforce_limit(
        "SELECT region_name FROM regions LIMIT (SELECT 1)"
    )
    assert effective == 1000
    assert "LIMIT 1000" in sql


def test_database_open_failure_is_a_query_error(db_path):
    executor = ReadOnlyQueryExecutor(db_path)

    def _boom():
        raise sqlite3.OperationalError("unable to open database file")

    executor._connect = _boom
    with pytest.raises(QueryExecutionError, match="Could not open database"):
        executor.execute("SELECT region_name FROM regions")


def test_epoch_advance_before_the_statement_terminates_it(db_path):
    reset_kill_switch()
    executor = ReadOnlyQueryExecutor(db_path)
    real_connect = executor._connect

    def _connect():
        get_kill_switch().engage(principal="emergency", reason="halt")
        return real_connect()

    executor._connect = _connect
    try:
        with pytest.raises(QueryExecutionError, match="execution terminated"):
            executor.execute("SELECT region_name FROM regions")
    finally:
        reset_kill_switch()


def test_result_is_discarded_when_the_epoch_advances_after_fetch(db_path):
    reset_kill_switch()
    executor = ReadOnlyQueryExecutor(db_path)

    class _Cursor:
        def __init__(self, cursor):
            self._cursor = cursor
            self.description = cursor.description

        def fetchall(self):
            rows = self._cursor.fetchall()
            get_kill_switch().engage(principal="emergency", reason="halt")
            get_kill_switch().release(principal="recovery", reason="clear")
            return rows

    class _Conn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql):
            return _Cursor(self._conn.execute(sql))

        def interrupt(self):
            self._conn.interrupt()

        def close(self):
            self._conn.close()

    real_connect = executor._connect
    executor._connect = lambda: _Conn(real_connect())
    try:
        with pytest.raises(QueryExecutionError, match="result discarded"):
            executor.execute("SELECT region_name FROM regions")
    finally:
        reset_kill_switch()


def test_statement_timeout_interrupts_the_connection(db_path):
    executor = ReadOnlyQueryExecutor(db_path, timeout_seconds=0.2)
    sql = (
        "WITH RECURSIVE c(x) AS ("
        "SELECT 1 UNION ALL SELECT x + 1 FROM c LIMIT 8000000"
        ") SELECT SUM(x) FROM c"
    )
    with pytest.raises(QueryExecutionError, match="timeout"):
        executor.execute(sql)
