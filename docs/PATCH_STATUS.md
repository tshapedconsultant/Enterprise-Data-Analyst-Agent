# Patch status (security & architecture)

Verification checklist against the security audit. **Implemented** = in codebase with tests unless noted.

| # | Patch | Status | Location |
| --- | --- | --- | --- |
| 1.1 | AST SQL validation (SELECT-only, no DDL/DML) | ✅ | `sql_agent/safety.py` |
| 1.1 | Table/column allowlist | ✅ | `sql_agent/schema.py` + validator |
| 1.1 | Block UNION by default | ✅ | `SQL_ALLOW_SET_OPERATIONS=false` |
| 1.1 | Block metadata tables | ✅ | `SQL_BLOCKED_TABLE_PATTERNS` |
| 1.1 | No raw SQL in user questions | ✅ | `utils/security_guard.py` |
| 1.2 | Read-only at engine (`mode=ro`, `query_only`) | ✅ | `sql_agent/executor.py` |
| 1.2 | Pre-execution re-validation | ✅ | `executor.execute()` + registry |
| 1.3 | Trace/query redaction | ✅ | `sanitize_for_trace`, `build_*_run_config` |
| 1.3 | SQL fingerprint in traces (not full SQL) | ✅ | `sql_fingerprint()` |
| 1.4 | Prompt-injection guard on API + pipeline | ✅ | `api/routes.py`, `pipeline.run()` |
| 1.5 | Schema minimization for generator | ✅ | `to_llm_format(tables=plan.tables)` |
| 2.3 | Explicit pipeline (plan→gen→validate→exec→synth) | ✅ | `sql_agent/pipeline.py` |
| 2.3 | Bounded retry loop | ✅ | `MAX_SQL_RETRIES` |
| — | LangSmith governance on SQL pipeline | ✅ | `build_sql_run_config()` |
| — | `/analyze-sql` single route (no duplicate) | ✅ | `api/routes.py` |
| — | Evaluation datasets / feedback loops | ⏳ | Documented as future (README) |

## Production (operator responsibility)

- Synapse/Azure: **SELECT-only** DB principal, RLS, column masking
- Do not expose `execute_query(sql)` MCP tools to end users
- LangSmith retention policy for PII in production

See [SECURITY.md](SECURITY.md) for full threat model.
