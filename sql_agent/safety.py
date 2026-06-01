"""
SQL safety and schema validation (AST-based, via sqlglot).

This is the critical gate that runs **before** any SQL touches the database. It
parses the statement into an abstract syntax tree and enforces, in order:

1. **Parseability & single statement** - reject malformed SQL and stacked
   queries (``...; DROP TABLE...``).
2. **Read-only** - only ``SELECT`` / set-operations / CTE-wrapped selects are
   permitted. Any ``INSERT / UPDATE / DELETE / DROP / ALTER / CREATE / TRUNCATE``
   or raw command (``PRAGMA``, ``ATTACH``, ``VACUUM``, ...) is blocked.
3. **Schema correctness** - every referenced table and qualified column must
   exist in the :class:`~sql_agent.schema.SchemaRegistry`.
4. **Cartesian-explosion risk** - joins without an ``ON`` / ``USING`` condition
   are blocked; explicit ``CROSS JOIN`` is surfaced as a warning.
5. **Missing filters** - a full-table scan with no ``WHERE`` / ``LIMIT`` /
   aggregation is surfaced as a warning (the executor still caps rows).

Errors block execution; warnings are advisory and surfaced for auditability.
The module has no LLM dependency and is fully unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from sql_agent.config import (
    SQL_ALLOW_SET_OPERATIONS,
    SQL_BLOCKED_TABLE_PATTERNS,
    SQL_DIALECT,
)
from sql_agent.schema import SchemaRegistry

# Expression classes that must never appear anywhere in a read-only query.
# Built defensively with getattr so the set degrades gracefully across sqlglot
# versions that may rename or drop a node type.
_FORBIDDEN_NODE_NAMES = [
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "TruncateTable",
    "Command", "Set", "Use", "Grant", "Merge", "Copy", "Attach", "Pragma",
]
_FORBIDDEN_NODES = tuple(
    getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

# Functions that can read files / escape the sandbox even from a SELECT.
_FORBIDDEN_FUNCTIONS = {
    "load_extension", "readfile", "writefile", "edit", "fts3_tokenizer",
}

# Top-level statement types that are allowed.
_ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_SET_OPS = (exp.Union, exp.Intersect, exp.Except)


def _is_blocked_metadata_table(name: str) -> bool:
    """True when a table name targets system/catalog metadata."""
    lower = name.lower()
    for pattern in SQL_BLOCKED_TABLE_PATTERNS:
        if pattern.endswith("."):
            if lower.startswith(pattern):
                return True
        elif lower == pattern or lower.startswith(pattern + "."):
            return True
    return False


def _is_trivial_condition(cond) -> bool:
    """True when a join condition is missing or always-true (``ON TRUE``/``1=1``).

    sqlglot rewrites a condition-less ``JOIN`` to ``ON TRUE``, so a real join
    predicate must be something other than a constant boolean or an equality of
    two identical literals.
    """
    if cond is None:
        return True
    if isinstance(cond, exp.Boolean):
        return True
    if isinstance(cond, exp.EQ):
        left, right = cond.left, cond.right
        if isinstance(left, exp.Literal) and isinstance(right, exp.Literal):
            return left.name == right.name
    return False


@dataclass
class SQLValidationResult:
    """Outcome of validating a single SQL statement."""
    is_valid: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    statement_type: Optional[str] = None
    tables: List[str] = field(default_factory=list)

    def as_feedback(self) -> str:
        """Compact, model-friendly summary used by the retry loop."""
        parts = []
        if self.errors:
            parts.append("ERRORS: " + "; ".join(self.errors))
        if self.warnings:
            parts.append("WARNINGS: " + "; ".join(self.warnings))
        return " | ".join(parts) if parts else "OK"


def validate_sql(sql: str, registry: SchemaRegistry) -> SQLValidationResult:
    """
    Validate ``sql`` against safety rules and ``registry``.

    Args:
        sql: The SQL statement to validate.
        registry: Schema registry describing the warehouse.

    Returns:
        A :class:`SQLValidationResult`. ``is_valid`` is True only when there are
        no blocking errors (warnings do not block).
    """
    errors: List[str] = []
    warnings: List[str] = []

    # 1. Parse + single-statement check ------------------------------------
    try:
        statements = [s for s in sqlglot.parse(sql, read=SQL_DIALECT) if s is not None]
    except ParseError as e:
        return SQLValidationResult(False, [f"Could not parse SQL: {e}"])
    except Exception as e:  # pragma: no cover - defensive
        return SQLValidationResult(False, [f"Unexpected parse failure: {e}"])

    if not statements:
        return SQLValidationResult(False, ["Empty SQL statement"])
    if len(statements) > 1:
        return SQLValidationResult(
            False, ["Multiple statements are not allowed (possible SQL injection)"]
        )

    tree = statements[0]

    # 2. Read-only enforcement ---------------------------------------------
    for node in tree.walk():
        node = node[0] if isinstance(node, tuple) else node
        if isinstance(node, _FORBIDDEN_NODES):
            kind = type(node).__name__.upper()
            return SQLValidationResult(
                False, [f"Statement type '{kind}' is not allowed (read-only mode)"]
            )

    if not isinstance(tree, _ALLOWED_ROOTS):
        return SQLValidationResult(
            False,
            [f"Only SELECT queries are allowed (got {type(tree).__name__})"],
        )

    if not SQL_ALLOW_SET_OPERATIONS and isinstance(tree, _SET_OPS):
        return SQLValidationResult(
            False,
            [
                "UNION/INTERSECT/EXCEPT are disabled (set SQL_ALLOW_SET_OPERATIONS=true to allow)"
            ],
        )

    # Forbidden function calls (e.g. load_extension)
    for fn in tree.find_all(exp.Anonymous):
        if (fn.name or "").lower() in _FORBIDDEN_FUNCTIONS:
            return SQLValidationResult(
                False, [f"Function '{fn.name}' is not allowed"]
            )

    # 3. Schema validation (allowlist) --------------------------------------
    # CTE aliases are not physical tables; every other Table node must exist
    # in the registry (including tables referenced inside subqueries/CTEs).
    cte_aliases = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}

    alias_to_table: dict[str, str] = {}
    referenced_tables: List[str] = []
    for tbl in tree.find_all(exp.Table):
        name = tbl.name
        if name.lower() in cte_aliases:
            continue
        if _is_blocked_metadata_table(name):
            errors.append(f"Access to metadata table '{name}' is not allowed")
            continue
        if not registry.has_table(name):
            errors.append(f"Unknown table '{name}' (not in schema allowlist)")
            continue
        referenced_tables.append(name)
        alias = (tbl.alias or name).lower()
        alias_to_table[alias] = name

    if not errors:
        select_aliases = {
            a.alias.lower() for a in tree.find_all(exp.Alias) if a.alias
        }
        registry_tables = list(dict.fromkeys(referenced_tables))
        for col in tree.find_all(exp.Column):
            col_name = col.name
            if not col_name or col_name == "*":
                continue
            qualifier = (col.table or "").lower()
            if qualifier:
                if qualifier in cte_aliases:
                    continue
                real = alias_to_table.get(qualifier)
                if real and not registry.has_column(real, col_name):
                    errors.append(
                        f"Column '{col_name}' does not exist on table '{real}'"
                    )
            else:
                if col_name.lower() in select_aliases:
                    continue
                in_some_table = any(
                    registry.has_column(t, col_name) for t in registry_tables
                )
                if registry_tables and not in_some_table:
                    errors.append(
                        f"Unknown column '{col_name}' "
                        f"(not found in {', '.join(registry_tables)})"
                    )

    # 4. Cartesian-explosion risk ------------------------------------------
    # A join with no ON/USING produces a cartesian product. Note: sqlglot
    # normalises a condition-less ``JOIN`` to ``ON TRUE``, so a join condition
    # only counts when it is non-trivial (not ``ON TRUE`` / ``ON 1=1``). An
    # explicit CROSS JOIN is tolerated (warning) only when a WHERE clause exists
    # to constrain the result; everything else is blocked.
    for select in tree.find_all(exp.Select):
        select_has_where = bool(select.args.get("where"))
        for join in select.args.get("joins") or []:
            has_condition = (
                not _is_trivial_condition(join.args.get("on"))
                or bool(join.args.get("using"))
            )
            if has_condition:
                continue
            side = (join.args.get("kind") or join.args.get("side") or "").upper()
            joined = join.this.name if isinstance(join.this, exp.Table) else "subquery"
            if "CROSS" in side and select_has_where:
                warnings.append(
                    f"Explicit CROSS JOIN with '{joined}' - verify this is intended"
                )
            else:
                errors.append(
                    f"Join with '{joined}' has no ON/USING condition "
                    f"(cartesian explosion risk)"
                )

    # 5. Missing-filter heuristic (outer select only) ----------------------
    outer = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if outer is not None:
        has_where = bool(outer.args.get("where"))
        has_group = bool(outer.args.get("group"))
        has_limit = bool(outer.args.get("limit"))
        has_agg = outer.find(exp.AggFunc) is not None
        if referenced_tables and not (has_where or has_group or has_limit or has_agg):
            warnings.append(
                "Query has no WHERE filter, GROUP BY, aggregation, or LIMIT - "
                "it may scan an entire table"
            )

    # De-duplicate while preserving order.
    errors = list(dict.fromkeys(errors))
    warnings = list(dict.fromkeys(warnings))

    return SQLValidationResult(
        is_valid=not errors,
        errors=errors,
        warnings=warnings,
        statement_type=type(tree).__name__.upper(),
        tables=list(dict.fromkeys(referenced_tables)),
    )
