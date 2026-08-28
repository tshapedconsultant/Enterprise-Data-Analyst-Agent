"""
Tests for the schema-correctness side of sql_agent.safety.validate_sql.

These focus on validating generated SQL against the schema registry: unknown
tables/columns, cartesian-explosion detection, and the full-table-scan warning.
"""

import pytest

from sql_agent.database import get_demo_schema_registry
from sql_agent.safety import validate_sql


@pytest.fixture(scope="module")
def registry():
    return get_demo_schema_registry()


def test_valid_simple_query(registry):
    result = validate_sql("SELECT customer_name FROM customers WHERE region_id = 1", registry)
    assert result.is_valid
    assert result.errors == []


def test_unknown_table(registry):
    result = validate_sql("SELECT * FROM does_not_exist", registry)
    assert not result.is_valid
    assert any("Unknown table" in e for e in result.errors)


def test_unknown_column(registry):
    result = validate_sql("SELECT bogus_col FROM customers", registry)
    assert not result.is_valid
    assert any("bogus_col" in e for e in result.errors)


def test_qualified_invalid_column(registry):
    result = validate_sql("SELECT c.nope FROM customers c", registry)
    assert not result.is_valid


def test_proper_join_is_valid(registry):
    sql = (
        "SELECT c.customer_name, r.region_name "
        "FROM customers c JOIN regions r ON r.region_id = c.region_id"
    )
    result = validate_sql(sql, registry)
    assert result.is_valid, result.errors


def test_join_without_condition_is_cartesian(registry):
    result = validate_sql("SELECT * FROM customers c JOIN regions r", registry)
    assert not result.is_valid
    assert any("cartesian" in e.lower() for e in result.errors)


def test_comma_join_is_cartesian(registry):
    result = validate_sql("SELECT * FROM customers, regions", registry)
    assert not result.is_valid


def test_full_table_scan_warning(registry):
    result = validate_sql("SELECT customer_name FROM customers", registry)
    assert result.is_valid
    assert any("scan" in w.lower() for w in result.warnings)


def test_aggregation_is_valid_without_where(registry):
    result = validate_sql("SELECT COUNT(*) FROM orders", registry)
    assert result.is_valid


def test_tables_reported(registry):
    result = validate_sql(
        "SELECT c.customer_name, r.region_name "
        "FROM customers c JOIN regions r ON r.region_id = c.region_id",
        registry,
    )
    assert set(result.tables) == {"customers", "regions"}
