# Motor de decisiones determinista

Documentación del núcleo de gobernanza del flujo multiagente y del routing del pipeline SQL.

**Principio:** el LLM produce **contenido** (análisis, estrategia, SQL, insights). El **routing**, los **reintentos** y los **fail-safe** los decide código con reglas explícitas — sin adivinar.

---

## 1. Problema que resuelve

| Antes (problemático) | Después (este diseño) |
| --- | --- |
| El LLM del supervisor elegía el siguiente agente | Reglas en `core/decision_engine.py` |
| Comportamiento difícil de reproducir en tests | Suite `tests/test_decision_engine.py` |
| Reglas duplicadas en `team.py` y en el prompt | Una sola fuente de verdad |
| Reintentos SQL implícitos en el grafo | `sql_agent/decision_engine.py` |

---

## 2. Arquitectura

```text
Usuario
   │
   ▼
┌─────────────────────┐
│  Workers (LLM)      │  Data_Analyst, Business_Strategist
│  → mensajes +       │  Solo generan ANALYSIS / STRATEGY
│    señales          │
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ state_signals       │  refresh_control_signals() — sin LLM
│ (has_analysis,      │  Escanea mensajes: ANALYSIS:, STRATEGY:
│  confidence, …)      │
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ fallback_policy     │  apply_fallback() — clarificación, SQL reset
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│ decision_engine     │  decide_next_step() → Data_Analyst | … | FINISH
└──────────┬──────────┘
           ▼
     LangGraph edge
```

### 2.1 Pipeline SQL (mismo patrón)

```text
LLM: plan → generate → synthesize
Determinista: validate → execute → decision_engine (reintentos / finalize_error)
```

---

## 3. Módulos (`core/`)

| Archivo | Responsabilidad |
| --- | --- |
| `state.py` | `AgentState` con señales de control explícitas |
| `state_signals.py` | `refresh_control_signals()` — deriva booleanos y confianza del historial |
| `decision_engine.py` | `decide_next_step()` — routing del workflow `/run` |
| `fallback_policy.py` | `apply_fallback()` — acciones cuando la confianza es baja o hay conflictos |
| `confidence_gates.py` | `should_trust_output()` — umbral 0.7 por defecto |

### 3.1 SQL (`sql_agent/decision_engine.py`)

| Función | Cuándo |
| --- | --- |
| `route_after_cache` | HIT → `validate`; MISS → `plan` |
| `route_after_validate` | SQL válido → `execute`; inválido y `attempts ≤ max_retries` → `generate`; si no → `finalize_error` |
| `route_after_execute` | OK → `synthesize`; error DB con reintentos → `generate`; agotado → `finalize_error` |

---

## 4. Estado estructurado (`AgentState`)

Campos relevantes además de `messages` y `next_agent`:

| Campo | Tipo | Descripción |
| --- | --- | --- |
| `user_query` | `str` | Texto inicial del usuario |
| `has_analysis` | `bool` | Hay bloque `ANALYSIS:` en mensajes recientes |
| `has_strategy` | `bool` | Hay bloque `STRATEGY:` |
| `needs_analysis` | `bool` | Derivado: falta análisis |
| `needs_strategy` | `bool` | Derivado: hay análisis pero falta estrategia |
| `error_count` | `int` | Errores acumulados (≥ 2 → FINISH) |
| `confidence_score` | `float` | 0–1, calculado sin LLM (por defecto ~0.78 al inicio) |
| `uncertainty_flags` | `list[str]` | Banderas para fallback |
| `last_agent` | `str \| None` | Último worker que actuó |
| `supervisor_routings` | `list[str]` | Historial de rutas del supervisor (anti-bucle) |
| `invalid_sql_attempts` | `int` | Para fallback SQL (pipeline unificado futuro) |
| `schema_conflict` | `bool` | Para `SCHEMA_RELOAD` en fallback |
| `llm_needs_strategy` | `bool \| None` | Solo si `use_llm_assessment=True` |

---

## 5. Reglas de routing (`decide_next_step`)

Orden de evaluación (primera coincidencia gana):

1. `iteration_count >= max_iterations` → **FINISH**
2. `error_count >= 2` → **FINISH**
3. `has_sql_error` o `missing_schema_match` → **FINISH** (workflow principal no tiene agentes de reparación SQL)
4. `has_analysis` y `has_strategy` → **FINISH**
5. Bucle detectado (`supervisor_routings`: mismo agente 2× sin output) → **FINISH**
6. Sin `has_analysis` → **Data_Analyst**
7. Con análisis, sin estrategia → **Business_Strategist**
8. Por defecto → **FINISH**

---

## 6. Fallback (`apply_fallback`)

| Condición | Acción | Efecto en `/run` |
| --- | --- | --- |
| `confidence_score < 0.5` y sin análisis | `ASK_FOR_CLARIFICATION` | FINISH + mensaje pidiendo aclarar la pregunta |
| `invalid_sql_attempts > 1` | `HARD_RESET_SQL` | Reservado para integración SQL unificada |
| `schema_conflict` | `SCHEMA_RELOAD` | Reservado |
| `has_sql_error` y `error_count >= 2` | `FAIL_SAFE_RESPONSE` | Reservado |

---

## 7. Supervisor (`agents/supervisor.py`)

Flujo de `SupervisorAgent.decide()`:

```python
signals = refresh_control_signals(state)
# Opcional: use_llm_assessment=True → solo actualiza confidence/flags, NO routing
fallback = apply_fallback(state)
if fallback == ASK_FOR_CLARIFICATION:
    return "FINISH", "… aclare su pregunta …"
decision = decide_next_step(state, max_iterations=…)
return decision.next_agent, decision.reasoning
```

- **`use_llm_assessment=False`** (default): cero llamadas LLM en el supervisor.
- El LLM **nunca** devuelve `next: Data_Analyst`; eso quedó obsoleto (`RouteResponse` solo para tests legacy).

---

## 8. Integración LangGraph (`workflow/team.py`)

```text
Worker node → actualiza messages + refresh_control_signals en partial state
Supervisor node → supervisor.decide() → next_agent + reasoning + signals
Conditional edge → state["next_agent"]
```

Los workers refrescan señales **después** de añadir sus mensajes al estado.

---

## 9. Confianza (`confidence_gates.py`)

| Constante | Valor | Uso |
| --- | --- | --- |
| `MIN_TRUST_CONFIDENCE` | `0.7` | `should_trust_output()` |
| `CLARIFICATION_THRESHOLD` | `0.5` | Dispara `ASK_FOR_CLARIFICATION` |

Cálculo heurístico en `state_signals` (sin LLM):

- Análisis + estrategia completos → `1.0`
- Solo análisis → `0.88`
- Inicio de flujo → `0.78`
- Con errores → `0.25`–`0.45`

---

## 10. Pruebas

```bash
pytest tests/test_decision_engine.py -v
```

Cubre: routing analyst/strategist/finish, fallback, gates, routing SQL, `Supervisor.decide()` sin importar `langchain_openai`.

---

## 11. Extensión

### Añadir un nuevo agente worker

1. Registrar en `VALID_AGENTS` (`config/settings.py`).
2. Añadir reglas en `decide_next_step()` (orden explícito).
3. Nodo en `workflow/team.py` + actualizar `refresh_control_signals` si hay nuevo prefijo de mensaje.

### Activar evaluación LLM opcional

```python
SupervisorAgent(llm=llm, use_llm_assessment=True)
```

El modelo devuelve `SupervisorSignals` (confidence, needs_strategy, needs_repair). Solo se fusionan señales si `should_trust_output(confidence)`.

---

## 12. Referencias cruzadas

- [DOCUMENTACION.md §4](DOCUMENTACION.md#4-flujo-multiagente-langgraph)
- [DOCUMENTACION.md §5](DOCUMENTACION.md#5-pipeline-sql-analítico)
- [README.md § Architecture](../README.md#-architecture)
- [SECURITY.md](SECURITY.md)
