<div align="center">

# 🧠 Enterprise Data Analyst Agent

### Turn plain-English business questions into autonomous, multi-step AI analysis.

A production-minded **multi-agent system** where three specialized AI agents — a **Supervisor**, a **Data Analyst**, and a **Business Strategist** — collaborate to analyze data and deliver prioritized, actionable recommendations.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB.svg?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688.svg?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/Agentic_AI-LangGraph-FF6F00.svg)
![OpenAI](https://img.shields.io/badge/LLM-GPT--4o-412991.svg?logo=openai&logoColor=white)
![Tests](https://img.shields.io/badge/tests-112_passing-2EA043.svg)
![License](https://img.shields.io/badge/license-GPL--3.0-blue.svg)

</div>

---

## Table of Contents

- [Why this project](#-why-this-project)
- [How it works](#-how-it-works)
- [Demo](#️-demo)
- [Architecture](#-architecture)
- [Production observability](#-production-observability)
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
- **Tool use with a hardened sandbox** — analysis code is statically validated with an *allowlist* before it runs.
- **Structured, schema-validated outputs** — routing decisions and strategy recommendations are Pydantic models, not free-form text that has to be regex-parsed.
- **Real engineering rigor** — 112 passing tests, graceful error handling, streaming API, and an honest [compliance gap analysis](#-compliance-gdpr--eu-ai-act--nis2) for GDPR, the EU AI Act, and NIS2.

---

## 🎬 How it works

Ask one question in plain English; three agents collaborate to answer it.

> **User query:** *"Analyze Q1 revenue trends and propose strategies."*

```text
1. Supervisor receives the query
   └─ Decides: "Needs data analysis first"  →  routes to Data Analyst

2. Data Analyst runs analysis
   └─ Calls execute_python_analysis (sandboxed)
   └─ Returns: "ANALYSIS: Q1 Revenue = $2.3M, Q2 = $2.8M (+21.7%)"

3. Supervisor sees analysis is complete
   └─ Decides: "Now needs strategy"  →  routes to Business Strategist

4. Business Strategist turns insight into action
   └─ Produces 3 prioritized actions (rated 1–10) + a summary

5. Supervisor sees analysis + strategy are done  →  FINISH
```

**Result:** the user receives both the quantitative analysis *and* prioritized, data-grounded business recommendations — from a single sentence.

---

## 🖼️ Demo

### Web interface — initial state

![Web Interface Initial State](docs/web-interface-initial.png)

A clean, modern interface: enter a business question (e.g. *"Analyze revenue trends for Q1 and Q2"*) and hit **Analyze**. Example chips help you get started.

### Web interface — results display

![Web Interface Results](docs/web-interface-results.png)

Results stream in real time as the agents work. The Data Analyst's findings and the Business Strategist's recommendations are rendered as prioritized cards with 1–10 impact ratings.

---

## 🏗 Architecture

A LangGraph state machine. The **Supervisor** is the entry point and the only router; workers always return to it, and it decides whether to continue or `FINISH`.

```mermaid
flowchart TD
    A([User Query]) --> S[Supervisor<br/>routing agent]
    S -->|needs analysis| DA[Data Analyst<br/>execute_python_analysis]
    S -->|needs strategy| BS[Business Strategist<br/>3 rated actions]
    S -->|complete| END([FINISH])
    DA --> S
    BS --> S

    style S fill:#FF6F00,color:#fff
    style DA fill:#003366,color:#fff
    style BS fill:#00CC66,color:#fff
    style END fill:#4F4F4F,color:#fff
```

### The three agents

| Agent | Role | What it does |
| --- | --- | --- |
| **Supervisor** | Orchestrator | Reads the conversation and decides the next step via **structured output** (`Data_Analyst`, `Business_Strategist`, or `FINISH`). Includes loop-detection and hard iteration limits. |
| **Data Analyst** | Analyst | Always calls the `execute_python_analysis` tool, preserves the `ANALYSIS:` prefix, and surfaces structured `DATA:` for downstream use. |
| **Business Strategist** | Strategist | Consumes the analysis and emits a **schema-validated** set of exactly 3 actions, each with a 1–10 priority rating and rationale, plus a summary. |

### How control flow stays safe

- **Hard iteration cap** (`max_iterations`) prevents runaway loops.
- **Completion detection** — once both `ANALYSIS:` and `STRATEGY:` exist, the workflow finishes.
- **Repetition guard** — if the same worker is routed to repeatedly without producing output, the supervisor forces `FINISH`.
- **Overwrite message channel** — every node returns the full conversation, and the state channel uses overwrite semantics (no reducer), so message history accumulates exactly once per step.

### Tech stack

| Layer | Technology |
| --- | --- |
| Orchestration | [LangGraph](https://github.com/langchain-ai/langgraph) (`StateGraph`) |
| LLM framework | [LangChain](https://www.langchain.com/) + structured outputs |
| Model | OpenAI **GPT-4o** (configurable) |
| API | [FastAPI](https://fastapi.tiangolo.com/) with NDJSON streaming |
| Data | pandas + openpyxl (mock Excel workbook with 5 sheets) |
| Validation | Pydantic v2 |
| Tests | pytest (112 tests) |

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

> This is professional **baseline** observability. Evaluation datasets and feedback loops are supported by LangSmith and documented as future enhancements rather than implemented here.

---

## 🚀 Quick start

### Prerequisites

- Python **3.10+**
- An **OpenAI API key**

### Installation

```bash
# 1. Clone
git clone https://github.com/tshapedconsultant/Enterprise-Data-Analyst-Agent.git
cd Enterprise-Data-Analyst-Agent

# 2. Create & activate a virtual environment
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure your API key
cp .env.example .env              # then edit .env and set OPENAI_API_KEY
#   or export it directly:
export OPENAI_API_KEY="sk-..."    # Windows: $env:OPENAI_API_KEY="sk-..."

# 5. Run the server
python main.py
```

Then open **http://127.0.0.1:8000** in your browser. The server validates that `OPENAI_API_KEY` is set and exits with a helpful message if it isn't.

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
| `LLM_TEMPERATURE` | `0.0` | Deterministic outputs |

---

## 🛡️ Security

User-supplied analysis code is statically validated (AST parsing) **before** execution. The sandbox uses an **allowlist** strategy rather than a denylist — unknown constructs fail closed instead of slipping through.

- **Import allowlist** — only vetted modules (`pandas`, `numpy`, `math`, `statistics`, ...) can be imported. Anything else (e.g. `importlib`, `ctypes`, `pickle`, `socket`) is rejected by default. A denylist would silently allow whatever was forgotten.
- **Targeted dunder blocking** — only the specific double-underscore attributes used for sandbox escapes (`__class__`, `__globals__`, `__subclasses__`, `__bases__`, ...) are blocked. Legitimate code such as `df.__len__()` or `if __name__ == "__main__"` is no longer over-blocked.
- **Dangerous builtins blocked** — `eval`, `exec`, `compile`, `open`, `__import__`, `getattr`, etc. are rejected regardless of imports.
- **Input validation** — all API inputs are validated by Pydantic models (length limits, ranges).
- **Secrets hygiene** — API keys come only from environment variables; `.env` is git-ignored.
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
pytest tests/test_security.py -v        # sandbox allowlist & dunder rules
pytest tests/test_workflow.py           # LangGraph orchestration
pytest tests/test_api.py                # FastAPI endpoints
```

Current status: **112 passing**. The security suite alone covers allowlisted vs. unknown imports, benign vs. dangerous dunders, dangerous builtins, and reason reporting.

---

## 📁 Project structure

```text
Enterprise-Data-Analyst-Agent/
├── agents/                     # Agent implementations
│   ├── supervisor.py           # Supervisor routing agent (structured output)
│   └── worker.py               # WorkerAgent base + Data_Analyst & Business_Strategist
├── api/
│   └── routes.py               # FastAPI endpoints: /run (stream), /health, /
├── config/
│   └── settings.py             # Settings + security allowlists (env-driven)
├── core/
│   └── state.py                # AgentState (TypedDict) + state utilities
├── tools/
│   ├── analysis_tools.py       # execute_python_analysis (+ Excel) & chart config
│   └── security.py             # AST allowlist sandbox (check_code_safety)
├── utils/
│   ├── logging_config.py       # Structured logging
│   ├── observability.py        # LangSmith run config: tags + governance metadata
│   └── query_validator.py      # Absurd / ambiguous query detection
├── workflow/
│   └── team.py                 # EnterpriseDataTeam — the LangGraph workflow
├── examples/
│   ├── example_usage.py
│   └── mock_business_data.xlsx # 5 sheets: Revenue, Sales, ROI, Regional, Summary
├── static/                     # Web UI (index.html, app.js, style.css)
├── tests/                      # 112 tests
├── docs/                       # Screenshots used in this README
│   └── screenshots/observability/  # LangSmith dashboard captures
├── main.py                     # Entry point (validates keys, runs uvicorn)
├── requirements.txt
└── README.md
```

---

## 🧩 Extending the system

**Add a new agent**

1. Create a worker class in `agents/worker.py` that extends `WorkerAgent`.
2. Add its name to `VALID_AGENTS` in `config/settings.py`.
3. Teach the supervisor to route to it (`agents/supervisor.py`).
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

More of my work on applied, responsible, and production-minded AI — explore the full set on my [GitHub profile](https://github.com/tshapedconsultant).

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

## 📄 License

Copyright © 2024-2026 **Andrés Lage** ([tshapedconsultant](https://github.com/tshapedconsultant)).

Released under the **GNU General Public License v3.0 (GPL-3.0)** — see [LICENSE](LICENSE). You may use, modify, and distribute this software under the terms of the GPL-3.0, which requires that derivative works also be released under the same license.

---

> **Note:** This is a demonstration system. For production use, add real sandboxed execution, database persistence, authentication, rate limiting, audit logging, and the compliance controls listed above.
