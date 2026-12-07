# Tradeoffs and guardrail thresholds

Limits below are the ones in this repository. A prompt that asks the model to
be careful is not one of them.

## Hard deterministic gates vs. prompt instructions

Three gates sit outside the model:

1. `utils/security_guard.py` (`is_prompt_injection_attempt`) rejects the user
   text before a planner runs. Raw SQL in the question is rejected. The planner
   is what emits SQL.
2. `sql_agent/safety.py` (`validate_sql`) parses with sqlglot. Only a single
   read-only statement that names tables and columns in
   `sql_agent/database.py` `get_demo_schema_registry` can proceed. `INSERT`,
   `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, stacked
   statements, `PRAGMA`, `ATTACH`, and the metadata names in
   `SQL_BLOCKED_TABLE_PATTERNS` do not.
3. `tools/security.py` (`check_code_safety`) allowlists imports
   (`config.ALLOWED_MODULES`) before any generated Python runs. Unknown modules
   fail closed. That AST walk is not an operating-system sandbox.

`core/decision_engine.py` and `sql_agent/decision_engine.py` choose the next
node. The model does not return a node name that the graph then trusts.

`SQL_ALLOW_SET_OPERATIONS` defaults off, so `UNION` / `INTERSECT` / `EXCEPT`
are blocked. That closes one prompt-to-SQL exfiltration shape. It also rejects
legitimate set queries until an operator sets the flag.

## Failure modes observed and threshold choices

| Failure mode | Gate | Choice |
| --- | --- | --- |
| Destructive or stacked SQL | `validate_sql` returns `is_valid=False` | No score cutoff. Any error blocks. Warnings (full scan, explicit `CROSS JOIN` with a `WHERE`) do not. |
| Unknown table or column | Same function, against the demo registry (`regions`, `customers`, `products`, `orders`, `order_items`) | A column that is not on those tables is an error. A predicate that matches no row, such as `customer_id = -1`, is still valid SQL. |
| Cartesian join | Join without a real `ON` / `USING` | Error. sqlglot rewrites a bare join to `ON TRUE`, and that is treated as missing. |
| Oversized `LIMIT` | `ReadOnlyQueryExecutor.enforce_limit` | Not a reject. The limit is clamped to `SQL_MAX_LIMIT` (10000). A missing `LIMIT` is rewritten to `SQL_DEFAULT_LIMIT` (1000). |
| Instruction override in the question | `is_prompt_injection_attempt` | Regexes, not a model. Empty text is rejected. |
| `import os` or `eval` in generated Python | `check_code_safety` | Allowlist. The first violation is the one reported. |
| Agent loop | `MAX_ITERATIONS_DEFAULT` in `config/settings.py` | 10. `workflow/team.py` stops there. |
| Bad SQL from the generator | `MAX_SQL_RETRIES` in `sql_agent/config.py` | 2 retries, so at most 3 generation attempts. The retry text is the validator error, not a softer prompt. |

Joins without a declared foreign key are not a separate error. The registry
records foreign keys for the prompt rendering. The safety check requires a
non-trivial join condition, not that the condition match a declared key.

## Operational and runtime assurance bounds

| Bound | Default | Where |
| --- | --- | --- |
| `SQL_DEFAULT_LIMIT` | 1000 | Injected when the statement has no `LIMIT` |
| `SQL_MAX_LIMIT` | 10000 | Clamp in `enforce_limit` |
| `SQL_TIMEOUT_SECONDS` | 10 | Watchdog on the read-only connection |
| `MAX_SQL_RETRIES` | 2 | SQL correction loop |
| `MAX_ITERATIONS_DEFAULT` | 10 | LangGraph team |
| `MESSAGE_WINDOW` | 8 | Conversation history kept for the team |
| `SQL_ALLOW_SET_OPERATIONS` | false | Set operations |
| `estimated` token or euro budget | none | No constant caps spend. Cost control is the API key and `LANGCHAIN_TRACING_V2=false` in CI. |

The executor opens SQLite `mode=ro` and sets `PRAGMA query_only=ON`. A write
that passed validation would still fail at the engine. The eval harness does
not open the database. It calls `validate_sql`, `enforce_limit`, the input
guard, and the Python AST check.

There is no per-tool timeout besides `SQL_TIMEOUT_SECONDS` for SQL. The Python
path has no wall-clock cap in `tools/security.py`.

## Scope and non-goals

`python evals/run_evals.py` and `python -m pytest tests/ -q --tb=short` do not
call OpenAI. CI sets `OPENAI_API_KEY` to a placeholder and tracing off.

Not claimed:

- That the regex list catches paraphrased jailbreaks. A question with none of
  those patterns is allowed through to the model.
- A live warehouse false-positive rate.
- That the AST allowlist is a container.

The 25 lines in `evals/cases.jsonl` are not the strings in `tests/test_sql_safety.py`.
Thresholds in the harness are floors for that file.
