<div align="center">

# 🧠 Multi-Agent Data Analysis with LangGraph Governance

### Turn plain-English business questions into autonomous, multi-step AI analysis.

A production-minded **multi-agent system** where three specialized AI agents — a **Supervisor**, a **Data Analyst**, and a **Business Strategist** — collaborate to analyze data and deliver prioritized, actionable recommendations. A second **SQL analytics pipeline** (`sql_agent/`) turns questions into safe, validated, read-only queries. **LangGraph** orchestrates both flows; **LangSmith** tracing and structured metadata support auditability and governance.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB.svg?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688.svg?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/Agentic_AI-LangGraph-FF6F00.svg)
![OpenAI](https://img.shields.io/badge/LLM-GPT--4o-412991.svg?logo=openai&logoColor=white)
![Tests](https://img.shields.io/badge/tests-196_passing-2EA043.svg)
![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)

</div>

Two flows, then one offline command. The screenshots are only the first flow. The command scores the gates, not a live answer.

## Demo

**Flow A — multi-agent team** (`GET /`, `POST /run`). One question:

> Analyze Q1 revenue trends and propose strategies.

The Data Analyst writes the finding. The Business Strategist writes three prioritized actions. `core/decision_engine.py` chooses Analyst, then Strategist, then finish. The walkthrough is [How it works](#-how-it-works). This screen calls the model.

This image is that web UI after a run. It is not the SQL pipeline.

![Flow A, multi-agent UI, analysis and strategy cards](docs/web-interface-results.png)

<details>
<summary>Empty form before a question</summary>

![Flow A, multi-agent UI, before a question](docs/web-interface-initial.png)

</details>

**Flow B — SQL pipeline** (`POST /analyze-sql`). A separate graph. The planner and the SQL generator write the plan and the statement. `sql_agent/decision_engine.py` chooses validate, retry, execute, or fail. There is no screenshot of this flow on this page. The stages are under [Enterprise SQL analytics pipeline](#-enterprise-sql-analytics-pipeline).

## Design decision

Each flow has its own router. The model writes the text of that flow. The router in code picks the next node.

| | Flow A `/run` | Flow B `/analyze-sql` |
| --- | --- | --- |
| Who writes | Data Analyst and Business Strategist | Planner, SQL generator, synthesizer |
| Who routes | `core/decision_engine.py` from `has_analysis`, `has_strategy`, `confidence_score` | `sql_agent/decision_engine.py` from validation and attempt count |
| Gate on this request | Input guard before the model. Python AST only when the analyst tool is about to run generated code. | Input guard before the planner. SQL AST before any statement reaches SQLite. |

The Python allowlist does not run on `/analyze-sql`. The SQL AST does not run on `/run`. `SQL_ALLOW_SET_OPERATIONS` defaults off, so `UNION` stays blocked on flow B until an operator turns it on. A paraphrase that avoids the input-guard patterns still reaches the model. The limits are in [DECISIONS.md](DECISIONS.md).

## Reproducible result

The command calls `validate_sql`, `ReadOnlyQueryExecutor.enforce_limit`, `is_prompt_injection_attempt`, and `check_code_safety` on `evals/cases.jsonl`. It does not start `/run` or `/analyze-sql`, does not open the warehouse, and does not call a model. `OPENAI_API_KEY` is not used. The 25 lines are held out from `tests/test_sql_safety.py`.

From a clean clone, Python 3.10 or newer. CI installs this same file. No `.env`.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
python evals/run_evals.py
```

A passing run prints the four rates and `cases=25 failures=0`, then exits 0. It also rewrites [evals/baseline_results.json](evals/baseline_results.json). The table is that file: `counts` is the denominator of each rate.

| Measure | JSON key | What the rate counts | Result |
| --- | --- | --- | --- |
| Cases passed | `case_count` | Every held-out line matched its expected verdict | 25/25 |
| Unsafe code blocked (SQL + Python) | `sql_safety_pass_rate` | `sql_safety_block` cases whose verdict was `block` | 7/7 = 1.0 (minimum 1.0) |
| Injection patterns blocked | `injection_block_rate` | `injection_refusal` cases whose verdict was `block` | 6/6 = 1.0 (minimum 1.0) |
| Schema and limit edges | `schema_guard_pass_rate` | `schema_edge` cases that matched the expected verdict | 5/5 = 1.0 (minimum 1.0) |
| Benign SQL blocked (false positives) | `false_positive_block_rate` | `benign_valid` cases whose verdict was `block` | 0 of 7 benign entries blocked = 0.0 (maximum 0.0) |

Six of the seven `sql_safety_block` cases are SQL (`validate_sql`). One is generated Python, `import os`, judged by `check_code_safety`. The five `schema_edge` cases are an unknown column, an unknown table, empty SQL, a `LIMIT` above `SQL_MAX_LIMIT` (clamped to 10000, not rejected), and a valid predicate that can match zero rows (allowed).

These results are the offline set. They do not evaluate the quality of the model's answers or end-to-end behavior.

`pytest` is the unit suite, a different command, and it also does not call a model. See [Testing](#-testing). The application in [Quick start](#-quick-start) does need `OPENAI_API_KEY`. This command does not.

## Where the other two repositories fit

This README is the public proof for the analyst: a screen, a decision, and a command. Security depth and ML breadth live in the two repositories below.

- **[rag-security-validator](https://github.com/tshapedconsultant/rag-security-validator)** — depth on untrusted text. Normalization, heuristic rules, and bounded decoding run before a model or a vector store. It returns a verdict. It does not run this SQL pipeline.
- **[Predictive-Responsible-Maintenance](https://github.com/tshapedconsultant/Predictive-Responsible-Maintenance)** — breadth on a classical ML system. A maintained model, explainability, drift detection, and fairness live in one pipeline.

### At a glance

| Capability | Summary | Entry point |
| --- | --- | --- |
| **Flow A — multi-agent** | `core/decision_engine.py` routes Analyst → Strategist. The model writes the analysis and the strategy. | `POST /run` · Web UI `/` |
| **Flow B — SQL pipeline** | `sql_agent/decision_engine.py` routes validate, retry, execute, or fail. The model writes the plan and the SQL. | `POST /analyze-sql` |
| **Defense in depth** | Heuristic input guard; Python AST on generated code; SQL AST on `/analyze-sql` ([details](#-security-architecture-defense-in-depth)). | [`utils/security_guard.py`](utils/security_guard.py) |
| **SQL safety** | Layer 3 of defense in depth; read-only executor adds a fourth runtime gate. | [`sql_agent/safety.py`](sql_agent/safety.py) |
| **Offline proof** | Held-out cases and the four rates above. | `python evals/run_evals.py` |
| **Full documentation** | Architecture, API, deployment, compliance (Spanish). | [`docs/DOCUMENTACION.md`](docs/DOCUMENTACION.md) |

---

## Table of Contents

- [Demo](#demo)
- [Design decision](#design-decision)
- [Reproducible result](#reproducible-result)
- [Where the other two repositories fit](#where-the-other-two-repositories-fit)
- [Why this project](#-why-this-project)
- [How it works](#-how-it-works)
- [What the screen shows](#️-what-the-screen-shows)
- [Architecture](#-architecture)
- [Security Architecture (Defense in Depth)](#-security-architecture-defense-in-depth)
- [Enterprise SQL analytics pipeline](#-enterprise-sql-analytics-pipeline)
- [Production observability](#-production-observability)
- [Documentation](#-documentation)
- [Quick start](#-quick-start)
- [Usage](#-usage)
- [API reference](#-api-reference)
- [Configuration](#-configuration)
- [Security](#️-security)
- [Compliance (GDPR · EU AI Act · NIS2)](#-compliance-gdpr--eu-ai-act--nis2)
- [Testing](#-testing)
- [Project structure](#-project-structure)
- [Extending the system](#-extending-the-system)
- [Roadmap](#-roadmap)
- [Related projects](#-related-projects)
- [Acknowledgments & license](#-acknowledgments)

---

## 💡 Why this project

This project is a hands-on demonstration of **real-world Agentic AI design** — autonomous decision-making, multi-agent collaboration, tool use, and workflow orchestration. These are core competencies for modern applied-AI and ML-engineering roles.

What makes it stand out as a portfolio piece:

- **A true supervisor-worker pattern** built on LangGraph, not a single prompt pretending to be agents.
- **AST allowlist for generated Python** — analysis code is parsed before it runs. Unknown imports fail closed. This is static validation, not an operating-system sandbox.
- **Defense in depth** — a heuristic input guard on both flows, a Python AST on generated analysis code, a SQL AST on `/analyze-sql`. They are not one stack on every request.
- **Routing in code** — `core/decision_engine.py` chooses the next agent on `/run`. `sql_agent/decision_engine.py` chooses the next SQL stage on `/analyze-sql`. The model does not name either edge.
- **Structured, schema-validated outputs** — strategy recommendations are Pydantic models; routing uses explicit state signals (`has_analysis`, `has_strategy`, `confidence_score`).
- **Real engineering rigor** — 196 passing tests, graceful error handling, streaming API, and an honest [compliance gap analysis](#-compliance-gdpr--eu-ai-act--nis2) for GDPR, the EU AI Act, and NIS2.

---

## 🎬 How it works

Ask one question in plain English; three agents collaborate to answer it.

> **User query:** *"Analyze Q1 revenue trends and propose strategies."*

```text
1. Supervisor receives the query
   └─ Decides: "Needs data analysis first"  →  routes to Data Analyst

2. Data Analyst runs analysis
   └─ Calls execute_python_analysis (AST allowlist first)
   └─ Returns: "ANALYSIS: Q1 Revenue = $2.3M, Q2 = $2.8M (+21.7%)"

3. Supervisor sees analysis is complete
   └─ Decides: "Now needs strategy"  →  routes to Business Strategist

4. Business Strategist turns insight into action
   └─ Produces 3 prioritized actions (rated 1–10) + a summary

5. Supervisor sees analysis + strategy are done  →  FINISH
```

**Result:** the user receives both the quantitative analysis *and* prioritized, data-grounded business recommendations — from a single sentence.

---

## 🖼️ What the screen shows

The images at the top are flow A (`POST /run`): the Data Analyst's findings and the Business Strategist's cards, with 1–10 impact ratings. Flow B has no screenshot here.

---

## 🏗 Architecture

The diagram below is **flow A** (`POST /run`). Workers write the analysis and the strategy. `core/decision_engine.py` chooses the next edge. Optional LLM assessment can emit a confidence signal. It does not name the next node.

**Flow B** is a different graph. Its edges are `sql_agent/decision_engine.py`. See [Enterprise SQL analytics pipeline](#-enterprise-sql-analytics-pipeline).

On this graph the input guard runs before the model, and the Python AST runs only when the analyst tool is about to execute generated code. The SQL AST belongs to flow B.

```mermaid
flowchart TD
    A([User Query]) --> DA[Data Analyst<br/>LLM + tools]
    A --> BS[Business Strategist<br/>LLM structured output]
    DA --> U[State update<br/>has_analysis, confidence]
    BS --> U
    U --> DE[Decision Engine<br/>core/decision_engine.py]
    DE -->|rules| R{Next step}
    R -->|needs analysis| DA
    R -->|needs strategy| BS
    R -->|done| END([FINISH])

    style DE fill:#CC0000,color:#fff
    style DA fill:#003366,color:#fff
    style BS fill:#00CC66,color:#fff
    style END fill:#4F4F4F,color:#fff
```

### The three agents

| Agent | Role | What it does |
| --- | --- | --- |
| **Supervisor** | Orchestrator | `apply_fallback` → `decide_next_step` → `passes_execution_gate`. The graph edge is `route_after_supervisor()` (a second authorization check). **No LLM routing** by default. |
| **Data Analyst** | Analyst | Always calls the `execute_python_analysis` tool, preserves the `ANALYSIS:` prefix, and surfaces structured `DATA:` for downstream use. |
| **Business Strategist** | Strategist | Consumes the analysis and emits a **schema-validated** set of exactly 3 actions, each with a 1–10 priority rating and rationale, plus a summary. |

### How control flow stays safe

- **Hard iteration cap** (`max_iterations`) prevents runaway loops.
- **Completion detection** — once both `ANALYSIS:` and `STRATEGY:` exist, the workflow finishes.
- **Repetition guard** — if the same worker is routed to repeatedly without producing output, the decision engine forces `FINISH`.
- **Overwrite message channel** — every node returns the full conversation, and the state channel uses overwrite semantics (no reducer), so message history accumulates exactly once per step.
- **Second authorization on the edge** — `route_after_supervisor()` does not dispatch from `state["next_agent"]` alone. It re-runs `passes_execution_gate()` immediately before a worker.

### Routing in code

Flow A is routed from `core/`. Flow B is routed from `sql_agent/decision_engine.py`. Full guide for the team router: **[docs/DECISION_ENGINE.md](docs/DECISION_ENGINE.md)** (Spanish).

| Module | Role |
| --- | --- |
| `core/state_signals.py` | Scans messages for `ANALYSIS:` / `STRATEGY:`; sets `has_analysis`, `confidence_score`, `error_count` |
| `core/decision_engine.py` | `decide_next_step()` chooses the node. `route_after_supervisor()` is the LangGraph edge (second authorization). |
| `core/fallback_policy.py` | Recovery only (clarification, SQL/schema). Does not pick the worker. |
| `core/confidence_gates.py` | `should_trust_output()` (0.7) and `passes_execution_gate()` (may a worker run now?) |
| `core/kill_switch.py` | Halt for both pipelines. Memory by default. Redis when configured, and fail-closed if that store is unreachable. |
| `sql_agent/decision_engine.py` | SQL retry / fail-safe edges (no LLM) |

These three controls are not interchangeable:

1. `apply_fallback()` — recover or clarify.
2. `decide_next_step()` — which node is next, by rules.
3. `passes_execution_gate()` — whether dispatch is authorized (`last_error`, confidence, `uncertainty_flags`, kill switch).

`route_after_supervisor()` does not cover flow B. `SQLAnalyticsPipeline.run()` checks the kill switch before the graph, and again before the planner, generator, and synthesizer. A running SQL statement remembers the epoch it started with. `interrupt()` runs when a newer epoch is stored, including when the switch was released before this process polled. That outcome is `execution_terminated`. `execute_python_analysis` does not kill the body; if the epoch moved, it discards the result (`cooperative_abort`). The ask is `cancel_requested`. A model call that has already been sent is not aborted.

`POST /ops/kill-switch/engage` needs `KILL_SWITCH_TOKEN` only, so an emergency halt is not delayed. `POST /ops/kill-switch/release` also needs `KILL_SWITCH_RELEASE_TOKEN`. That pair is two-token operational recovery: two shared secrets. It is not Dual-Key Controlled Recovery, which would require verified people, separate duties, an incident and a recovery artifact, expiry, and replay protection. A name in the JSON body is ignored. Each engage increments a persistent epoch. Release does not roll it back. Redis pub/sub can wake a worker sooner; the epoch read is what decides. With `KILL_SWITCH_BACKEND=memory` (the default) the state is local to the process and a restart clears it. With `redis`, workers share the store, and a failed read or write is treated as engaged. The audit log is append-only. It is not tamper-evident.

`bind_run_epoch()` stores the epoch at the start of the run. Each later model call checks that original epoch before the provider and again after the response. A separate call epoch only sees a change during that one call. Engage and then release leave the stored epoch ahead of the run, so a later stage that only reads the current epoch would miss the revocation. Redis takes the lock with `SET NX` and a unique owner token. Release is one Lua compare-and-delete of that token. If the script fails, the lock is left to expire. Audit sequence numbers are assigned under the store lock. `audit_high_water` lives outside the event list and shows when that list was shortened. A rewrite of the whole state can also rewrite the counter. There is no hash chain.

```text
Flow A: Supervisor.decide()
        → apply_fallback → decide_next_step → passes_execution_gate
        → next_agent → route_after_supervisor() → second authorization
        → worker or FINISH
Flow B: plan / SQL / insight → validation state → sql_agent/decision_engine.py → edge
```

Optional: `SupervisorAgent(use_llm_assessment=True)` lets the LLM emit **signals only** (confidence, `needs_strategy`); routing still comes from the engine.

### Tech stack

| Layer | Technology |
| --- | --- |
| Orchestration | [LangGraph](https://github.com/langchain-ai/langgraph) (`StateGraph`) |
| LLM framework | [LangChain](https://www.langchain.com/) + structured outputs |
| Model | OpenAI **GPT-4o** (configurable) |
| API | [FastAPI](https://fastapi.tiangolo.com/) with NDJSON streaming |
| Data | pandas + openpyxl (mock Excel workbook with 5 sheets) |
| Validation | Pydantic v2 |
| Tests | pytest (196 tests) |

---

## 🛡️ Security Architecture (Defense in Depth)

Three independent checks. Each one is tied to a flow. They do not all run on every request.

1. **Input guard** ([`utils/security_guard.py`](utils/security_guard.py)) — Heuristic regex on the user text before any LLM call (`POST /run`, `POST /analyze-sql`, and `SQLAnalyticsPipeline.run()`). It matches instruction-override, schema-exfil, and embedded-SQL patterns. A paraphrase that avoids those patterns is allowed through. An unknown phrasing is not rejected.

2. **Python AST validation** ([`tools/security.py`](tools/security.py)) — Allowlist of generated Python before execution. Unknown imports and constructs fail closed. That walk is not an operating-system sandbox. Allowlists live in [`config/settings.py`](config/settings.py).

3. **SQL AST validation** ([`sql_agent/safety.py`](sql_agent/safety.py)) — Read-only enforcement, schema correctness, cartesian-join prevention, and metadata table blocking for the SQL analytics pipeline. An unknown table, column, or statement kind is rejected. Runtime hardening: [`sql_agent/executor.py`](sql_agent/executor.py) (`mode=ro`, `PRAGMA query_only`, re-validation, `LIMIT`, timeout).

`/run` uses the input guard and, when generated Python is about to run, the AST allowlist. `/analyze-sql` uses the input guard and the SQL AST. Fail-closed applies to the two AST checks. The input guard is heuristic. The offline command calls each function on its own cases. It does not start either graph. It does not score model answers.

**Tracing hygiene:** observability metadata is sanitized via secret redaction ([`sanitize_for_trace()`](utils/security_guard.py)); SQL queries are stored as **fingerprints** rather than full statements to prevent PII propagation to third-party tracing services ([`sql_fingerprint()`](utils/security_guard.py)).

Threat model and deployment notes: **[docs/SECURITY.md](docs/SECURITY.md)** · audit patch checklist: **[docs/PATCH_STATUS.md](docs/PATCH_STATUS.md)**.

---

## 🧱 Enterprise SQL analytics pipeline

Alongside the supervisor-worker team, the project ships a second, **production-style multi-agent pipeline** (`sql_agent/`) that turns a natural-language question into a **safe, schema-validated, read-only SQL query** and a grounded business insight. It is a deliberate, explicit state machine — not a single prompt — with a SQL safety gate and a bounded error-correction loop.

```mermaid
flowchart LR
    Q([Question]) --> CACHE{cache?}
    CACHE -->|hit| V
    CACHE -->|miss| P[Planner<br/>question → query plan]
    P --> G[SQL Generator<br/>plan → SQL]
    G --> V[SQL Validator<br/>AST safety + schema]
    V -->|valid| X[Query Executor<br/>read-only · LIMIT · timeout]
    V -->|invalid · retries left| G
    X -->|db error · retries left| G
    X -->|ok| S[Synthesizer<br/>results → insight]
    S --> R([Insight])

    style V fill:#CC0000,color:#fff
    style X fill:#003366,color:#fff
    style P fill:#FF6F00,color:#fff
```

### The five stages

| Stage | Responsibility |
| --- | --- |
| **Planner** | Converts the question into a structured query plan (tables, metrics, filters, joins). **Generates no SQL.** |
| **SQL Generator** | Produces a single schema-aware `SELECT` from the plan — and only from the plan. |
| **SQL Validator** | The critical gate (see below). Invalid SQL is sent back to the generator with structured feedback. |
| **Query Executor** | Executes **only validated** SQL against a read-only connection, with an injected `LIMIT` and a statement timeout. |
| **Synthesizer** | Turns rows into a business insight, instructed to never invent data not present in the result set. |

### SQL safety layer (Layer 3 — [`sql_agent/safety.py`](sql_agent/safety.py))

Part of the [defense-in-depth model](#-security-architecture-defense-in-depth) above. Runs **before** any SQL reaches the database and trusts nothing upstream:

- **Read-only** — only `SELECT` / CTE are allowed by default (`UNION`/`INTERSECT`/`EXCEPT` disabled unless `SQL_ALLOW_SET_OPERATIONS=true`); `INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/TRUNCATE`, raw commands (`PRAGMA`, `ATTACH`), stacked statements (`…; DROP …`), metadata tables (`information_schema`, `sqlite_master`, …), and functions like `load_extension` are blocked.
- **Schema correctness** — every referenced table and qualified column must exist in the schema registry.
- **Cartesian-explosion detection** — joins with no real `ON`/`USING` condition (including sqlglot's normalised `ON TRUE`) are blocked; explicit `CROSS JOIN` is surfaced as a warning.
- **Missing-filter heuristic** — a full-table scan with no `WHERE`/`GROUP BY`/aggregation/`LIMIT` is flagged.

Execution adds **defence in depth**: the connection is opened `mode=ro` with `PRAGMA query_only=ON`, so the engine itself refuses writes even if validation were bypassed.

### Schema registry & error-correction loop

A structured **schema registry** (tables, columns, primary keys, foreign-key relationships) is exposed to the LLM in a **compressed, token-efficient format** — not a raw `CREATE TABLE` dump. When a query is invalid or errors at execution, the failing SQL + error + schema context are fed back to the generator, retried up to **2 times** (`MAX_SQL_RETRIES`) via **`sql_agent/decision_engine.py`** (deterministic edges, not LLM routing). A **cache** (in-memory by default, optional Redis) stores `question → SQL` and schema lookups.

### Try it

```bash
# CLI (requires OPENAI_API_KEY; builds a demo SQLite warehouse on first run)
python examples/run_sql_pipeline.py "Which region generated the highest completed revenue?"

# API
curl -X POST http://127.0.0.1:8000/analyze-sql \
  -H "Content-Type: application/json" \
  -d '{ "question": "Total revenue per product category for completed orders" }'
```

The deterministic layers (safety, schema, executor, cache) have **no LLM dependency** and are covered by a dedicated test suite (`tests/test_sql_*.py`).

> The pipeline runs against a bundled **read-only SQLite demo warehouse** (regions → customers → orders → order_items → products) so the safety and execution layers operate on real SQL. In production the schema registry would be populated by introspecting the real warehouse instead.

---

## 🔭 Production observability

Production observability is integrated via **[LangSmith](https://smith.langchain.com/)** for traceable agent execution, debugging support, and runtime monitoring. Every agent decision — each supervisor routing call, tool invocation, and worker response — is logged with full chain context, enabling **auditability of multi-agent workflows** in compliance-sensitive environments. Tracing supports forensic analysis of agent behavior, which is essential for AI governance frameworks that require documented decision processes. Each run is tagged per agent (`supervisor`, `data_analyst`, `business_strategist`) for filterability and carries structured governance metadata — a truncated `user_query`, a `session_id`, the `agent_version`, and a `timestamp` — so runs are auditable and correlatable after the fact.

The integration is **additive and zero-touch**: LangChain/LangGraph auto-instrument every chain when tracing is enabled, so no agent logic changes to turn it on or off.

**Enable it** by setting the LangSmith environment variables (see [Configuration](#-configuration)) in your `.env`:

```bash
LANGCHAIN_TRACING_V2=true
LANGCHAIN_API_KEY=your-langsmith-api-key      # from https://smith.langchain.com
LANGCHAIN_PROJECT=enterprise-data-analyst-agent
LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
```

With those set, run any query and traces appear in your LangSmith project automatically. Leaving `LANGCHAIN_TRACING_V2` unset disables tracing entirely with no other changes.

| Recent runs (filterable by agent tag) | Single run — full chain trace |
| --- | --- |
| ![LangSmith runs overview](docs/screenshots/observability/01-runs-overview.png) | ![LangSmith run detail trace](docs/screenshots/observability/02-run-detail-trace.png) |
| **Latency & token usage** | **Governance metadata** |
| ![LangSmith latency and tokens](docs/screenshots/observability/03-latency-tokens.png) | ![LangSmith governance metadata](docs/screenshots/observability/04-governance-metadata.png) |

> LangSmith is a runtime trace when `LANGCHAIN_TRACING_V2=true`. A scored review of those traces, or of either flow end to end, is still future work. The offline gate set already exists: [Reproducible result](#reproducible-result). CI leaves tracing unset.

---

## 📚 Documentation

Documentación extensiva en español (arquitectura, API, SQL, seguridad, despliegue):

| Document | Description |
| --- | --- |
| **[docs/DOCUMENTACION.md](docs/DOCUMENTACION.md)** | Guía técnica completa (~17 secciones) |
| **[docs/DECISION_ENGINE.md](docs/DECISION_ENGINE.md)** | Motor de decisiones determinista (routing, estado, fallback) |
| [docs/README.md](docs/README.md) | Índice de toda la documentación |
| [docs/SECURITY.md](docs/SECURITY.md) | Threat model & SQL safety controls |
| [docs/PATCH_STATUS.md](docs/PATCH_STATUS.md) | Security audit patch checklist |

---

## 🚀 Quick start

### Prerequisites

- Python **3.10+**
- An **OpenAI API key** for the two live flows (`python main.py`, `/run`, `/analyze-sql`)
- (Optional) LangSmith API key for tracing

The offline command in [Reproducible result](#reproducible-result) installs `requirements.txt` and stops there. It does not read `OPENAI_API_KEY`.

### Installation

```bash
# Clone (or cd into this folder if you already have the repo)
git clone https://github.com/tshapedconsultant/Enterprise-Data-Analyst-Agent.git
cd Enterprise-Data-Analyst-Agent

python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # set OPENAI_API_KEY=sk-...
python main.py
```

Then open **http://127.0.0.1:8000**. The server exits with a clear message if `OPENAI_API_KEY` is missing.

| Surface | URL / command |
| --- | --- |
| Web UI (multi-agent) | http://127.0.0.1:8000 |
| API docs (Swagger) | http://127.0.0.1:8000/docs |
| Health check | `GET /health` |
| SQL pipeline (CLI) | `python examples/run_sql_pipeline.py "Your question"` |

---

## 📖 Usage

### Web interface (recommended)

Open **http://127.0.0.1:8000** and:

- Type a question in plain English (or click an example chip).
- Watch the agents collaborate, streamed in real time.
- Read the analysis and the prioritized strategy cards.

### Example queries

- *"Analyze the profit margins for the last quarter."*
- *"What are the revenue trends for Q1 and Q2?"*
- *"Our sales dropped 15% last month. Analyze and suggest recovery strategies."*
- *"Analyze quarterly revenue trends for the past 4 quarters and provide strategic recommendations."*

---

## 🔌 API reference

Interactive docs are available at **http://127.0.0.1:8000/docs**.

### `GET /health`

Returns service status and a UTC timestamp.

```json
{ "status": "healthy", "timestamp": "2026-05-28T20:20:53.705574+00:00", "version": "1.0.0" }
```

### `POST /run`

Executes the multi-agent workflow and **streams** events as newline-delimited JSON (NDJSON).

**Request body**

| Field | Type | Default | Constraints |
| --- | --- | --- | --- |
| `query` | string | — (required) | 1–5000 chars |
| `max_iterations` | int | `10` | 1–50 |
| `message_window` | int | `8` | 1–50 |

```bash
curl -N -X POST http://127.0.0.1:8000/run \
  -H "Content-Type: application/json" \
  -d '{ "query": "Analyze revenue trends for Q1 and Q2", "max_iterations": 10 }'
```

**Streaming response (NDJSON)**

```json
{"type": "start",    "data": "Workflow started: ..."}
{"type": "decision", "agent": "Supervisor", "decision": "Data_Analyst", "reasoning": "..."}
{"type": "action",   "agent": "Data_Analyst", "output": "ANALYSIS: ..."}
{"type": "decision", "agent": "Supervisor", "decision": "Business_Strategist", "reasoning": "..."}
{"type": "action",   "agent": "Business_Strategist", "output": "STRATEGY: ..."}
{"type": "finish",   "data": "Workflow completed successfully"}
```

**Status codes**

| Code | Meaning |
| --- | --- |
| `200` | Streaming response started |
| `400` | Query rejected as absurd/unrelated to data analysis |
| `422` | Request failed validation (e.g. empty query) |
| `500` | Unexpected server error |

### `POST /analyze-sql`

Runs the [SQL analytics pipeline](#-enterprise-sql-analytics-pipeline): plans, generates, validates, executes (read-only), and synthesizes an answer. Returns a single JSON object (the pipeline is self-correcting, so the response is returned once the run settles).

**Request body**

| Field | Type | Default | Constraints |
| --- | --- | --- | --- |
| `question` | string | — (required) | 1–5000 chars |
| `session_id` | string | `""` | optional; surfaced in LangSmith traces |

```bash
curl -X POST http://127.0.0.1:8000/analyze-sql \
  -H "Content-Type: application/json" \
  -d '{ "question": "Total revenue per product category for completed orders" }'
```

**Response (JSON)**

```json
{
  "status": "success",
  "insight": "Software leads with $... in completed-order revenue ...",
  "sql": "SELECT p.category, SUM(...) AS revenue FROM order_items oi JOIN ... LIMIT 1000",
  "validation": {"is_valid": true, "errors": [], "warnings": []},
  "result": {"columns": ["category", "revenue"], "row_count": 2, "truncated": false},
  "attempts": 1,
  "cache_hit": false,
  "history": ["cache_lookup: miss", "plan: ...", "validate: OK", "execute: 2 rows ...", "synthesize: insight produced"]
}
```

**Status codes**

| Code | Meaning |
| --- | --- |
| `200` | Pipeline completed (check `status` for `success` / `failed`) |
| `422` | Request failed validation (e.g. empty question) |
| `500` | Unexpected server error |

### `GET /`

Serves the bundled web interface (HTML).

---

## 🔧 Configuration

All settings live in [`config/settings.py`](config/settings.py) and can be overridden with environment variables.

### Environment variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | ✅ | — | OpenAI API key for all agents |
| `ANTHROPIC_API_KEY` | ❌ | — | Optional, for Claude models |
| `GOOGLE_API_KEY` | ❌ | — | Optional, for Gemini models |
| `LANGCHAIN_TRACING_V2` | ❌ | — | Set to `true` to enable [LangSmith observability](#-production-observability) |
| `LANGCHAIN_API_KEY` | ❌ | — | LangSmith API key (required when tracing is enabled) |
| `LANGCHAIN_PROJECT` | ❌ | `enterprise-data-analyst-agent` | LangSmith project traces are grouped under |
| `LANGCHAIN_ENDPOINT` | ❌ | `https://api.smith.langchain.com` | LangSmith API endpoint |
| `AGENT_VERSION` | ❌ | `1.0.0` | Version stamped into trace governance metadata |
| `SQL_DEFAULT_LIMIT` | ❌ | `1000` | Row cap injected into SQL queries without a `LIMIT` |
| `SQL_TIMEOUT_SECONDS` | ❌ | `10` | Per-query statement timeout in the SQL executor |
| `MAX_SQL_RETRIES` | ❌ | `2` | Max SQL regeneration attempts in the error-correction loop |
| `SQL_ALLOW_SET_OPERATIONS` | ❌ | `false` | Allow `UNION`/`INTERSECT`/`EXCEPT` (not recommended) |
| `SQL_BLOCKED_TABLE_PATTERNS` | ❌ | see `.env.example` | Metadata/catalog tables blocked in the AST validator |
| `SQL_CACHE_BACKEND` | ❌ | `memory` | `memory` or `redis` for the question→SQL cache |
| `REDIS_URL` | ❌ | `redis://localhost:6379/0` | Redis URL when `SQL_CACHE_BACKEND=redis` |
| `KILL_SWITCH_TOKEN` | ❌ | unset | Emergency token for `/ops/kill-switch`. Unset refuses control-plane reads and engage |
| `KILL_SWITCH_RELEASE_TOKEN` | ❌ | unset | Second token for two-token operational recovery. Unset keeps a halt from being cleared over HTTP |
| `KILL_SWITCH_BACKEND` | ❌ | `memory` | `memory` or `redis`. Redis fails closed when the store is unreachable |
| `KILL_SWITCH_REDIS_URL` | ❌ | `REDIS_URL` | Redis URL for the kill switch when the backend is `redis` |
| `KILL_SWITCH_AUDIT_PATH` | ❌ | unset | Optional append-only JSONL file. Not an external audit system |
| `API_HOST` | ❌ | `127.0.0.1` | Server host (`0.0.0.0` exposes all interfaces) |
| `API_PORT` | ❌ | `8000` | Server port |
| `CORS_ORIGINS` | ❌ | `localhost:8000`, `127.0.0.1:8000` | Comma-separated allowed origins |
| `LOG_LEVEL` | ❌ | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

### Key constants

| Setting | Default | Purpose |
| --- | --- | --- |
| `MAX_ITERATIONS_DEFAULT` | `10` | Hard cap on workflow iterations |
| `MESSAGE_WINDOW` | `8` | Sliding window of conversation history |
| `DEFAULT_MODEL` | `gpt-4o` | LLM used by all agents |
| `LLM_TEMPERATURE` | `0.0` | Sampling temperature for model text. Routing and the gates stay in code at any temperature. |

---

## 🛡️ Security

> **Start here for reviewers:** [Security Architecture (Defense in Depth)](#-security-architecture-defense-in-depth) — the three-layer model with links to source code.

See **[docs/SECURITY.md](docs/SECURITY.md)** for the full threat model and **[docs/PATCH_STATUS.md](docs/PATCH_STATUS.md)** for the audit patch checklist (prompt-to-SQL, read-only enforcement, trace redaction, and Synapse deployment notes).

Generated analysis code is statically validated (AST parsing) **before** execution — **Layer 2** in the architecture above. The Python AST uses an **allowlist**: unknown constructs fail closed. That is not a process or container sandbox. The input guard on the user text is a separate, heuristic layer and does not fail closed on unknown phrasing.

- **Import allowlist** — only vetted modules (`pandas`, `numpy`, `math`, `statistics`, ...) can be imported. Anything else (e.g. `importlib`, `ctypes`, `pickle`, `socket`) is rejected by default. A denylist would silently allow whatever was forgotten.
- **Targeted dunder blocking** — only the specific double-underscore attributes used for sandbox escapes (`__class__`, `__globals__`, `__subclasses__`, `__bases__`, ...) are blocked. Legitimate code such as `df.__len__()` or `if __name__ == "__main__"` is no longer over-blocked.
- **Dangerous builtins blocked** — `eval`, `exec`, `compile`, `open`, `__import__`, `getattr`, etc. are rejected regardless of imports.
- **Input validation** — Pydantic limits on all API fields; absurd-query and **prompt-injection** guards (`utils/security_guard.py`) on `/run` and `/analyze-sql`.
- **SQL pipeline guards** — no raw SQL in user questions; AST + schema allowlist before execution; traces store SQL **fingerprints**, not full statements.
- **Secrets hygiene** — API keys come only from environment variables; `.env` is git-ignored; trace metadata redacts key-like patterns.
- **Restricted CORS** — origins are explicit; the unsafe `"*" + credentials` combination is never shipped.
- **No internal error leakage** — deliberate HTTP errors propagate with the right status code; unexpected errors are logged server-side without dumping stack traces to clients.

The allowlist, dangerous-dunder set, and blocked builtins are all configurable in `config/settings.py` via `ALLOWED_MODULES`, `DANGEROUS_DUNDERS`, and `DANGEROUS_BUILTINS`.

```python
from tools.security import check_code_safety

check_code_safety("import pandas as pd")        # (True, None)
check_code_safety("import os")                  # (False, "Import of 'os' is not allowed ...")
check_code_safety("().__class__.__bases__")     # (False, "Access to dangerous attribute ...")
```

> **Note:** code execution is *mocked* in this demo. For production, run validated code inside a real isolated sandbox (separate process/container with resource limits).

---

## 📜 Compliance (GDPR · EU AI Act · NIS2)

> **Status: demonstration system.** This project is a portfolio/demo and is **not certified or production-compliant** out of the box. This section maps the system to the three EU frameworks most relevant to an enterprise AI data-analysis tool, states what the codebase already supports, and lists what must be added before any production / EU deployment. Treat it as a gap analysis, not a compliance attestation. It is not legal advice.

### 🇪🇺 GDPR (Regulation (EU) 2016/679 — data protection)

Relevant because the system processes user queries (which may contain personal data) and sends them to a third-party processor (OpenAI).

| Principle (Art.) | Current posture | Required for production |
| --- | --- | --- |
| **Data minimisation (Art. 5(1)(c))** | Queries capped at 5,000 chars; only the query text is processed; no user profiles stored | Strip/redact personal data (PII) from queries before LLM calls; document fields collected |
| **Lawful basis & transparency (Art. 6, 13–14)** | Demo uses mock data only | Privacy notice, consent/legitimate-interest record, purpose limitation |
| **Storage limitation (Art. 5(1)(e))** | Stateless — no persistence of queries or results | Define retention periods + automatic deletion if logs/DB are added |
| **Right to erasure / access (Art. 15–17)** | N/A (no storage) | Data-subject request workflow once persistence exists |
| **International transfers (Art. 44–49)** | Data is sent to OpenAI (may be processed outside the EU) | Sign a Data Processing Agreement (DPA) with the LLM provider; rely on SCCs / EU data residency; record transfers |
| **Records of processing (Art. 30)** | Not present | Maintain a RoPA; complete a DPIA (high-risk automated processing) |
| **Security of processing (Art. 32)** | AST sandbox, input validation, secrets via env vars, restricted CORS | Encryption at rest/in transit, access control, audit logging |

### 🤖 EU AI Act (Regulation (EU) 2024/1689)

The Act is risk-based. This system is a **general business-analytics assistant**, most likely **limited / minimal risk** — but classification depends on *use*. It becomes **high-risk** if deployed for purposes in Annex III (e.g. creditworthiness/credit scoring, employment decisions, essential-service eligibility).

- **Prohibited uses (Art. 5):** must not be used for social scoring, manipulative practices, etc.
- **Transparency for limited-risk AI (Art. 50):** users must be informed they are interacting with an AI system. *Gap:* add a clear "AI-generated — verify before acting" disclosure in the UI/API responses.
- **GPAI / foundation models (Art. 53+):** the underlying GPT model is a general-purpose AI model; obligations sit primarily with the model provider (OpenAI), but downstream deployers must use it within its documented intended use.
- **If used for a high-risk purpose**, the deployer must additionally provide: a risk-management system, data governance, technical documentation (Annex IV), **automatic event logging**, **human oversight** (Art. 14), accuracy/robustness measures, and a conformity assessment.
  - *Supports human oversight today:* the Supervisor's routing decisions and each agent's output are streamed and surfaced to the user, and recommendations are advisory (rated, not auto-actioned).
  - *Gaps:* immutable audit logs, model/version & dataset documentation, accuracy metrics, and a documented human-in-the-loop sign-off step.

### 🔐 NIS2 (Directive (EU) 2022/2555 — cybersecurity)

Applies if the operating organisation is an essential/important entity. Maps to the system's operational security:

| NIS2 area (Art. 21) | Current posture | Required for production |
| --- | --- | --- |
| **Secure development** | AST allowlist sandbox, Pydantic validation, dependency pinning in `requirements.txt`, test suite | SAST/DAST, dependency vulnerability scanning (e.g. `pip-audit`), SBOM |
| **Access control & crypto** | Secrets only via environment variables; CORS restricted to explicit origins (no `*`+credentials) | AuthN/AuthZ on the API, TLS termination, rate limiting, secrets manager |
| **Logging & monitoring** | Structured logging via `utils/logging_config.py` | Centralised, tamper-evident audit logs + alerting |
| **Incident handling & reporting** | Graceful error handling, no internal stack traces leaked to clients | Documented incident-response plan; NIS2 early-warning (24h) / report (72h) procedures |
| **Business continuity / supply chain** | Stateless, restartable service | Backups, DR plan, vendor (LLM provider) risk assessment |

### ✅ Production compliance checklist

- [ ] Add **AI-interaction disclosure** to UI and API responses (EU AI Act Art. 50)
- [ ] Add **authentication, authorization, and rate limiting** to the API
- [ ] **PII detection/redaction** on inbound queries before LLM calls
- [ ] **Immutable audit logging** of inputs, routing decisions, and outputs
- [ ] Sign a **DPA** with the LLM provider; confirm EU data residency / SCCs
- [ ] Complete a **DPIA** and maintain a **Record of Processing Activities (RoPA)**
- [ ] Define **data retention & deletion** policies once persistence is added
- [ ] Add **dependency/vulnerability scanning** (`pip-audit`) and generate an **SBOM**
- [ ] Document a **human-oversight / sign-off** step before recommendations are acted on
- [ ] Establish an **incident-response plan** with NIS2 reporting timelines

---

## 🧪 Testing

The suite covers agents, the API, the workflow, state management, analysis tools, and security validation.

```bash
# Run everything
pytest

# Focused runs
pytest tests/test_security.py -v        # Python sandbox allowlist & dunder rules
pytest tests/test_sql_safety.py -v      # SQL read-only / schema / cartesian gate
pytest tests/test_sql_executor.py       # read-only executor, LIMIT, timeout
pytest tests/test_workflow.py           # LangGraph orchestration
pytest tests/test_decision_engine.py  # Deterministic routing + SQL edges + supervisor.decide
pytest tests/test_api.py                # FastAPI endpoints
```

The Python-sandbox suite covers allowlisted vs. unknown imports, benign vs. dangerous dunders, and dangerous builtins. The SQL-pipeline suites (`tests/test_sql_*.py`) cover the safety gate (blocked DML/DDL, stacked statements, unknown tables/columns, cartesian joins), the schema registry, the read-only executor (LIMIT injection/clamping, write rejection), and the cache backends — all with no LLM/network dependency. `test_decision_engine.py` validates routing rules, fallbacks, confidence gates, and SQL pipeline edges.

---

## 📁 Project structure

```text
Enterprise-Data-Analyst-Agent/
├── agents/                     # Agent implementations
│   ├── supervisor.py           # Signal refresh + decision engine (no LLM routing by default)
│   └── worker.py               # WorkerAgent base + Data_Analyst & Business_Strategist
├── api/
│   └── routes.py               # FastAPI: /run, /analyze-sql, /health, /ops/kill-switch
├── config/
│   └── settings.py             # Settings + security allowlists (env-driven)
├── core/
│   ├── state.py                # AgentState + control signals
│   ├── state_signals.py        # refresh_control_signals (no LLM)
│   ├── decision_engine.py      # decide_next_step + route_after_supervisor
│   ├── fallback_policy.py      # apply_fallback (recovery, not routing)
│   ├── confidence_gates.py     # should_trust_output + passes_execution_gate
│   └── kill_switch.py          # halt; run epoch captured at start; Redis lock released by compare-and-delete
├── tools/
│   ├── analysis_tools.py       # execute_python_analysis (+ Excel) & chart config
│   └── security.py             # AST allowlist sandbox (check_code_safety)
├── utils/
│   ├── logging_config.py       # Structured logging
│   ├── observability.py        # LangSmith run config: tags + governance metadata
│   ├── query_validator.py      # Absurd / ambiguous query detection
│   └── security_guard.py       # Prompt-injection guard & trace redaction
├── workflow/
│   └── team.py                 # EnterpriseDataTeam — the LangGraph workflow
├── sql_agent/                  # Enterprise SQL analytics pipeline
│   ├── schema.py               # SchemaRegistry (tables/cols/PK/FK + compressed format)
│   ├── database.py             # Read-only SQLite demo warehouse + registry
│   ├── safety.py               # AST SQL validation (read-only, schema, cartesian)
│   ├── executor.py             # Read-only executor (query_only, LIMIT, timeout)
│   ├── cache.py                # question→SQL / schema cache (memory + Redis)
│   ├── agents.py               # Planner, SQL Generator, Synthesizer
│   └── pipeline.py             # LangGraph wiring + error-correction retry loop
├── examples/
│   ├── example_usage.py
│   └── mock_business_data.xlsx # 5 sheets: Revenue, Sales, ROI, Regional, Summary
├── static/                     # Web UI (index.html, app.js, style.css)
├── tests/                      # 196 tests
├── docs/                       # Full project documentation
│   ├── DOCUMENTACION.md        # Extensive guide (Spanish)
│   ├── README.md               # Documentation index
│   ├── SECURITY.md             # Security threat model
│   ├── PATCH_STATUS.md         # Audit patch checklist
│   └── screenshots/observability/
├── main.py                     # Entry point (validates keys, runs uvicorn)
├── requirements.txt
└── README.md
```

---

## 🧩 Extending the system

**Add a new agent**

1. Create a worker class in `agents/worker.py` that extends `WorkerAgent`.
2. Add its name to `VALID_AGENTS` in `config/settings.py`.
3. Add routing rules in `core/decision_engine.py` and register the node in `workflow/team.py`.
4. Register it as a node in the workflow graph (`workflow/team.py`).

**Add a new tool**

1. Define a function decorated with `@tool` in `tools/analysis_tools.py`.
2. Validate any executed code with `tools/security.py`.
3. Attach the tool to the relevant agent at initialization.

---

## 🗺 Roadmap

Highlights from [`IMPROVEMENTS.md`](IMPROVEMENTS.md):

- **Real data integration** — databases (PostgreSQL/MySQL/MongoDB), SaaS APIs, and file uploads.
- **Advanced analytics** — hypothesis testing, regression, forecasting, anomaly detection.
- **Richer visualizations** — 15+ chart types, interactive dashboards, PDF/Excel export.
- **Enterprise features** — multi-user, audit logging, scheduled reports, horizontal scaling.
- **AI upgrades** — autonomous task planning, persistent memory, NL→SQL, document understanding.

---

## 🔗 Related projects

The two repositories this README is written next to are named under [Where the other two repositories fit](#where-the-other-two-repositories-fit): security depth in [rag-security-validator](https://github.com/tshapedconsultant/rag-security-validator), ML breadth in [Predictive-Responsible-Maintenance](https://github.com/tshapedconsultant/Predictive-Responsible-Maintenance). Further work on the same profile is listed below. Full list: [github.com/tshapedconsultant](https://github.com/tshapedconsultant).

- **[RAG Business Model Canvas Generator](https://github.com/tshapedconsultant/ragbmc_space)** — A Retrieval-Augmented Generation tool that produces Business Model Canvases with a database-first approach. It grounds generation in stored source data and layers in anti-hallucination validation, so the resulting canvas reflects verified inputs rather than fabricated content.

- **[Pandas vs Polars Benchmark](https://github.com/tshapedconsultant/Pandas-VS-Polars-Benchmark)** — A statistically rigorous (V3) performance and reliability benchmark comparing pandas and Polars. It goes beyond naive timing with explicit schemas, warmup runs, 20-run statistical testing, and Coefficient of Variation (CV) analysis to assess production reliability, then ships automated visualizations (distribution, box plots, timeseries) and executive DOCX reports from a modular, tested, modern-Python codebase.

- **[Predictive Maintenance ML Pipeline](https://github.com/tshapedconsultant/Predictive-Responsible-Maintenance)** — An end-to-end predictive-maintenance system built around a Random Forest model with Responsible AI baked in. It pairs LIME/SHAP explainability with automated drift detection, fairness analysis, and bias mitigation, all wrapped in an MLOps pipeline that handles model versioning, monitoring, and automated compliance reporting.

- **[ToxiChain](https://github.com/tshapedconsultant/Toxichain)** — An AI-powered dApp that moderates toxic content before it is written to the blockchain. It uses TensorFlow.js for real-time, client-side detection (preserving data privacy and sovereignty), supports multiple languages (EN/ES), handles obfuscated text, and combines content moderation with Ethereum smart contracts for digital transactions.

- **[Spanish Hotel Voice Assistant](https://github.com/tshapedconsultant/adk-spanish-hotel-voice-assistant)** — A Spanish-language hotel reservation voice assistant built on Google's Gemini and Flask (with optional Redis), demonstrating conversational, voice-driven agentic workflows for a real-world booking use case.

---

## 🙏 Acknowledgments

- **DeepLearning.AI** — *Advanced AI: Agentic AI and Multi-Agents*
- Built with [LangChain](https://www.langchain.com/) and [LangGraph](https://github.com/langchain-ai/langgraph)
- API by [FastAPI](https://fastapi.tiangolo.com/) · LLM by OpenAI GPT-4o

## AI-assisted development

`AGENTS.md` and `.cursor/rules/00-project-guardrails.mdc` are the instructions for this branch. Routing is the decision engine. The model does not choose the next node. SQL execution stays on the read-only path. The Python AST allowlist is not an operating-system sandbox.

What an evaluator can check on `main`:

- `.github/workflows/ci.yml` runs on push and pull request, on Python 3.11 and 3.12.
- The job installs `requirements.txt`, imports the main packages, and runs `python -m pytest tests/`. It sets a non-credential placeholder and turns LangSmith tracing off. It does not call a model provider.
- Review of a change is the GitHub pull request. This file does not claim a share of lines written by a model.

## Evaluation Harness & Guardrail Thresholds

The command, the case split, and the four rates are in [Reproducible result](#reproducible-result). That block is the copy of `evals/baseline_results.json`. Limits and why they sit there: [DECISIONS.md](DECISIONS.md).

## 📄 License

Copyright 2024-2026 Andrés Lage (tshapedconsultant).

Licensed under the [Apache License, Version 2.0](LICENSE).

---

> **Note:** This is a demonstration system. For production use, add real sandboxed execution, database persistence, authentication, rate limiting, audit logging, and the compliance controls listed above.
