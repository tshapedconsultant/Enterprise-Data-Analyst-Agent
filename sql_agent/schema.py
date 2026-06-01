"""
Structured schema registry.

The registry is the single source of truth about the warehouse structure:
tables, columns (with types), primary keys, and foreign-key relationships. It
serves two consumers:

1. The **SQL validator**, which checks that every table/column referenced by a
   generated query actually exists and that joins follow declared relationships.
2. The **LLM agents**, which receive a *compressed*, token-efficient rendering
   of the schema (``to_llm_format``) rather than a raw ``CREATE TABLE`` dump or
   a full database introspection - this keeps prompts small and deterministic.

The module is pure-Python (no LLM / DB-driver dependency) so it can be unit
tested in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Column:
    """A single column in a table."""
    name: str
    type: str
    nullable: bool = True
    description: str = ""


@dataclass(frozen=True)
class ForeignKey:
    """A foreign-key relationship from a local column to a referenced table."""
    column: str
    ref_table: str
    ref_column: str


@dataclass
class Table:
    """A table definition: columns, primary key, and outbound foreign keys."""
    name: str
    columns: List[Column]
    primary_key: List[str] = field(default_factory=list)
    foreign_keys: List[ForeignKey] = field(default_factory=list)
    description: str = ""

    def column_names(self) -> List[str]:
        return [c.name for c in self.columns]

    def has_column(self, column: str) -> bool:
        return column.lower() in {c.name.lower() for c in self.columns}


class SchemaRegistry:
    """
    In-memory catalogue of tables and their relationships.

    Lookups are case-insensitive because SQL identifiers commonly vary in case.
    """

    def __init__(self, tables: List[Table]):
        self._tables: Dict[str, Table] = {t.name.lower(): t for t in tables}

    # -- lookups ------------------------------------------------------------

    @property
    def table_names(self) -> List[str]:
        return [t.name for t in self._tables.values()]

    def has_table(self, name: str) -> bool:
        return name.lower() in self._tables

    def get_table(self, name: str) -> Optional[Table]:
        return self._tables.get(name.lower())

    def has_column(self, table: str, column: str) -> bool:
        t = self.get_table(table)
        return bool(t and t.has_column(column))

    def find_tables_with_column(self, column: str) -> List[str]:
        """Return the names of all tables that define ``column``.

        Used to resolve unqualified columns when validating multi-table queries.
        """
        return [t.name for t in self._tables.values() if t.has_column(column)]

    def relationship_between(
        self, table_a: str, table_b: str
    ) -> Optional[Tuple[str, str, str, str]]:
        """
        Return a declared FK relationship between two tables, if any.

        Returns a tuple ``(table, column, ref_table, ref_column)`` describing the
        join key in either direction, or ``None`` when the two tables are not
        directly related.
        """
        a, b = self.get_table(table_a), self.get_table(table_b)
        if not a or not b:
            return None
        for fk in a.foreign_keys:
            if fk.ref_table.lower() == b.name.lower():
                return (a.name, fk.column, fk.ref_table, fk.ref_column)
        for fk in b.foreign_keys:
            if fk.ref_table.lower() == a.name.lower():
                return (b.name, fk.column, fk.ref_table, fk.ref_column)
        return None

    # -- rendering ----------------------------------------------------------

    def to_llm_format(self, tables: Optional[List[str]] = None) -> str:
        """
        Render the schema in a compact, token-efficient form for prompts.

        When ``tables`` is provided, only those tables (plus any tables they
        reference via foreign keys) are included. This minimises schema leakage
        and token use while keeping join paths visible.

        Format (one table per block)::

            TABLE customers  -- registered customer accounts
              PK: customer_id
              customer_id INTEGER NOT NULL
              region_id INTEGER  -> regions.region_id
              name TEXT
            ...

        Foreign keys are shown inline as ``-> ref_table.ref_column`` so the model
        can see joinable paths without a separate relationships section.
        """
        allowed = self._resolve_tables_for_prompt(tables) if tables else None

        fk_by_col: Dict[str, Dict[str, ForeignKey]] = {}
        for t in self._tables.values():
            if allowed is not None and t.name.lower() not in allowed:
                continue
            fk_by_col[t.name.lower()] = {fk.column.lower(): fk for fk in t.foreign_keys}

        lines: List[str] = []
        for t in self._tables.values():
            if allowed is not None and t.name.lower() not in allowed:
                continue
            header = f"TABLE {t.name}"
            if t.description:
                header += f"  -- {t.description}"
            lines.append(header)
            if t.primary_key:
                lines.append(f"  PK: {', '.join(t.primary_key)}")
            for col in t.columns:
                marker = "" if col.nullable else " NOT NULL"
                fk = fk_by_col[t.name.lower()].get(col.name.lower())
                ref = f"  -> {fk.ref_table}.{fk.ref_column}" if fk else ""
                lines.append(f"  {col.name} {col.type}{marker}{ref}")
            lines.append("")
        return "\n".join(lines).strip()

    def _resolve_tables_for_prompt(self, tables: List[str]) -> set[str]:
        """Expand requested tables to include FK-related tables needed for joins."""
        names = {t.lower() for t in tables if self.has_table(t)}
        expanded = set(names)
        changed = True
        while changed:
            changed = False
            for tname in list(expanded):
                table = self.get_table(tname)
                if not table:
                    continue
                for fk in table.foreign_keys:
                    ref = fk.ref_table.lower()
                    if ref not in expanded:
                        expanded.add(ref)
                        changed = True
                for other in self._tables.values():
                    for fk in other.foreign_keys:
                        if fk.ref_table.lower() == tname and other.name.lower() not in expanded:
                            expanded.add(other.name.lower())
                            changed = True
        return expanded

    def relationships_summary(self) -> List[str]:
        """Human-readable list of FK relationships (for docs / debugging)."""
        rels: List[str] = []
        for t in self._tables.values():
            for fk in t.foreign_keys:
                rels.append(
                    f"{t.name}.{fk.column} -> {fk.ref_table}.{fk.ref_column}"
                )
        return rels
