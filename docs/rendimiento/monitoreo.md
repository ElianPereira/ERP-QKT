# Monitoreo y retención (Issue #543, PR 5)

## Retención (en el programador, sin pasos a mano)

| Tarea | Horario (Mérida) | Qué borra |
|---|---|---|
| `purgar_contadores` | cada hora | Contadores del rate limit y candados vencidos (`qkt_contador`). |
| `purgar_ejecuciones_cron` | 03:30 | `EjecucionCron` con más de 45 días (~700 filas al día). El vigilante solo mira las últimas 24 h. |
| `purgar_sesiones` (`clearsessions`) | 03:40 | Sesiones de Django ya vencidas (las vivas no se tocan). |

## Alertas en Railway (aprobadas por el propietario el 2026-12-17)

Railway solo pone *monitores* sobre bloques de métricas de servicio (CPU, memoria, disco, red); el p95 y los 5xx
quedan como bloques del tablero de observabilidad, sin alerta propia.

**Estado (2026-12-18): activos en producción.** El tablero de Observability de `production` tiene tres bloques de
métricas de servicio («Memoria del servicio web», «CPU del servicio web», «Memoria de Postgres»), cada uno con su
monitor. Railway avisa por correo y en la app al cruzar el umbral.

Railway solo cuelga monitores de bloques de métricas de servicio (`SERVICE_METRICS_ITEM`), no de bloques RailQL. Las
herramientas MCP de Railway no crean esos bloques; se crearon con la API GraphQL (`observabilityDashboardUpdate`, tipo
`SERVICE_METRICS_ITEM`, `measurements` `MEMORY_USAGE_GB`/`CPU_USAGE` y el id del servicio en `resourceIds`) y los
monitores con `create-monitor`. En la consola: Observability → *Add new item* → métricas del servicio → menú del bloque
→ monitor. Cambiar un umbral: menú del bloque → editar el monitor.

| Qué | Dónde | Umbral | Por qué |
|---|---|---|---|
| Memoria de `web` | monitor | > 1.5 GB | Hoy ~0.4 GB con gthread 4×2; >1.5 GB = fuga o picos sin reciclar. |
| CPU de `web` | monitor | > 3 vCPU | 4 procesos llenos ≈ 4 vCPU: el sitio está saturado. |
| Memoria de `Postgres` | monitor | > 1 GB | Hoy ~0.1 GB. |
| p95 por ruta, 5xx/min | tablero (RailQL sobre `http`) | — | Revisión visual tras cada pico. |
| Conexiones a Postgres | tablero | — | Con `CONN_MAX_AGE=60`, ~8 por réplica de `web` + programador. |

Monitor externo (fuera de Railway, **pendiente del propietario**): una prueba HTTP cada 5 min a
`https://quintakooxtanil.com/` y `https://erp.quintakooxtanil.com/admin/login/` (UptimeRobot o similar) que avise si
Railway entero cae, porque si Railway cae también caen sus propios avisos. Requiere una cuenta del propietario.
