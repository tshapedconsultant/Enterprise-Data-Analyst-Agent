"""
Configuration for the SQL analytics multi-agent pipeline.

All values are overridable via environment variables so the same code runs
unchanged across local, CI, and production environments. These settings govern
the safety, execution, retry, and caching behaviour of the pipeline - they are
intentionally conservative by default (read-only, bounded, capped).
"""

import os
from typing import Final

# ---------------------------------------------------------------------------
# Execution limits (defence in depth - enforced by the executor and validator)
# ---------------------------------------------------------------------------

# Default row cap injected when a query has no explicit LIMIT. Prevents a
# single query from streaming an unbounded result set out of the warehouse.
SQL_DEFAULT_LIMIT: Final[int] = int(os.getenv("SQL_DEFAULT_LIMIT", "1000"))

# Hard ceiling on any LIMIT. A query asking for more than this is clamped.
SQL_MAX_LIMIT: Final[int] = int(os.getenv("SQL_MAX_LIMIT", "10000"))

# Wall-clock timeout (seconds) for a single query. The executor interrupts the
# underlying connection if a statement runs longer than this.
SQL_TIMEOUT_SECONDS: Final[float] = float(os.getenv("SQL_TIMEOUT_SECONDS", "10"))

# ---------------------------------------------------------------------------
# Retry / error-correction loop
# ---------------------------------------------------------------------------

# Maximum number of times a failed (invalid or erroring) SQL statement is sent
# back to the generator with the error + schema context. 2 retries => at most
# 3 generation attempts total.
MAX_SQL_RETRIES: Final[int] = int(os.getenv("MAX_SQL_RETRIES", "2"))

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

# Path to the demo SQLite warehouse. Built on first use if missing.
DEFAULT_DB_PATH: Final[str] = os.getenv(
    "SQL_AGENT_DB_PATH",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "examples", "warehouse.db"),
)

# SQL dialect used for parsing/validation (sqlglot dialect name).
SQL_DIALECT: Final[str] = os.getenv("SQL_DIALECT", "sqlite")

# ---------------------------------------------------------------------------
# Caching
# ---------------------------------------------------------------------------

# Cache backend: "memory" (default, in-process) or "redis".
CACHE_BACKEND: Final[str] = os.getenv("SQL_CACHE_BACKEND", "memory").strip().lower()

# Time-to-live (seconds) for cached question->SQL and schema entries.
CACHE_TTL_SECONDS: Final[int] = int(os.getenv("SQL_CACHE_TTL_SECONDS", "3600"))

# Redis connection URL (only used when CACHE_BACKEND == "redis").
REDIS_URL: Final[str] = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# ---------------------------------------------------------------------------
# SQL safety policy (AST validator)
# ---------------------------------------------------------------------------

# When false (default), UNION/INTERSECT/EXCEPT are blocked to prevent
# prompt-to-SQL injection paths such as ``SELECT 1 UNION SELECT secret...``.
SQL_ALLOW_SET_OPERATIONS: Final[bool] = os.getenv(
    "SQL_ALLOW_SET_OPERATIONS", ""
).strip().lower() in {"true", "1", "yes"}

# Physical tables matching these prefixes/names are always blocked (metadata
# exfiltration: sqlite_master, information_schema, sys.*, etc.).
SQL_BLOCKED_TABLE_PATTERNS: Final[tuple[str, ...]] = tuple(
    p.strip().lower()
    for p in os.getenv(
        "SQL_BLOCKED_TABLE_PATTERNS",
        "sqlite_master,sqlite_temp_master,information_schema,pg_catalog,"
        "mysql.,performance_schema,sys.,msdb.,master.,tempdb.",
    ).split(",")
    if p.strip()
)
