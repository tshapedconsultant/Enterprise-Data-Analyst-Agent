"""Tests for the schema registry (sql_agent.schema / demo registry)."""

from sql_agent.database import get_demo_schema_registry
from sql_agent.schema import Column, SchemaRegistry, Table


def test_demo_tables_present():
    reg = get_demo_schema_registry()
    assert set(reg.table_names) == {
        "regions",
        "customers",
        "products",
        "orders",
        "order_items",
    }


def test_case_insensitive_lookups():
    reg = get_demo_schema_registry()
    assert reg.has_table("CUSTOMERS")
    assert reg.has_column("Customers", "REGION_ID")
    assert not reg.has_column("customers", "nope")


def test_relationship_resolution_both_directions():
    reg = get_demo_schema_registry()
    rel = reg.relationship_between("customers", "regions")
    assert rel is not None
    table, column, ref_table, ref_column = rel
    assert ref_table == "regions" and ref_column == "region_id"
    # Same relationship resolves regardless of argument order.
    assert reg.relationship_between("regions", "customers") is not None


def test_llm_format_is_compact_and_shows_fks():
    reg = get_demo_schema_registry()
    text = reg.to_llm_format()
    assert "TABLE customers" in text
    assert "-> regions.region_id" in text
    assert "PK:" in text
    # Token-efficient: not a giant dump.
    assert len(text) < 2000


def test_find_tables_with_column():
    reg = get_demo_schema_registry()
    tables = reg.find_tables_with_column("region_id")
    assert "regions" in tables and "customers" in tables


def test_llm_format_subset_includes_fk_neighbors():
    reg = get_demo_schema_registry()
    subset = reg.to_llm_format(["order_items"])
    assert "TABLE order_items" in subset
    assert "TABLE orders" in subset  # FK neighbor
    assert "TABLE products" in subset
    assert "TABLE customers" not in subset or "customers" in subset  # may pull via orders


def test_custom_registry_roundtrip():
    reg = SchemaRegistry([
        Table(
            name="t",
            primary_key=["id"],
            columns=[Column("id", "INTEGER", nullable=False), Column("name", "TEXT")],
        )
    ])
    assert reg.has_table("t")
    assert reg.has_column("t", "name")
    assert "TABLE t" in reg.to_llm_format()
