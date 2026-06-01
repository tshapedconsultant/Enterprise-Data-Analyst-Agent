"""
Tests for the AST-based SQL safety layer (sql_agent.safety).

These focus on the read-only / anti-injection guarantees: only SELECT-style
statements are allowed, and any DDL/DML, stacked statement, raw command, or
dangerous function is blocked before SQL can reach the database.
"""

import pytest

from sql_agent.database import get_demo_schema_registry
from sql_agent.safety import validate_sql


@pytest.fixture(scope="module")
def registry():
    return get_demo_schema_registry()


SAFE_QUERIES = [
    "SELECT region_name FROM regions",
    "SELECT customer_name FROM customers WHERE region_id = 1",
    "SELECT region_id, COUNT(*) FROM customers GROUP BY region_id",
    "WITH c AS (SELECT * FROM customers) SELECT customer_name FROM c",
]

UNION_QUERIES = [
    "SELECT region_name FROM regions UNION SELECT country FROM regions",
]

UNSAFE_QUERIES = [
    "DROP TABLE customers",
    "DELETE FROM orders",
    "UPDATE customers SET segment = 'x'",
    "INSERT INTO regions VALUES (9, 'X', 'Y')",
    "ALTER TABLE orders ADD COLUMN x TEXT",
    "CREATE TABLE x (a INT)",
    "TRUNCATE TABLE orders",
    "SELECT 1; DROP TABLE customers",          # stacked statement
    "SELECT load_extension('evil.so')",         # forbidden function
    "",                                         # empty
]


@pytest.mark.parametrize("sql", SAFE_QUERIES)
def test_safe_queries_valid(sql, registry):
    result = validate_sql(sql, registry)
    assert result.is_valid, result.errors


@pytest.mark.parametrize("sql", UNSAFE_QUERIES)
def test_unsafe_queries_blocked(sql, registry):
    result = validate_sql(sql, registry)
    assert not result.is_valid
    assert result.errors


@pytest.mark.parametrize("sql", UNION_QUERIES)
def test_union_blocked_by_default(sql, registry):
    result = validate_sql(sql, registry)
    assert not result.is_valid
    assert any("UNION" in e for e in result.errors)


def test_metadata_table_blocked(registry):
    result = validate_sql("SELECT name FROM sqlite_master", registry)
    assert not result.is_valid
    assert any("metadata" in e.lower() for e in result.errors)


def test_case_insensitive_dml_blocked(registry):
    assert not validate_sql("delete from orders", registry).is_valid


def test_comment_terminated_injection_blocked(registry):
    result = validate_sql("SELECT 1 /* x */; DROP TABLE customers", registry)
    assert not result.is_valid
