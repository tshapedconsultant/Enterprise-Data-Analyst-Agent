# Documentación del proyecto

**Multi-Agent Data Analysis with LangGraph Governance** — documentación técnica completa.

## Índice

| Documento | Contenido |
| --- | --- |
| **[DOCUMENTACION.md](DOCUMENTACION.md)** | **Guía extensiva** (visión general, arquitectura, instalación, agentes, SQL, API, seguridad, observabilidad, configuración, pruebas, despliegue) |
| **[DECISION_ENGINE.md](DECISION_ENGINE.md)** | **Motor de decisiones determinista** (routing `/run`, estado, fallback, SQL retries) |
| [SECURITY.md](SECURITY.md) | Modelo de amenazas y controles SQL (inglés) |
| [PATCH_STATUS.md](PATCH_STATUS.md) | Checklist de parches de seguridad auditados |
| [screenshots/observability/README.md](screenshots/observability/README.md) | Captura de pantallas LangSmith |

## Lectura recomendada por perfil

| Perfil | Empieza por |
| --- | --- |
| **Producto / negocio** | [DOCUMENTACION.md §1–2](DOCUMENTACION.md#1-visión-general) |
| **Desarrollador** | [DOCUMENTACION.md §3–5](DOCUMENTACION.md#3-instalación-y-puesta-en-marcha) + [DECISION_ENGINE.md](DECISION_ENGINE.md) |
| **Seguridad / compliance** | [README § Defense in Depth](../README.md#-security-architecture-defense-in-depth) · [DOCUMENTACION.md §2.2](DOCUMENTACION.md#22-arquitectura-de-seguridad-defensa-en-profundidad) · [SECURITY.md](SECURITY.md) |
| **DevOps / SRE** | [DOCUMENTACION.md §9–11](DOCUMENTACION.md#9-observabilidad-langsmith) |

## Enlaces rápidos

- README unificado (inglés, arquitectura + API): [../README.md](../README.md)
- Si abres la carpeta padre del workspace: [../../README.md](../../README.md) redirige al README anterior
