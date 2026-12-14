# Documentación extensiva

# Multi-Agent Data Analysis with LangGraph Governance

Guía técnica completa del sistema: arquitectura, instalación, operación, seguridad y extensión.

---

## Tabla de contenidos

1. [Visión general](#1-visión-general)
2. [Arquitectura del sistema](#2-arquitectura-del-sistema)
   - [2.2 Arquitectura de seguridad (defensa en profundidad)](#22-arquitectura-de-seguridad-defensa-en-profundidad)
3. [Instalación y puesta en marcha](#3-instalación-y-puesta-en-marcha)
4. [Flujo multiagente (LangGraph)](#4-flujo-multiagente-langgraph)
   - [4.7 Motor de decisiones determinista](#47-motor-de-decisiones-determinista)
5. [Pipeline SQL analítico](#5-pipeline-sql-analítico)
6. [Referencia de API](#6-referencia-de-api)
7. [Interfaz web](#7-interfaz-web)
8. [Seguridad](#8-seguridad)
9. [Observabilidad (LangSmith)](#9-observabilidad-langsmith)
10. [Configuración](#10-configuración)
11. [Datos de demostración](#11-datos-de-demostración)
12. [Pruebas y calidad](#12-pruebas-y-calidad)
13. [Estructura del repositorio](#13-estructura-del-repositorio)
14. [Extensión y personalización](#14-extensión-y-personalización)
15. [Despliegue y producción](#15-despliegue-y-producción)
16. [Cumplimiento normativo](#16-cumplimiento-normativo)
17. [Limitaciones y hoja de ruta](#17-limitaciones-y-hoja-de-ruta)

---

## 1. Visión general

### 1.1 Qué es este proyecto

Es un sistema de **análisis de datos impulsado por IA** que combina dos capacidades complementarias:

| Capacidad | Descripción | Endpoint |
| --- | --- | --- |
| **Equipo multiagente** | Tres agentes (Supervisor, Analista de datos, Estratega de negocio) colaboran para responder preguntas en lenguaje natural usando herramientas de análisis Python en un entorno restringido. | `POST /run` (streaming) |
| **Pipeline SQL empresarial** | Cinco etapas determinísticas + tres agentes LLM convierten una pregunta en SQL seguro, lo ejecutan en modo solo lectura y sintetizan un insight de negocio. | `POST /analyze-sql` |

El nombre del proyecto refleja tres pilares:

- **Multi-Agent**: orquestación supervisor–trabajador con LangGraph.
- **Data Analysis**: análisis cuantitativo y consultas SQL sobre datos estructurados.
- **LangGraph Governance**: trazabilidad LangSmith, metadatos de auditoría y controles de seguridad en el ciclo de vida del agente.
- **Defensa en profundidad**: tres capas independientes documentadas en [§2.2](#22-arquitectura-de-seguridad-defensa-en-profundidad) (input guard → AST Python → AST SQL).

### 1.2 Problema que resuelve

Las organizaciones necesitan que los usuarios de negocio formulen preguntas en lenguaje natural y obtengan:

1. **Análisis cuantitativo** fiable (cifras, tendencias, comparaciones).
2. **Recomendaciones accionables** priorizadas.
3. **Trazabilidad** de decisiones del modelo (governance).
4. **SQL seguro** cuando la fuente de verdad es un almacén relacional.

Un único prompt monolítico no cumple estos requisitos. Este proyecto separa **planificación**, **generación**, **validación**, **ejecución** y **síntesis**, con capas de seguridad que no dependen del comportamiento del LLM.

### 1.3 Stack tecnológico

| Componente | Tecnología |
| --- | --- |
| Orquestación | [LangGraph](https://langchain-ai.github.io/langgraph/) |
| LLM | OpenAI GPT-4o (configurable) |
| API | FastAPI + Uvicorn |
| Validación SQL | [sqlglot](https://github.com/tobymao/sqlglot) (AST) |
| Base de datos demo | SQLite (solo lectura) |
| Observabilidad | LangSmith (opcional) |
| Validación de código | AST Python (allowlist) |
| Tests | pytest (196 casos) |

---

## 2. Arquitectura del sistema

### 2.1 Vista de alto nivel

```text
                    ┌─────────────────────────────────────┐
                    │         FastAPI (api/routes.py)      │
                    │  GET /  GET /health  POST /run       │
                    │              POST /analyze-sql       │
                    └──────────────┬──────────────────────┘
                                   │
           ┌───────────────────────┴────────────────────────┐
           │                                                │
           ▼                                                ▼
┌──────────────────────────┐              ┌──────────────────────────────┐
│   EnterpriseDataTeam     │              │   SQLAnalyticsPipeline       │
│   (workflow/team.py)     │              │   (sql_agent/pipeline.py)    │
│                          │              │                              │
│  Workers (LLM) ──►       │              │  cache → plan → generate →   │
│  decision_engine ──►     │              │  validate → execute → synth  │
│  routing (LangGraph)     │              │  (edges: decision_engine)    │
└────────────┬─────────────┘              └──────────────┬───────────────┘
             │                                           │
             ▼                                           ▼
┌──────────────────────────┐              ┌──────────────────────────────┐
│ tools/analysis_tools.py  │              │ sql_agent/safety.py          │
│ tools/security.py        │              │ sql_agent/executor.py        │
│ examples/mock_*.xlsx     │              │ examples/warehouse.db        │
└──────────────────────────┘              └──────────────────────────────┘
```

### 2.2 Arquitectura de seguridad (defensa en profundidad)

> **Para evaluadores externos:** esta es la pieza que convierte controles técnicos en un diferenciador visible. Versión en inglés en el README: [Security Architecture (Defense in Depth)](../README.md#-security-architecture-defense-in-depth).

El sistema implementa **tres capas independientes** en etapas distintas del flujo:

1. **Input guard** ([`utils/security_guard.py`](../utils/security_guard.py)) — Detecta inyección de prompts, override de instrucciones, exfiltración de esquema y SQL embebido **antes de cualquier llamada LLM**.

2. **Validación AST Python** ([`tools/security.py`](../tools/security.py)) — Allowlist estática del código generado antes de ejecutar; bloquea escapes por dunders y builtins peligrosos.

3. **Validación AST SQL** ([`sql_agent/safety.py`](../sql_agent/safety.py)) — Solo lectura, esquema, joins cartesianos y tablas de metadatos; el ejecutor ([`sql_agent/executor.py`](../sql_agent/executor.py)) refuerza en runtime.

Cada capa **falla cerrado** (allowlist, no denylist incompleta).

El interruptor de parada (`core/kill_switch.py`) es un control aparte, no una cuarta capa de esas tres. La ejecución guarda el epoch del inicio. Cada llamada posterior al modelo lo comprueba antes del proveedor y al volver la respuesta. Activar y luego liberar deja el epoch almacenado por delante del que se capturó al inicio, así que la etapa siguiente no arranca. El SQL en curso se interrumpe. Redis libera el bloqueo con un compare-and-delete del token del dueño. El registro es de solo adición. `audit_high_water` detecta una lista acortada; reescribir todo el estado también puede cambiar ese contador. No hay cadena de hashes.

**Trazas:** redacción de secretos (`sanitize_for_trace`) y SQL como **huella** (`sql_fingerprint`), no texto completo. Modelo de amenazas: [SECURITY.md](SECURITY.md).

### 2.3 Principios de diseño

1. **Separación de responsabilidades**: el Planner no escribe SQL; el validador no llama al LLM.
2. **Defensa en profundidad**: ver [§2.2](#22-arquitectura-de-seguridad-defensa-en-profundidad).
3. **Salida estructurada**: Pydantic para planes, SQL generado; routing determinista en `core/decision_engine.py`.
4. **Additive observability**: LangSmith se activa por variables de entorno sin cambiar la lógica de agentes.
5. **Fail closed**: consultas absurdas, inyección de prompts y SQL inseguro se rechazan antes de ejecutar.

### 2.4 Dos flujos de datos distintos

| Aspecto | Flujo `/run` | Flujo `/analyze-sql` |
| --- | --- | --- |
| Fuente de datos | Excel (`mock_business_data.xlsx`) + respuestas simuladas | SQLite warehouse (`warehouse.db`) |
| Herramienta | `execute_python_analysis` (sandbox AST) | SQL validado |
| Salida | Streaming NDJSON por agente | JSON único con insight + SQL + filas |
| Uso típico | Demo de storytelling multiagente | Demo de analytics SQL gobernado |

---

## 3. Instalación y puesta en marcha

### 3.1 Requisitos

- Python **3.10+**
- Cuenta OpenAI con API key
- (Opcional) Cuenta LangSmith para trazas
- (Opcional) Redis si se usa caché distribuido en el pipeline SQL

### 3.2 Instalación paso a paso

```bash
cd Enterprise-Data-Analyst-Agent

# Entorno virtual
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt

# Configuración
cp .env.example .env
# Editar .env y añadir OPENAI_API_KEY=sk-...
```

### 3.3 Variables mínimas

```ini
OPENAI_API_KEY=sk-tu-clave-aqui
```

### 3.4 Arranque del servidor

```bash
python main.py
```

- **Interfaz web**: http://127.0.0.1:8000  
- **OpenAPI / Swagger**: http://127.0.0.1:8000/docs  
- **Health**: http://127.0.0.1:8000/health  

### 3.5 Scripts de ejemplo

```bash
# Pipeline SQL (CLI)
python examples/run_sql_pipeline.py "Which region generated the highest completed revenue?"

# Verificación de observabilidad LangSmith
python examples/verify_observability.py

# Uso de la API (HTTP)
python examples/example_usage.py --query "Analyze Q1 and Q2 revenue"
```

---

## 4. Flujo multiagente (LangGraph)

### 4.1 Agentes

| Agente | Rol | Salida |
| --- | --- | --- |
| **Supervisor** | Refresca señales de estado y aplica el **motor de decisiones** (reglas, sin routing por LLM por defecto) | `next_agent` + `reasoning` en estado |
| **Data_Analyst** | Ejecuta análisis con herramientas; extrae métricas del Excel/mock | Texto + datos estructurados (`DATA: {...}`) |
| **Business_Strategist** | Convierte el análisis en recomendaciones priorizadas (1–10) | Texto estructurado |

### 4.2 Grafo de control

```text
                    ┌─────────────┐
                    │   START     │
                    └──────┬──────┘
                           ▼
                    ┌─────────────┐
              ┌────►│ Supervisor  │◄────┐
              │     └──────┬──────┘     │
              │            │            │
              │     ┌──────┴──────┐     │
              │     ▼             ▼     │
              │  Data_Analyst  Business_Strategist
              │     │             │     │
              │     └──────┬──────┘     │
              │            ▼            │
              │      (vuelve a Supervisor)
              │            │
              │     FINISH ─┴─► END
              └─ (si más trabajo)
```

### 4.3 Estado (`AgentState`)

Definido en `core/state.py`:

| Campo | Tipo | Uso |
| --- | --- | --- |
| `messages` | secuencia de mensajes LangChain | Historial de conversación |
| `next_agent` | `str \| None` | Destino de routing |
| `iteration_count` | `int` | Contador anti-bucle |
| `last_error` | `str \| None` | Último error |
| `reasoning` | `str \| None` | Razonamiento del supervisor (texto de la regla aplicada) |
| `raw_data` | `dict \| None` | Datos estructurados para el estratega |
| `has_analysis` | `bool` | Detectado si hay `ANALYSIS:` en mensajes recientes |
| `has_strategy` | `bool` | Detectado si hay `STRATEGY:` |
| `needs_analysis` / `needs_strategy` | `bool` | Señales derivadas para routing |
| `error_count` | `int` | Errores acumulados (≥ 2 → FINISH) |
| `confidence_score` | `float` | Confianza heurística 0–1 (sin LLM por defecto) |
| `uncertainty_flags` | `list[str]` | Banderas para política de fallback |
| `last_agent` | `str \| None` | Último worker que ejecutó |
| `supervisor_routings` | `list[str]` | Historial de rutas (anti-bucle) |

**Importante**: los nodos devuelven la lista **completa** de mensajes (no deltas), porque el canal LangGraph usa semántica de sobrescritura.

### 4.4 Límites de ejecución

- `max_iterations` (default 10): tope de vueltas supervisor ↔ workers.
- `message_window` (default 8): ventana de mensajes para controlar tokens.

### 4.5 Herramientas del analista

#### `execute_python_analysis`

1. Valida el código con `tools/security.py` (allowlist de imports, bloqueo de dunder peligrosos, builtins prohibidos).
2. Carga `examples/mock_business_data.xlsx` si está disponible.
3. Devuelve resumen + bloque `DATA: {json}` para gráficos.

#### `generate_chart_config`

Genera configuración JSON para visualización a partir del bloque `DATA`.

### 4.6 Validación de entrada (`/run`)

Antes del LLM:

1. `is_query_absurd()` — rechaza consultas sin sentido o fuera de dominio.
2. `is_prompt_injection_attempt()` — bloquea override de instrucciones y SQL embebido.
3. `is_query_too_ambiguous()` — registra advertencia (no bloquea).

### 4.7 Motor de decisiones determinista

El routing del flujo `/run` **no depende del LLM**. Los modelos generan contenido; el código decide el siguiente nodo.

**Guía detallada:** [DECISION_ENGINE.md](DECISION_ENGINE.md)

#### 4.7.1 Flujo de decisión

```text
Worker (LLM) → mensajes + refresh_control_signals()
                      ↓
              apply_fallback()       ──► ASK_FOR_CLARIFICATION → FINISH
                      ↓
              decide_next_step()     ──► candidato (Analyst | Strategist | FINISH)
                      ↓
              passes_execution_gate() ── 1.ª autorización
                      ↓
              state["next_agent"]
                      ↓
              route_after_supervisor() ── 2.ª autorización (VALID_AGENTS + gate)
                      ↓
              worker  o  FINISH
```

`apply_fallback()`, `decide_next_step()` y `passes_execution_gate()` son controles distintos: recuperación, elección de nodo, y permiso de despacho. La arista no usa `state["next_agent"]` a ciegas.

#### 4.7.2 Módulos

| Módulo | Función principal |
| --- | --- |
| `core/state_signals.py` | `refresh_control_signals()` — escanea `ANALYSIS:` / `STRATEGY:` |
| `core/decision_engine.py` | `decide_next_step()` + `route_after_supervisor()` (arista) |
| `core/fallback_policy.py` | `apply_fallback()` — clarificación si confianza &lt; 0.5; no elige worker |
| `core/confidence_gates.py` | `should_trust_output()` (0.7) y `passes_execution_gate()` |
| `agents/supervisor.py` | Orquesta señales + motor (sin `RouteResponse.next` por defecto) |

#### 4.7.3 Reglas de routing (orden)

1. Tope de iteraciones o `error_count >= 2` → **FINISH**
2. Análisis y estrategia presentes → **FINISH**
3. Mismo agente repetido sin output → **FINISH** (anti-bucle)
4. Sin análisis → **Data_Analyst**
5. Con análisis, sin estrategia → **Business_Strategist**

#### 4.7.4 SQL: routing determinista

En el pipeline SQL, los reintentos tras validación o error de ejecución los define `sql_agent/decision_engine.py` (`route_after_validate`, `route_after_execute`), no el generador LLM. Ver [§5.2](#52-diagrama-del-pipeline).

#### 4.7.5 Pruebas

```bash
pytest tests/test_decision_engine.py -v
```

#### 4.7.6 Extensión

Para un nuevo agente: añadir reglas en `decide_next_step()`, registrar en `VALID_AGENTS`, y nodo en `workflow/team.py`. Evaluación LLM opcional: `SupervisorAgent(use_llm_assessment=True)` (solo señales, no routing).

---

## 5. Pipeline SQL analítico

### 5.1 Las cinco etapas

| # | Etapa | Tipo | Responsabilidad |
| --- | --- | --- | --- |
| 1 | **Planner** | LLM | Pregunta → plan estructurado (tablas, métricas, filtros, joins). **Sin SQL.** |
| 2 | **SQL Generator** | LLM | Plan + esquema → un único `SELECT`. |
| 3 | **SQL Validator** | Determinista | AST + allowlist de esquema + detección de cartesianos. |
| 4 | **Query Executor** | Determinista | Ejecuta solo SQL validado; `LIMIT`, timeout, read-only. |
| 5 | **Synthesizer** | LLM | Filas → insight de negocio (sin inventar datos). |

### 5.2 Diagrama del pipeline

```text
Pregunta
   │
   ▼
[input guard] ──bloqueado──► finalize_error
   │
   ▼
cache_lookup ──HIT──► validate ──► execute ──► synthesize
   │
  MISS
   ▼
plan ──► generate ──► validate ──┬── OK ──► execute ──┬── OK ──► synthesize
                                │                     │
                                └── INVALID ──► generate (retry)
                                                      └── DB ERROR ──► generate (retry)
```

Reintentos máximos: `MAX_SQL_RETRIES` (default **2**).

Las aristas de reintento y `finalize_error` están en `sql_agent/decision_engine.py` (reglas puras, sin LLM). Ver [DECISION_ENGINE.md §3.1](DECISION_ENGINE.md#31-sql-sql_agentdecision_enginepy).

### 5.3 Registro de esquema (`SchemaRegistry`)

Ubicación: `sql_agent/schema.py` + definición del warehouse en `sql_agent/database.py`.

**Tablas del warehouse demo:**

| Tabla | Descripción |
| --- | --- |
| `regions` | Regiones de ventas |
| `customers` | Clientes (`region_id` → `regions`) |
| `products` | Catálogo de productos |
| `orders` | Cabeceras de pedido (`customer_id` → `customers`) |
| `order_items` | Líneas de pedido (`order_id`, `product_id`) |

El esquema se expone al LLM en formato **comprimido** (`to_llm_format()`), no como volcado DDL completo.

Tras la planificación, el generador recibe solo las tablas del plan **más tablas relacionadas por FK** (`to_llm_format(tables=plan.tables)`).

### 5.4 Capa de seguridad SQL

Implementada en `sql_agent/safety.py`:

| Control | Descripción |
| --- | --- |
| Una sola sentencia | Bloquea `;` apilados (inyección) |
| Solo SELECT | Sin INSERT/UPDATE/DELETE/DROP/… |
| Sin UNION (por defecto) | `SQL_ALLOW_SET_OPERATIONS=false` |
| Tablas de metadatos bloqueadas | `sqlite_master`, `information_schema`, `sys.*`, … |
| Allowlist tablas/columnas | Solo objetos del `SchemaRegistry` |
| Joins sin condición | Error (riesgo cartesiano) |
| Funciones prohibidas | `load_extension`, etc. |

### 5.5 Ejecutor read-only

`sql_agent/executor.py`:

- Conexión `file:path?mode=ro`
- `PRAGMA query_only = ON`
- Re-validación AST antes de ejecutar
- `LIMIT` inyectado/clampado (`SQL_DEFAULT_LIMIT` / `SQL_MAX_LIMIT`)
- Timeout con `threading.Timer` + `conn.interrupt()`

### 5.6 Caché

`sql_agent/cache.py`:

- Clave: hash de pregunta + fingerprint de esquema
- Backends: memoria (default) o Redis (`SQL_CACHE_BACKEND=redis`)
- Fallback automático a memoria si Redis no está disponible

---

## 6. Referencia de API

Base URL: `http://127.0.0.1:8000`

### 6.1 `GET /health`

Comprueba que el servicio está activo.

**Respuesta:**

```json
{
  "status": "healthy",
  "timestamp": "2026-05-31T12:00:00+00:00",
  "version": "1.0.0"
}
```

`version` refleja `AGENT_VERSION` del entorno.

### 6.2 `POST /run`

Ejecuta el equipo multiagente con **streaming NDJSON**.

**Cuerpo:**

```json
{
  "query": "Analyze revenue trends for Q1 and Q2",
  "max_iterations": 10,
  "message_window": 8
}
```

| Campo | Tipo | Obligatorio | Límites |
| --- | --- | --- | --- |
| `query` | string | Sí | 1–5000 caracteres |
| `max_iterations` | int | No (10) | 1–50 |
| `message_window` | int | No (8) | 1–50 |

**Eventos NDJSON (ejemplos):**

```json
{"type": "start", "time": "...", "data": "Workflow started: ..."}
{"type": "decision", "agent": "Supervisor", "decision": "Data_Analyst", "reasoning": "..."}
{"type": "action", "agent": "Data_Analyst", "output": "ANALYSIS: ... | DATA: {...}"}
{"type": "finish", "time": "...", "data": "Workflow completed successfully"}
```

**Códigos HTTP:**

| Código | Significado |
| --- | --- |
| 200 | Stream iniciado |
| 400 | Consulta rechazada (absurda / inyección) |
| 422 | Validación Pydantic fallida |
| 500 | Error interno |

### 6.3 `POST /analyze-sql`

Ejecuta el pipeline SQL y devuelve **JSON único**.

**Cuerpo:**

```json
{
  "question": "Total revenue per product category for completed orders",
  "session_id": "audit-session-001"
}
```

**Respuesta (éxito):**

```json
{
  "question": "...",
  "status": "success",
  "insight": "Software leads with ...",
  "sql": "SELECT ... LIMIT 1000",
  "explanation": "...",
  "validation": {
    "is_valid": true,
    "errors": [],
    "warnings": []
  },
  "result": {
    "columns": ["category", "revenue"],
    "rows": [["Software", 1234.5]],
    "row_count": 1,
    "truncated": false,
    "elapsed_ms": 12.5
  },
  "attempts": 1,
  "cache_hit": false,
  "history": ["cache_lookup: miss", "plan: ...", "validate: OK", ...]
}
```

`session_id` opcional: aparece en metadatos LangSmith para correlación de auditoría.

### 6.4 `GET /`

Sirve la interfaz web estática (`static/index.html`).

---

## 7. Interfaz web

Ubicación: `static/`

| Archivo | Función |
| --- | --- |
| `index.html` | Estructura y copy |
| `style.css` | Estilos |
| `app.js` | Llama a `POST /run`, renderiza eventos NDJSON |

La UI actual está orientada al flujo **multiagente** (`/run`), no al pipeline SQL. Para probar `/analyze-sql`, use curl, Swagger o los scripts en `examples/`.

---

## 8. Seguridad

> **Para evaluadores:** empiece por [§2.2 Arquitectura de seguridad](#22-arquitectura-de-seguridad-defensa-en-profundidad) (tres capas con enlaces al código) o por el README en inglés: [Defense in Depth](../README.md#-security-architecture-defense-in-depth).

Documentación detallada en inglés: **[SECURITY.md](SECURITY.md)**.  
Checklist de parches: **[PATCH_STATUS.md](PATCH_STATUS.md)**.

### 8.1 Resumen de controles

| Capa | Mecanismo | Módulo |
| --- | --- | --- |
| Entrada NL | Anti-absurdo + anti-inyección | `utils/query_validator.py`, `utils/security_guard.py` |
| Código Python | Allowlist AST | `tools/security.py` |
| SQL | AST sqlglot + allowlist | `sql_agent/safety.py` |
| Motor DB | Read-only + timeout + LIMIT | `sql_agent/executor.py` |
| Trazas | Redacción + truncado | `utils/observability.py`, `sanitize_for_trace()` |

### 8.2 Sandbox Python (allowlist)

Estrategia **whitelist** en `config/settings.py`:

- Módulos permitidos: `pandas`, `numpy`, `math`, `statistics`, `json`, …
- Dunders bloqueados: `__class__`, `__globals__`, …
- Builtins bloqueados: `eval`, `exec`, `open`, `__import__`, …

### 8.3 Qué NO hace este proyecto (producción)

- No sustituye un rol **SELECT-only** en Synapse/Azure SQL.
- No implementa **RLS** ni enmascaramiento de columnas en el warehouse.
- No es un servidor MCP; no exponer `execute_query(sql)` a usuarios finales.

---

## 9. Observabilidad (LangSmith)

### 9.1 Activación

En `.env`:

```ini
LANGCHAIN_TRACING_V2=true
LANGCHAIN_API_KEY=lsv2_pt_...
LANGCHAIN_PROJECT=enterprise-data-analyst-agent
LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
AGENT_VERSION=1.0.0
```

LangChain/LangGraph **auto-instrumentan** cadenas y nodos cuando `LANGCHAIN_TRACING_V2=true`.

### 9.2 Metadatos de governance

Cada ejecución adjunta (vía `build_run_config` o `build_sql_run_config`):

| Campo | Descripción |
| --- | --- |
| `user_query` | Pregunta truncada y redactada (máx. 200 chars) |
| `session_id` | UUID o ID de sesión del cliente |
| `agent_version` | Versión del sistema |
| `timestamp` | ISO 8601 UTC |
| `sql_fingerprint` | Solo pipeline SQL: hash del SQL, no el texto completo |

### 9.3 Tags por agente

**Workflow `/run`:** `supervisor`, `data_analyst`, `business_strategist`

**Pipeline SQL:** `planner`, `sql_generator`, `sql_validator`, `query_executor`, `synthesizer`

### 9.4 Capturas para el README

Ver [screenshots/observability/README.md](screenshots/observability/README.md).

---

## 10. Configuración

Todas las constantes están en `config/settings.py` y se sobreescriben con variables de entorno.

### 10.1 Tabla completa de variables

| Variable | Requerida | Default | Descripción |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | Sí | — | Clave OpenAI |
| `ANTHROPIC_API_KEY` | No | — | Claude (futuro) |
| `GOOGLE_API_KEY` | No | — | Gemini (futuro) |
| `LANGCHAIN_TRACING_V2` | No | — | `true` activa LangSmith |
| `LANGCHAIN_API_KEY` | No | — | Clave LangSmith |
| `LANGCHAIN_PROJECT` | No | `enterprise-data-analyst-agent` | Proyecto en dashboard |
| `LANGCHAIN_ENDPOINT` | No | URL LangSmith | Endpoint API |
| `AGENT_VERSION` | No | `1.0.0` | Metadatos de auditoría |
| `API_HOST` | No | `127.0.0.1` | Host del servidor |
| `API_PORT` | No | `8000` | Puerto |
| `CORS_ORIGINS` | No | localhost | Orígenes CORS separados por coma |
| `LOG_LEVEL` | No | `INFO` | Nivel de log |
| `SQL_DEFAULT_LIMIT` | No | `1000` | LIMIT por defecto |
| `SQL_MAX_LIMIT` | No | `10000` | Tope máximo de LIMIT |
| `SQL_TIMEOUT_SECONDS` | No | `10` | Timeout por consulta |
| `MAX_SQL_RETRIES` | No | `2` | Reintentos del generador SQL |
| `SQL_ALLOW_SET_OPERATIONS` | No | `false` | Permitir UNION/INTERSECT/EXCEPT |
| `SQL_BLOCKED_TABLE_PATTERNS` | No | ver `.env.example` | Tablas de catálogo bloqueadas |
| `SQL_CACHE_BACKEND` | No | `memory` | `memory` o `redis` |
| `SQL_CACHE_TTL_SECONDS` | No | `3600` | TTL de caché |
| `REDIS_URL` | No | `redis://localhost:6379/0` | URL Redis |
| `SQL_AGENT_DB_PATH` | No | `examples/warehouse.db` | Ruta SQLite demo |
| `SQL_DIALECT` | No | `sqlite` | Dialecto sqlglot |

### 10.2 Constantes de seguridad Python

Definidas en `config/settings.py`:

- `ALLOWED_MODULES`
- `DANGEROUS_DUNDERS`
- `DANGEROUS_BUILTINS`
- `FORBIDDEN_MODULES`

---

## 11. Datos de demostración

### 11.1 Excel (`examples/mock_business_data.xlsx`)

Usado por el flujo multiagente. Hojas:

| Hoja | Contenido |
| --- | --- |
| Quarterly Revenue | Ingresos por trimestre |
| Monthly Sales | Ventas mensuales |
| ROI Analysis | ROI por departamento |
| Regional Performance | Rendimiento regional |
| Summary | Métricas clave |

### 11.2 Warehouse SQLite (`examples/warehouse.db`)

Generado automáticamente en el primer uso del pipeline SQL. Esquema estrella de ventas (ver §5.3). Datos sintéticos realistas para demos y tests.

---

## 12. Pruebas y calidad

### 12.1 Ejecutar tests

```bash
# Suite completa (puede fallar tests LLM si torch/langchain_openai no cargan)
pytest

# Suite determinística (sin LLM, recomendado en CI)
pytest tests/ --ignore=tests/test_workflow.py --ignore=tests/test_agents.py --ignore=tests/test_api.py -q
```

### 12.2 Cobertura por área

| Directorio / prefijo | Qué valida |
| --- | --- |
| `test_security.py` | Sandbox Python |
| `test_sql_safety.py` | AST SQL, UNION, metadata |
| `test_sql_validator.py` | Esquema, joins |
| `test_sql_executor.py` | Read-only, LIMIT, pre-validación |
| `test_sql_pipeline.py` | Orquestación, reintentos, caché, input guard |
| `test_decision_engine.py` | Motor de decisiones, fallback, gates, routing SQL |
| `test_security_guard.py` | Inyección, redacción |
| `test_observability.py` | Config LangSmith |
| `test_workflow.py` | LangGraph (requiere langchain) |
| `test_api.py` | Endpoints HTTP |

**196 tests** en entorno completo; **~141** determinísticos sin dependencia LLM.

### 12.3 Calidad de código

```bash
python -m py_compile main.py api/routes.py workflow/team.py sql_agent/pipeline.py
```

---

## 13. Estructura del repositorio

```text
Enterprise-Data-Analyst-Agent/
├── agents/
│   ├── supervisor.py          # Señales + motor de decisiones (sin routing LLM por defecto)
│   └── worker.py              # Data_Analyst, Business_Strategist
├── api/
│   └── routes.py              # FastAPI
├── config/
│   └── settings.py            # Config + allowlists
├── core/
│   ├── state.py               # AgentState + señales de control
│   ├── state_signals.py       # refresh_control_signals
│   ├── decision_engine.py     # decide_next_step
│   ├── fallback_policy.py
│   └── confidence_gates.py
├── sql_agent/                 # Pipeline SQL empresarial
│   ├── schema.py
│   ├── database.py
│   ├── safety.py
│   ├── executor.py
│   ├── cache.py
│   ├── agents.py
│   ├── decision_engine.py     # Aristas deterministas del grafo SQL
│   ├── config.py
│   └── pipeline.py
├── tools/
│   ├── analysis_tools.py
│   └── security.py
├── utils/
│   ├── observability.py
│   ├── security_guard.py
│   ├── query_validator.py
│   └── logging_config.py
├── workflow/
│   └── team.py                # EnterpriseDataTeam
├── static/                    # UI web
├── examples/
├── tests/
├── docs/
│   ├── DOCUMENTACION.md       # Este documento
│   ├── DECISION_ENGINE.md     # Motor de decisiones (routing determinista)
│   ├── README.md              # Índice de docs
│   ├── SECURITY.md
│   └── PATCH_STATUS.md
├── main.py
├── requirements.txt
└── README.md
```

---

## 14. Extensión y personalización

### 14.1 Añadir un agente worker

1. Crear clase en `agents/worker.py` extendiendo `WorkerAgent`.
2. Registrar en `VALID_AGENTS` (`config/settings.py`).
3. Añadir nodo y aristas en `workflow/team.py`.
4. Añadir tag en `utils/observability.py` → `AGENT_TAGS`.

### 14.2 Conectar un warehouse real (Synapse / Postgres)

1. Sustituir `build_demo_database()` por introspección del esquema real.
2. Poblar `SchemaRegistry` desde metadatos del warehouse.
3. Cambiar `ReadOnlyQueryExecutor` al driver correspondiente (manteniendo read-only a nivel de rol DB).
4. Ajustar `SQL_DIALECT` en sqlglot.

### 14.3 Añadir evaluaciones LangSmith

Previsto como mejora futura: datasets de evaluación y feedback loops documentados en el README principal.

---

## 15. Despliegue y producción

### 15.1 Checklist mínimo

- [ ] `OPENAI_API_KEY` y secretos en gestor de secretos (no en imagen Docker)
- [ ] `API_HOST=0.0.0.0` solo detrás de reverse proxy con TLS
- [ ] `CORS_ORIGINS` restringido al dominio del frontend
- [ ] Rol de base de datos **solo SELECT**
- [ ] LangSmith: política de retención y PII
- [ ] `SQL_ALLOW_SET_OPERATIONS=false` en producción
- [ ] Rate limiting en el API gateway
- [ ] Logs sin volcar variables de entorno

### 15.2 Docker (orientativo)

No hay Dockerfile incluido; patrón recomendado:

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "main.py"]
```

Montar secretos como variables de entorno del orquestador, no copiar `.env`.

---

## 16. Cumplimiento normativo

El README principal incluye un análisis de brechas para **GDPR**, **EU AI Act** y **NIS2**. Este sistema proporciona:

- Trazabilidad de decisiones (LangSmith)
- Validación de entradas y salidas acotadas
- Sandbox y SQL read-only

**No sustituye**: DPIA, DPA con proveedor LLM, RoPA, proceso de supervisión humana ni plan de respuesta a incidentes.

---

## 17. Limitaciones y hoja de ruta

### 17.1 Limitaciones actuales

| Limitación | Impacto |
| --- | --- |
| Datos demo (Excel + SQLite) | No es un conector de producción |
| Análisis Python simulado por patrones | No ejecuta código arbitrario real |
| Sin persistencia de sesiones | Stateless por request |
| Sin evaluación automática LangSmith | Calidad del LLM no medida en CI |
| UI solo para `/run` | `/analyze-sql` vía API/scripts |

### 17.2 Hoja de ruta sugerida

- Conector a warehouse corporativo con introspección de esquema
- Evaluaciones y datasets en LangSmith
- UI unificada para ambos flujos
- Autenticación/autorización (OAuth2, API keys por tenant)
- Auditoría inmutable (WORM log)
- Detección/redacción de PII en consultas

---

## Apéndice A — Glosario

| Término | Definición |
| --- | --- |
| **LangGraph** | Framework para grafos de estado con agentes |
| **NDJSON** | JSON delimitado por líneas (streaming) |
| **AST** | Árbol de sintaxis abstracta (análisis de SQL/código) |
| **Allowlist** | Lista blanca: solo lo explícitamente permitido |
| **Governance** | Capacidad de auditar y explicar decisiones del sistema |

## Apéndice B — Contacto y licencia

- **Licencia**: Apache-2.0 (ver `LICENSE`)
- **Autor / mantenedor**: ver repositorio GitHub

---

*Última revisión: alineada con motor de decisiones determinista (`core/`, `sql_agent/decision_engine.py`), pipeline SQL y controles en `SECURITY.md` / `PATCH_STATUS.md`. Ver también `DECISION_ENGINE.md`.*
