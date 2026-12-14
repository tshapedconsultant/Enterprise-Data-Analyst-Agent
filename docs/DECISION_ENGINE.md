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
passes_execution_gate
           ▼
route_after_supervisor (2.ª autorización)
           ▼
     worker o FINISH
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
| `decision_engine.py` | `decide_next_step()` elige el siguiente nodo; `route_after_supervisor()` es la arista LangGraph (segunda autorización) |
| `fallback_policy.py` | `apply_fallback()` — acciones de recuperación (`ASK_FOR_CLARIFICATION`, SQL/schema). No elige el worker. |
| `confidence_gates.py` | `should_trust_output()` (umbral 0.7) y `passes_execution_gate()` (autoriza o no el despacho a un worker) |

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

Flujo de `SupervisorAgent.decide()` y de la arista:

```text
refresh_control_signals()
apply_fallback()               # recuperación / clarificación; no elige worker
decide_next_step()             # reglas de routing → candidato next_agent
passes_execution_gate()        # 1.ª autorización antes de escribir next_agent
        ↓
state["next_agent"]
        ↓
route_after_supervisor()       # arista LangGraph: 2.ª autorización
        ↓
worker  o  FINISH
```

Son **tres controles distintos**:

| Control | Pregunta que responde |
| --- | --- |
| `apply_fallback()` | ¿Hay que recuperar (aclarar, reset SQL) en lugar de seguir? |
| `decide_next_step()` | Si se sigue, ¿cuál es el siguiente nodo según reglas? |
| `passes_execution_gate()` | ¿Está autorizado despachar un worker ahora? (`last_error`, confianza ≥ 0.7, sin `uncertainty_flags`, kill switch libre) |
| `KillSwitch` | ¿Hay que parar **también** la herramienta Python y el ejecutor SQL? Estado en el proceso, no en el grafo |

`route_after_supervisor()` **no** lee `state["next_agent"]` a ciegas. Vuelve a comprobar `VALID_AGENTS` y `passes_execution_gate()` justo antes de entrar al worker. Un `next_agent` obsoleto o no autorizado termina en **FINISH**.

- **`use_llm_assessment=False`** (default): cero llamadas LLM en el supervisor.
- El LLM **nunca** devuelve `next: Data_Analyst`; eso quedó obsoleto (`RouteResponse` solo para tests legacy).

---

## 8. Integración LangGraph (`workflow/team.py`)

```text
Worker node → messages + refresh_control_signals
Supervisor node → supervisor.decide()
                 apply_fallback → decide_next_step → passes_execution_gate
                 escribe next_agent + reasoning + signals
Conditional edge → route_after_supervisor(state)
                 (VALID_AGENTS + passes_execution_gate otra vez)
                 → Data_Analyst | Business_Strategist | END
```

Los workers refrescan señales **después** de añadir sus mensajes al estado.

El pipeline SQL no pasa por esta arista. `core/kill_switch.py` es un cuarto control, distinto de los tres anteriores. `SQLAnalyticsPipeline.run()` lo consulta al entrar y otra vez antes del planner, del generador y del synthesizer. Cada activación incrementa un `epoch` persistente. Liberar no lo hace retroceder. `bind_run_epoch()` guarda ese epoch al empezar la ejecución. Cada llamada posterior al modelo lo comprueba antes del proveedor y otra vez al volver la respuesta. El epoch de la llamada solo ve un cambio durante esa llamada. Activar y luego liberar deja el epoch almacenado por delante de la ejecución, así que una etapa posterior que solo lea el epoch actual no vería la revocación. Una consulta en curso recuerda el epoch con el que empezó y el vigilante la interrumpe si el epoch almacenado es mayor, aunque entre medias el interruptor ya se haya liberado. Pub/sub solo adelanta el aviso: si el aviso se pierde, la siguiente lectura del epoch sigue viendo la revocación. Redis toma el bloqueo con `SET NX` y un token de dueño. Liberarlo es un compare-and-delete en Lua de ese token. Si el script falla, el bloqueo se deja caducar. Los números de secuencia de auditoría se asignan bajo el mismo bloqueo. `audit_high_water` vive fuera de la lista de eventos y muestra si esa lista se acortó. Reescribir todo el estado también puede reescribir ese contador. No hay cadena de hashes.

Hay tres resultados distintos en el registro. `cancel_requested` es la petición. `execution_terminated` es una sentencia SQL que `interrupt()` llegó a cortar. `cooperative_abort` es un cuerpo Python que terminó, o llegó al punto de control, y cuyo resultado se descarta. No se presenta como válido. Una llamada al modelo que ya salió no se aborta; la siguiente no empieza.

El estado por defecto es memoria de proceso y se pierde al reiniciar. Con `KILL_SWITCH_BACKEND=redis` se comparte, y si Redis no responde el control queda cerrado (engaged). `KILL_SWITCH_TOKEN` basta para activar. Liberar por HTTP exige además `KILL_SWITCH_RELEASE_TOKEN`. Eso es recuperación operativa con dos tokens, no Dual-Key Controlled Recovery: no hay dos personas verificadas, ni deberes separados, ni vínculo a un incidente y a un artefacto, ni caducidad, ni protección contra replay. El campo `actor` del cuerpo no es una identidad: el principal es el rol del token (`emergency` o `recovery`). El registro es append-only. No es tamper-evident: no hay cadena de hashes, permisos de escritura separados ni envío autenticado a un almacén externo. `KILL_SWITCH_AUDIT_PATH`, si se define, añade una línea JSON por evento. No es un IdP ni un SIEM.

---

## 9. Confianza (`confidence_gates.py`)

| Constante | Valor | Uso |
| --- | --- | --- |
| `MIN_TRUST_CONFIDENCE` | `0.7` | `should_trust_output()` y `passes_execution_gate()` |
| `CLARIFICATION_THRESHOLD` | `0.5` | `apply_fallback()` → `ASK_FOR_CLARIFICATION` |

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
