# Agent instructions — Enterprise Data Analyst Agent

This file describes the `main` branch. `.cursor/rules/00-project-guardrails.mdc` only points here.

A local checkout may sit on `improve/sandbox-sql-ui` with uncommitted work. Do not treat that work as released behavior until it is on `main`.

## Purpose and architecture

Multi-agent demo. A supervisor, a data analyst, and a business strategist collaborate on a bundled workbook. A second pipeline turns a question into a read-only SQL query against a demo SQLite warehouse. LangGraph runs the graphs. Routing is the deterministic decision engine in `core/decision_engine.py` and `sql_agent/decision_engine.py`. The LLM does not choose the next node.

Defense in depth, in order:

1. `utils/security_guard.py` screens the user text.
2. `tools/security.py` allowlists the Python AST before any generated analysis code runs. That is not an operating-system sandbox.
3. `sql_agent/safety.py` rejects SQL that is not read-only, not in schema, or a cartesian product. `sql_agent/executor.py` enforces read-only execution, `LIMIT`, and a timeout.

This is not a multi-tenant production service. The README's closing note still asks for authentication, rate limiting, and audit logging before production use. Do not delete that note unless those controls exist on `main`.

## Layout and entry points

| Path | Role |
| --- | --- |
| `main.py` | Process entry. Refuses to start the server when `OPENAI_API_KEY` is missing. |
| `api/routes.py` | FastAPI app (`from api import app`). |
| `workflow/team.py` | LangGraph team. Tests pass a mock LLM. |
| `agents/` | Supervisor and workers. |
| `sql_agent/` | Plan, generate, validate, execute, synthesize. |
| `examples/run_sql_pipeline.py` | CLI for one SQL question. It calls a model when you run it. CI must not. |
| `tests/` | pytest. Providers are mocked. |
| `.github/workflows/ci.yml` | Python 3.11 and 3.12 on push and pull request to `main`. |

## Commands

```bash
python -m venv .venv
pip install -r requirements.txt
python -m pytest tests/ -q --tb=short
```

Set `OPENAI_API_KEY` only in an untracked `.env` copied from `.env.example`. CI sets `OPENAI_API_KEY=ci-placeholder-not-a-credential` and `LANGCHAIN_TRACING_V2=false`. That placeholder must not be used to call OpenAI.

Server, when you have a real key locally:

```bash
python main.py
```

## Design rules

- Inspect the decision engine and its tests before changing a route edge.
- Do not let an LLM return the name of the next node and then dispatch on that string. Edges stay in code.
- A new tool or prompt needs a test that fixes the allowed and rejected cases.
- Do not weaken `sql_agent/safety.py` or the Python AST allowlist to make a demo query pass.
- Do not ignore `tests/test_workflow.py`. It uses `mock_llm`.
- Do not add a live provider call to CI.

## Security, privacy, and secrets

- Never commit `.env`, API keys, or LangSmith tokens.
- The workbook and SQLite file in the repo are demo data. Do not add personal or customer extracts.
- Logs must keep using `utils/security_guard.py` redaction. Do not print raw queries that failed the injection screen.
- Generated Python runs only after the AST allowlist. Do not add `exec` of an unparsed string.
- SQL execution stays on the read-only executor.

## Evaluation harness

Before finishing a change that touches SQL safety, the input guard, or the Python AST allowlist, run both:

```bash
python -m pytest tests/ -q --tb=short
python evals/run_evals.py
```

Do not weaken `sql_agent/safety.py` or the AST allowlist with a prompt-only workaround. Do not commit secrets. Do not write a score in the README that `python evals/run_evals.py` did not print.

## Validation before accepting generated code

1. `python -m pytest tests/ -q --tb=short` passes with tracing off and no live provider.
2. `python evals/run_evals.py` exits 0 when a guardrail changes.
3. A routing change updates `tests/test_decision_engine.py`.
4. A SQL safety change updates `tests/test_sql_safety.py` or `tests/test_sql_executor.py`.
5. README claims match `main`. Do not document authentication or rate limits until those modules are on this branch.

## Known limits

- AST allowlist is not a container or a seccomp sandbox.
- Redis is optional for the SQL cache. The cache falls back to memory when `REDIS_URL` is unset.
- The kill switch defaults to process memory. `KILL_SWITCH_BACKEND=redis` shares it and fails closed when that store is unreachable. A run captures one epoch at the start. Each later model call checks that epoch before the provider and after the response. Engage increments the stored epoch; release does not roll it back. In-flight SQL is interrupted when it observes a newer epoch. Redis release is a Lua compare-and-delete of the owner token; a failed script does not delete the key. HTTP release is two-token operational recovery, not Dual-Key Controlled Recovery. Python cancel is cooperative. An LLM call already sent is not aborted. The audit log is append-only. `audit_high_water` detects a shortened list. A full-state rewrite can change that counter too. There is no hash chain.
- CI covers 3.11 and 3.12. The README badge may still say 3.10+.
- No production identity, tenancy, or audit sink on `main`.
