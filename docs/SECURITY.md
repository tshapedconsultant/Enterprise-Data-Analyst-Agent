# Security model

This document maps common audit findings to **what is implemented in this repo** and what remains an **operator responsibility** when connecting to production warehouses (e.g. Azure Synapse).

## Threat model (SQL pipeline)

| Risk | Severity | Mitigation in repo | Production note |
| --- | --- | --- | --- |
| Prompt → SQL injection | High | User questions cannot contain raw SQL (`utils/security_guard.py`). Generated SQL passes **AST validation** (`sql_agent/safety.py`): single statement, SELECT-only, no DDL/DML, blocked metadata tables, optional **no UNION** (default). | Use a DB login with **SELECT-only** grants; never rely on prompts alone. |
| UNION / stacked queries | High | `UNION`/`INTERSECT`/`EXCEPT` blocked by default (`SQL_ALLOW_SET_OPERATIONS=false`). Multiple statements rejected at parse time. | Keep disabled unless a reviewed use case requires set ops. |
| Metadata exfiltration | Medium–High | Blocklist for `information_schema`, `sqlite_master`, `sys.*`, etc. Table/column **allowlist** via `SchemaRegistry`. | Restrict catalog visibility at the warehouse role level. |
| “Read-only” by convention only | High | **Three layers**: (1) sqlglot AST gate, (2) `ReadOnlyQueryExecutor` re-validates before execute, (3) SQLite `mode=ro` + `PRAGMA query_only=ON`. | Map to Synapse **read-only AAD/ SQL user**; no write permissions on production. |
| Secrets in traces/logs | High | LangSmith metadata uses `sanitize_for_trace()` (truncation + API key / connection-string redaction). SQL stored as **fingerprint** in pipeline metadata, not full text in traces. | Disable tracing for prod PII or use LangSmith data retention policies. |
| Prompt injection (NL) | Medium–High | `is_prompt_injection_attempt()` on `/analyze-sql` and at pipeline entry. | Add WAF / rate limits at the gateway. |
| Schema leakage to LLM | Medium | Compressed `to_llm_format()`; after planning, generator receives **subset schema** (planned tables + FK neighbors only). | Column masking / RLS at the database. |
| Retry cost explosion | Medium | `MAX_SQL_RETRIES` (default 2) caps regeneration; statement timeout + row `LIMIT`. | Monitor LangSmith cost and set quotas. |
| Run continues after a halt is cleared | High | `bind_run_epoch()` stores the epoch at the start of the run. Later model calls check that epoch before the provider and after the response. Engage increments it; release does not roll it back. In-flight SQL is interrupted (`execution_terminated`). A Python result is discarded (`cooperative_abort`). A model call already sent is not aborted; the reply is dropped if the epoch moved. | Redis lock release is one Lua compare-and-delete of the owner token. A failed script leaves the lock to expire. The audit log is append-only and is not tamper-evident. |

## Execution pipeline (explicit)

This is **not** “NL → SQL → execute” in one step:

```text
NL question
  → input guard (injection / embedded SQL)
  → cache lookup
  → Planner (structured plan, no SQL)
  → SQL Generator (plan + allowlisted schema only)
  → SQL Validator (AST + schema + join rules)
  → Query Executor (re-validate + LIMIT + timeout + read-only connection)
  → Synthesizer (grounded on result rows only)
```

The kill switch is a separate halt, not a fourth copy of the three checks above. The run keeps the epoch captured when it started, so engage and then release still stop a later model call. Redis releases its lock by comparing the owner token and deleting it in one operation. Sequence numbers are assigned under that lock. `audit_high_water` shows a shortened event list. Rewriting the whole state can also rewrite that counter. There is no hash chain.

## MCP / Azure

This repository is a **FastAPI + LangGraph agent**, not an MCP server. If you wrap it as an MCP tool:

- Do **not** expose a generic `execute_query(sql)` tool to end users.
- Only expose `analyze(question)` that runs the full pipeline above.
- Store service principals and connection strings in a secret manager, never in prompts or traces.

## Configuration

See `.env.example` for `SQL_ALLOW_SET_OPERATIONS`, `SQL_BLOCKED_TABLE_PATTERNS`, `MAX_SQL_RETRIES`, and LangSmith variables.

## Verification

```bash
pytest tests/test_sql_safety.py tests/test_sql_validator.py tests/test_security_guard.py -v
```
