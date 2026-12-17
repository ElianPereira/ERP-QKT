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

**Estado (2026-12-17)**: el tablero de producción ya tiene tres bloques RailQL («Memoria web», «CPU web», «Memoria
Postgres»). Railway no deja colgar un monitor de un bloque RailQL («Threshold monitors can only be created for
metric-based dashboard items») y ni su API pública ni su agente crean bloques de métricas de servicio, así que los
tres monitores se crean a mano en la consola: Observability → *Add new item* → bloque de métricas del servicio
(memoria o CPU) → menú del bloque → monitor, con los umbrales de la tabla. Requiere plan Pro.

| Qué | Dónde | Umbral propuesto | Por qué |
|---|---|---|---|
| Memoria de `web` | monitor | > 1.5 GB | Hoy ~0.4 GB con gthread 4×2; >1.5 GB = fuga o picos sin reciclar. |
| CPU de `web` | monitor | > 3 vCPU | 4 procesos llenos ≈ 4 vCPU: el sitio está saturado. |
| Memoria de `Postgres` | monitor | > 1 GB | Hoy ~0.1 GB. |
| p95 por ruta, 5xx/min | tablero (RailQL sobre `http`) | — | Revisión visual tras cada pico. |
| Conexiones a Postgres | tablero | — | Con `CONN_MAX_AGE=60`, ~8 por réplica de `web` + programador. |

Monitor externo (fuera de Railway): una prueba HTTP cada 5 min a `https://quintakooxtanil.com/` y
`https://erp.quintakooxtanil.com/admin/login/` (UptimeRobot o similar) que avise si Railway entero cae; requiere una
cuenta del propietario.
