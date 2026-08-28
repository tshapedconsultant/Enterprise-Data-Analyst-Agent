"""
Demo warehouse: a self-contained, read-only SQLite analytics database.

The repository ships no real database, so this module builds a small but
realistic star-style sales schema on first use. It exists purely so the SQL
safety, validation, and execution layers operate against *real* SQL rather than
mocks - in production the :class:`~sql_agent.schema.SchemaRegistry` would be
populated by introspecting the customer's actual warehouse instead.

Schema (foreign keys in parentheses):

    regions(region_id PK, region_name, country)
    customers(customer_id PK, customer_name, segment, region_id (->regions))
    products(product_id PK, product_name, category, unit_cost)
    orders(order_id PK, customer_id (->customers), order_date, status)
    order_items(order_item_id PK, order_id (->orders),
                product_id (->products), quantity, unit_price, discount)
"""

from __future__ import annotations

import os
import sqlite3
from typing import List

from sql_agent.config import DEFAULT_DB_PATH
from sql_agent.schema import Column, ForeignKey, SchemaRegistry, Table

_DDL = """
CREATE TABLE regions (
    region_id   INTEGER PRIMARY KEY,
    region_name TEXT NOT NULL,
    country     TEXT NOT NULL
);

CREATE TABLE customers (
    customer_id   INTEGER PRIMARY KEY,
    customer_name TEXT NOT NULL,
    segment       TEXT NOT NULL,
    region_id     INTEGER NOT NULL REFERENCES regions(region_id)
);

CREATE TABLE products (
    product_id   INTEGER PRIMARY KEY,
    product_name TEXT NOT NULL,
    category     TEXT NOT NULL,
    unit_cost    REAL NOT NULL
);

CREATE TABLE orders (
    order_id    INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date  TEXT NOT NULL,
    status      TEXT NOT NULL
);

CREATE TABLE order_items (
    order_item_id INTEGER PRIMARY KEY,
    order_id      INTEGER NOT NULL REFERENCES orders(order_id),
    product_id    INTEGER NOT NULL REFERENCES products(product_id),
    quantity      INTEGER NOT NULL,
    unit_price    REAL NOT NULL,
    discount      REAL NOT NULL DEFAULT 0
);
"""

_REGIONS = [
    (1, "North America", "USA"),
    (2, "EMEA", "Germany"),
    (3, "APAC", "Singapore"),
    (4, "LATAM", "Brazil"),
]

_CUSTOMERS = [
    (1, "Acme Corp", "Enterprise", 1),
    (2, "Globex", "Enterprise", 2),
    (3, "Initech", "SMB", 1),
    (4, "Umbrella", "SMB", 3),
    (5, "Soylent", "Mid-Market", 4),
    (6, "Hooli", "Enterprise", 3),
]

_PRODUCTS = [
    (1, "Analytics Suite", "Software", 120.0),
    (2, "Data Connector", "Software", 40.0),
    (3, "Support Plan", "Services", 200.0),
    (4, "Training Pack", "Services", 80.0),
]

_ORDERS = [
    (1, 1, "2025-01-15", "completed"),
    (2, 1, "2025-02-20", "completed"),
    (3, 2, "2025-01-30", "completed"),
    (4, 3, "2025-03-05", "completed"),
    (5, 4, "2025-02-11", "cancelled"),
    (6, 5, "2025-03-22", "completed"),
    (7, 6, "2025-04-02", "completed"),
    (8, 2, "2025-04-18", "pending"),
]

# (order_item_id, order_id, product_id, quantity, unit_price, discount)
_ORDER_ITEMS = [
    (1, 1, 1, 5, 200.0, 0.10),
    (2, 1, 2, 10, 60.0, 0.0),
    (3, 2, 3, 2, 300.0, 0.0),
    (4, 3, 1, 8, 200.0, 0.05),
    (5, 4, 4, 4, 120.0, 0.0),
    (6, 5, 2, 3, 60.0, 0.0),
    (7, 6, 1, 6, 200.0, 0.15),
    (8, 7, 3, 1, 300.0, 0.0),
    (9, 7, 4, 5, 120.0, 0.10),
    (10, 8, 2, 12, 60.0, 0.0),
]


def build_demo_database(db_path: str = DEFAULT_DB_PATH, *, force: bool = False) -> str:
    """
    Create and seed the demo SQLite warehouse if it does not already exist.

    Args:
        db_path: Filesystem path for the SQLite file.
        force: When True, rebuild even if the file already exists.

    Returns:
        The path to the database file.
    """
    if os.path.exists(db_path) and not force:
        return db_path
    if os.path.exists(db_path) and force:
        os.remove(db_path)

    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_DDL)
        conn.executemany("INSERT INTO regions VALUES (?, ?, ?)", _REGIONS)
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?)", _CUSTOMERS)
        conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?)", _PRODUCTS)
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", _ORDERS)
        conn.executemany(
            "INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?)", _ORDER_ITEMS
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def get_demo_schema_registry() -> SchemaRegistry:
    """Return the :class:`SchemaRegistry` describing the demo warehouse."""
    tables: List[Table] = [
        Table(
            name="regions",
            description="Sales regions",
            primary_key=["region_id"],
            columns=[
                Column("region_id", "INTEGER", nullable=False, description="Region id"),
                Column("region_name", "TEXT", nullable=False),
                Column("country", "TEXT", nullable=False),
            ],
        ),
        Table(
            name="customers",
            description="Registered customer accounts",
            primary_key=["customer_id"],
            foreign_keys=[ForeignKey("region_id", "regions", "region_id")],
            columns=[
                Column("customer_id", "INTEGER", nullable=False),
                Column("customer_name", "TEXT", nullable=False),
                Column("segment", "TEXT", nullable=False,
                       description="Enterprise / Mid-Market / SMB"),
                Column("region_id", "INTEGER", nullable=False),
            ],
        ),
        Table(
            name="products",
            description="Catalogue of sellable products",
            primary_key=["product_id"],
            columns=[
                Column("product_id", "INTEGER", nullable=False),
                Column("product_name", "TEXT", nullable=False),
                Column("category", "TEXT", nullable=False),
                Column("unit_cost", "REAL", nullable=False,
                       description="Internal cost per unit"),
            ],
        ),
        Table(
            name="orders",
            description="Customer orders (header)",
            primary_key=["order_id"],
            foreign_keys=[ForeignKey("customer_id", "customers", "customer_id")],
            columns=[
                Column("order_id", "INTEGER", nullable=False),
                Column("customer_id", "INTEGER", nullable=False),
                Column("order_date", "TEXT", nullable=False, description="ISO date"),
                Column("status", "TEXT", nullable=False,
                       description="completed / pending / cancelled"),
            ],
        ),
        Table(
            name="order_items",
            description="Line items per order; revenue = quantity*unit_price*(1-discount)",
            primary_key=["order_item_id"],
            foreign_keys=[
                ForeignKey("order_id", "orders", "order_id"),
                ForeignKey("product_id", "products", "product_id"),
            ],
            columns=[
                Column("order_item_id", "INTEGER", nullable=False),
                Column("order_id", "INTEGER", nullable=False),
                Column("product_id", "INTEGER", nullable=False),
                Column("quantity", "INTEGER", nullable=False),
                Column("unit_price", "REAL", nullable=False,
                       description="Price charged per unit"),
                Column("discount", "REAL", nullable=False,
                       description="Fractional discount 0-1"),
            ],
        ),
    ]
    return SchemaRegistry(tables)
