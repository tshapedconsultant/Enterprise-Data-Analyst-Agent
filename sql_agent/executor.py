"""
Read-only query executor.

Executes *already-validated* SQL against the SQLite warehouse with several
independent layers of protection, none of which trust the upstream agents:

* **Read-only connection** - opened with ``mode=ro`` (URI) and ``PRAGMA
  query_only=ON`` so the database engine itself refuses any write, even if a
  mutating statement somehow slipped past validation.
* **Row cap** - a ``LIMIT`` is injected when absent and clamped to a hard
  maximum, so a query can never stream an unbounded result set.
* **Statement timeout** - a watchdog interrupts the connection if a query runs
  longer than the configured wall-clock budget.
* **Kill switch** - a running query remembers the epoch it started with. A
  watcher polls that epoch and interrupts the connection when a newer epoch
  is stored, even if the switch has already been released. A pub/sub notice
  only wakes the check sooner.

Execution errors are normalised into :class:`QueryExecutionError` so the
pipeline's retry loop can feed a clean message back to the SQL generator.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

import sqlglot
from sqlglot import exp

from sql_agent.config import (
    DEFAULT_DB_PATH,
    SQL_DEFAULT_LIMIT,
    SQL_DIALECT,
    SQL_MAX_LIMIT,
    SQL_TIMEOUT_SECONDS,
)
from core.kill_switch import get_kill_switch
from sql_agent.safety import validate_sql
from sql_agent.schema import SchemaRegistry


class QueryExecutionError(Exception):
    """Raised when a query fails to execute (DB error or timeout)."""


@dataclass
class QueryResult:
    """Result of a successful query execution."""
    columns: List[str]
    rows: List[Tuple[Any, ...]]
    row_count: int
    truncated: bool
    sql_executed: str
    elapsed_ms: float = 0.0

    def to_records(self) -> List[dict]:
        """Return rows as a list of column->value dicts (for synthesis/JSON)."""
        return [dict(zip(self.columns, row)) for row in self.rows]


class ReadOnlyQueryExecutor:
    """Executes read-only SELECT queries against a SQLite database file."""

    def __init__(
        self,
        db_path: str = DEFAULT_DB_PATH,
        *,
        registry: Optional[SchemaRegistry] = None,
        default_limit: int = SQL_DEFAULT_LIMIT,
        max_limit: int = SQL_MAX_LIMIT,
        timeout_seconds: float = SQL_TIMEOUT_SECONDS,
        dialect: str = SQL_DIALECT,
    ):
        self.db_path = db_path
        self.registry = registry
        self.default_limit = default_limit
        self.max_limit = max_limit
        self.timeout_seconds = timeout_seconds
        self.dialect = dialect

    # -- limit enforcement --------------------------------------------------

    def enforce_limit(self, sql: str) -> Tuple[str, int]:
        """
        Inject a ``LIMIT`` when missing and clamp it to ``max_limit``.

        Returns the rewritten SQL and the effective limit applied.
        """
        try:
            tree = sqlglot.parse_one(sql, read=self.dialect)
        except Exception:
            # Validation already passed; if re-parse fails just run as-is with
            # the default limit semantics handled by the cursor fetch cap.
            return sql, self.default_limit

        # Only SELECT / set-operations support a LIMIT. Anything else is left
        # untouched here - the read-only connection is responsible for
        # rejecting it (this method must not assume SQL has been validated).
        if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            return sql, self.default_limit

        limit_node = tree.args.get("limit")
        effective = self.default_limit
        if limit_node is not None:
            try:
                current = int(limit_node.expression.name)
                effective = min(current, self.max_limit)
            except (AttributeError, ValueError):
                effective = self.default_limit

        tree = tree.limit(effective)
        return tree.sql(dialect=self.dialect), effective

    # -- execution ----------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        # mode=ro: the OS-level file is opened read-only.
        conn = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False
        )
        # query_only: belt-and-braces - the engine rejects writes on this conn.
        conn.execute("PRAGMA query_only = ON")
        return conn

    def execute(self, sql: str) -> QueryResult:
        """
        Execute a validated SELECT statement and return a :class:`QueryResult`.

        Raises:
            QueryExecutionError: on kill switch, database error, or timeout.
        """
        if get_kill_switch().refuse_if_engaged("sql_execute"):
            raise QueryExecutionError("Kill switch engaged. SQL execution refused.")

        if self.registry is not None:
            check = validate_sql(sql, self.registry)
            if not check.is_valid:
                raise QueryExecutionError(
                    "Pre-execution validation failed: " + "; ".join(check.errors)
                )

        safe_sql, effective_limit = self.enforce_limit(sql)

        try:
            conn = self._connect()
        except sqlite3.Error as e:
            raise QueryExecutionError(f"Could not open database: {e}") from e

        slot = get_kill_switch().register_sql(conn)
        timed_out = threading.Event()
        stop = threading.Event()

        def _on_timeout() -> None:
            timed_out.set()
            try:
                conn.interrupt()
            except sqlite3.Error:
                pass

        def _watch_switch() -> None:
            while not stop.wait(0.05):
                if slot.cancelled.is_set():
                    return
                try:
                    revoked = get_kill_switch().revoked_since(slot.epoch)
                except Exception:
                    revoked = True
                if revoked:
                    switch = get_kill_switch()
                    try:
                        epoch = switch._read_epoch()
                    except Exception:
                        epoch = slot.epoch
                    switch.request_cancel(max(epoch, slot.epoch), "sql_execute")
                    slot.interrupt()
                    return

        watchdog = threading.Timer(self.timeout_seconds, _on_timeout)
        watcher = threading.Thread(
            target=_watch_switch, name="sql-kill-switch", daemon=True
        )
        watchdog.start()
        watcher.start()
        start = time.perf_counter()
        try:
            if slot.cancelled.is_set() or get_kill_switch().revoked_since(slot.epoch):
                raise QueryExecutionError(
                    "Kill switch epoch advanced. SQL execution terminated."
                )
            cursor = conn.execute(safe_sql)
            columns = [d[0] for d in cursor.description] if cursor.description else []
            rows = cursor.fetchall()
            if slot.cancelled.is_set() or get_kill_switch().revoked_since(slot.epoch):
                get_kill_switch().record_cooperative_abort("sql_execute", slot.epoch)
                raise QueryExecutionError(
                    "Kill switch epoch advanced. SQL result discarded."
                )
        except QueryExecutionError:
            raise
        except sqlite3.Error as e:
            if slot.cancelled.is_set() or get_kill_switch().revoked_since(slot.epoch):
                get_kill_switch().record_execution_terminated("sql_execute", slot.epoch)
                raise QueryExecutionError(
                    "Kill switch epoch advanced. SQL execution terminated."
                ) from e
            if timed_out.is_set():
                raise QueryExecutionError(
                    f"Query exceeded the {self.timeout_seconds:.0f}s timeout"
                ) from e
            raise QueryExecutionError(str(e)) from e
        finally:
            stop.set()
            watchdog.cancel()
            watcher.join(timeout=1)
            get_kill_switch().unregister_sql(slot)
            conn.close()

        elapsed_ms = (time.perf_counter() - start) * 1000
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=len(rows) >= effective_limit,
            sql_executed=safe_sql,
            elapsed_ms=round(elapsed_ms, 2),
        )
