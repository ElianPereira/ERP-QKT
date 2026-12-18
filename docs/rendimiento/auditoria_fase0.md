# Auditoría de rendimiento y escalabilidad — Fase 0 (solo medición)

Fecha: 2026-12-16. Alcance: nada de código de producción modificado, sin commit/push, sin tocar Railway ni producción.
Todas las cifras salen de mediciones LOCALES (ver §9 para las condiciones) o de la lectura del código (archivo:línea).
Lo que no se pudo medir está marcado como **NO MEDIDO**.

## 0. Resumen ejecutivo

1. **Cuello de botella nº 1: la caché de base de datos (`qkt_cache`) usada por el rate limit.** Cada petición a una ruta
   limitada hace ~10 sentencias SQL y 1 UPDATE en Postgres; con IPs distintas, además, un INSERT nuevo por petición.
   Con ~18,000 IPs distintas en 30 s la tabla pasa de `MAX_ENTRIES=10000`, entra el *cull*, y **se borró el candado anti-doble-cobro de
   Openpay (`pago_openpay_en_curso:`) y la caché del HTML legal** (comprobado, §4.3). Es un riesgo de dinero, no solo de rendimiento.
2. **Todo comparte los mismos 2 workers sync y la misma base.** Con tráfico público al máximo, la página del admin pasa de
   p50 29 ms a 70-160 ms y p95 de 35 ms a 350-880 ms (§9). El ERP SÍ se degrada, aunque no se cae.
3. **El HTML público es cacheable en un CDN casi tal cual**, con una excepción: `/cotizar/` pone cookie `csrftoken` por un
   `{% csrf_token %}` (cotizador/index.html:305) que solo usa un `fetch` (index.html:1962). Se resuelve con un endpoint que
   entregue el token (§1.3). La landing `/` no pone cookies; las páginas legales tampoco.
4. **No hay cabeceras `Cache-Control` en `/`, `/cotizar/`, `/api/cotizador/*` ni legales** (solo robots/sitemap 1 h y favicon 1 d). Todas
   salen con `Vary: Cookie` (lo provoca el gate TOTP, §3). Sin reglas de caché en Cloudflare, nada de esto se cachea.
5. **Capacidad medida (2 workers sync, máquina de 4 vCPU compartida con Postgres y wrk):** landing ~305 req/s, `/api/cotizador/productos/`
   ~460 req/s, legales ~650 req/s, `/cotizar/` ~975 req/s, PDF del portal ~11 req/s. Un sitio servido desde caché de borde elimina
   esencialmente toda esa carga de origen.
6. **Limpieza pendiente**: `operaciones_ejecucioncron` crece ~800 filas/día sin purga (~290k/año); `django_session` sin `clearsessions`;
   `qkt_cache` acumula filas expiradas hasta pasar el tope.

## 1. Rutas públicas: consultas, tiempo, peso, cookies, caché

Medición: `django.test.Client` + `CaptureQueriesContext`, Postgres 16 local, DEBUG=False, `X-Forwarded-Proto: https`, mediana de 8
corridas tras calentamiento, BD con 70 productos, 1 cotización. El tiempo local es solo orientativo (incluye sobrecarga del test client).

| Ruta | SQL | ms | KB | Cookies | Cache-Control | ¿Cacheable en CDN? |
|---|---:|---:|---:|---|---|---|
| `/` (landing, `comercial/views_portal.py:63`) | 10 | 23 | 66.7 | ninguna | ninguno | Sí (regla de caché) |
| `/cotizar/` (`views_cotizador.py:168`) | 0 | 17 | 102.7 | **csrftoken** | ninguno | No tal cual; sí con §1.3 |
| `/cotizar/gracias/` | 0 | 16 | 2.7 | ninguna | ninguno | **No** (la query `?portal=` lleva token del cliente) |
| `/api/cotizador/productos/?servicio=EVENTO` | 12 | 20 | 15.8 | ninguna | ninguno | Sí, TTL corto (60-300 s) |
| `/api/cotizador/productos/?servicio=PASADIA` | 15 | 21 | 8.2 | ninguna | ninguno | Sí, TTL corto |
| `/api/cotizador/habitaciones/` | 13 | 20 | 0.2 | ninguna | ninguno | Sí, TTL corto |
| `/api/cotizador/paquetes-evento/?personas=50` | 15 | 23 | 0.4 | ninguna | ninguno | Sí, TTL corto (clave incluye `personas`) |
| `/api/cotizador/total/?...` | 15 | 21 | 0.3 | ninguna | ninguno | Con cuidado: depende de fecha/descuentos; TTL 30-60 s o no |
| `/api/disponibilidad/?fecha=` | 13 | 20 | 0.1 | ninguna | ninguno | TTL muy corto (30 s); la reserva revalida |
| `/api/fechas-ocupadas/` | 13 | 19 | 0.1 | ninguna | ninguno | TTL corto (60 s) |
| `/aviso-de-privacidad/`, `/terminos-y-condiciones/`, `/politica-de-cancelacion/`, `/reglamento/` (`legal/views.py:43`) | 2 | 17-28 | 15-31 | ninguna | ninguno | Sí (TTL 5-60 min; ver nota) |
| `/mi-evento/` (acceso) | 11 | 30 | 4.7 | **csrftoken** | ninguno | No (formulario + rate limit) |
| `/mi-evento/<token>/` | 32 | 56 | 17.5 | **csrftoken** | ninguno | **NUNCA** |
| `/mi-evento/<token>/cotizacion.pdf` | 20 | 285 | 48 | — | `private, no-store` (views_portal.py:454,485,528) | **NUNCA** |
| `/robots.txt`, `/sitemap.xml` | 0 | ~26* | 0.1-0.5 | ninguna | max-age=3600 | Sí |
| `/favicon.ico` | 0 | ~26* | 29.7 | ninguna | max-age=86400 | Sí |
| `/static/css/qkt_ui.css` (WhiteNoise) | 0 | ~26* | 51 | ninguna | `max-age=60, public` | Sí (ya) |

\* Incluye la sobrecarga del test client; con `wrk` robots.txt rinde 5,413 req/s y un estático 7,375 req/s sobre 2 workers (el stack de middleware con
0 consultas es barato).

Detalle de los SQL:
- `/`: 5 consultas `ImagenLanding` (una por sección + galería, `views_portal.py:72-78`), 1 de categorías de galería, `EspacioLanding`,
  `TestimonioLanding`, `PreguntaFrecuente`. Sin `select_related` ni caché. Contenido que cambia solo cuando el propietario edita el admin.
- `/api/cotizador/*`: 1-3 SQL propias + **~10 SQL del rate limit sobre `qkt_cache`** (ver §4). Es decir, ~80 % del costo SQL de esas APIs es el rate limit.
- Legales: 1 SQL del documento vigente + 1 de `qkt_cache` (HTML en caché). Sin `Cache-Control`, sin `ETag`.
- Todas las respuestas llevan `Vary: Cookie` (ver §3) y `X-Correlation-ID` (único por petición; un CDN que lo respete como parte de la clave no lo hace; no es parte de la clave).
- Peso: ningún `GZipMiddleware` (settings.py:121-137). La landing son 66.7 KB y el cotizador 102.7 KB sin comprimir desde el origen. NO MEDIDO si el edge
  de Railway comprime. Con Cloudflare por delante lo comprime él (Brotli).

### 1.3 Cómo hacer cacheable el cotizador

El token CSRF se usa solo en `cotizador/index.html:1962-1965` (`document.querySelector('[name=csrfmiddlewaretoken]').value` → cabecera `X-CSRFToken`
del `fetch` a `/cotizar/enviar/`). El HTML con el token incrustado **no puede cachearse**: el token se enmascara por respuesta y el valor de otro
visitante no coincide con la cookie del tuyo (403), y Cloudflare por defecto no cachea respuestas con `Set-Cookie`.

Propuesta (cambio de app, pequeño):
1. Quitar `{% csrf_token %}` de `index.html:305` y `index.html` queda sin `Set-Cookie`.
2. Nuevo endpoint `GET /api/cotizador/csrf/` (`@ensure_csrf_cookie` + `JsonResponse({'token': get_token(request)})`, `Cache-Control: no-store`,
   rate limit propio) que el JS llama **al enviar** (o al cargar la página, en paralelo) y usa para el header. La cookie la pone ese endpoint, que no se cachea.
3. Con eso `/cotizar/` queda cacheable con `Cache-Control: public, max-age=300, s-maxage=3600` (la lógica de precios y disponibilidad es 100 % por API).
4. Alternativa más simple y común: dejar `cotizador_enviar` sin CSRF clásico y proteger con rate limit + Turnstile de Cloudflare. Se descarta salvo que el propietario lo decida: revierte la orden SEC-CSRF-001.

Para `/` (landing): sin cookies, sin CSRF → solo falta `Cache-Control` y una regla de caché; hay que invalidar (purga) cuando el admin cambie imágenes/testimonios/FAQ
(o aceptar TTL de 5-10 min).

Legales: el HTML ya se cachea en servidor por hash de contenido (legal/views.py:65-72). Para el CDN, TTL corto (5-10 min) y purga al publicar versión. Ojo con la regla de
negocio "servir contenido obsoleto es justo lo que no puede pasar": usar TTL ≤ 5 min o purga por URL desde el deploy (el seed corre en cada arranque).

## 2. Rutas con datos personales o dinero: NUNCA cachear

- `/mi-evento/*` completo (portal: token en la ruta, nombres, saldos, contratos, facturas, firma, pago Openpay, 3DS, fichas Paynet) y `/mi-evento/pagar/<token>`.
- `/admin/*`, `/admin/archivo/...` (descarga de archivos privados), `/admin/login/`, `/admin/2fa/*`, `/csp-report/`, `/legal/arco/<id>/identificacion/`.
- Cualquier POST: `/cotizar/enviar/` (crea cliente+cotización y devuelve `portal_url` con token), `/api/whatsapp/webhook/`, `/pagos/openpay/webhook/`,
  `/api/contabilidad/estados-cuenta/correo/`, `/api/nomina/sync-jibble/`.
- `/cotizar/gracias/?portal=<url con token>`: la URL completa lleva el token del portal (views_cotizador.py:1224-1240). Regla de bypass para esa ruta, o ignorar query = no.
- `/cotizacion/<id>/pdf`, `/contrato/...`, `/producto/<id>/ficha/`, plan de pagos, lista de compras (internos con login).
- `/api/cotizador/total/` solo con precaución: no tiene datos personales, pero devuelve el precio con descuentos que dependen de la fecha. Si se cachea, la clave debe incluir toda la query y TTL ≤ 60 s.
- Regla general en Cloudflare: **lista blanca** de rutas cacheables (`/`, `/cotizar/`, `/aviso-de-privacidad/`…, `/api/cotizador/productos|habitaciones|paquetes-evento|fechas-ocupadas/`, `/robots.txt`, `/sitemap.xml`, `/favicon.ico`, `/static/*`) y todo lo demás bypass. Nunca una regla "cache everything".

## 3. Middleware y context processors por petición

Orden real (settings.py:121-137) y qué cuesta a una petición anónima SIN cookie de sesión (medido: 0 consultas en `/robots.txt` y `/cotizar/`):

| Pieza | Qué hace | Costo anónimo | Con sesión (admin/portal) |
|---|---|---|---|
| `CorrelationIdMiddleware` (middleware.py:74) | uuid4 + ContextVar + cabecera | ~µs | igual |
| `SecurityMiddleware` | redirect SSL/HSTS | ~µs | igual |
| `PublicSecurityHeadersMiddleware` (middleware.py:197) | CSP/Permissions-Policy por ruta (`replace` de cadenas si hay `META_PIXEL_ID`) | ~µs | igual |
| `WhiteNoiseMiddleware` | estáticos | dict lookup | igual |
| `SessionMiddleware` | carga sesión si hay cookie | 0 SQL sin cookie | 1 SELECT `django_session` + 1 UPDATE/INSERT por petición (`SESSION_SAVE_EVERY_REQUEST=True`, settings.py:69) |
| `CsrfViewMiddleware` | set cookie solo si la vista toca el token | — | — |
| `AuthenticationMiddleware` + `OTPMiddleware` | usuario lazy | 0 SQL | 1 SELECT auth_user (+1 `otp_totp_totpdevice` si superusuario) |
| `SuperuserTOTPGateMiddleware` (middleware.py:244) | toca `request.user.is_authenticated` en TODA petición | marca la sesión como "accedida" → **añade `Vary: Cookie` a todas las respuestas, incluida la landing** | 1-2 SQL extra para superusuarios |
| `AuthorizationAuditMiddleware` (middleware.py:279) | log si 403 | ~µs | igual |
| `MessageMiddleware` | storage lazy | 0 SQL | cookie/sesión solo si hay mensajes |
| ctx proc `session_idle`, `version_estaticos` | settings | ~µs | igual |
| ctx proc `salud_programador` (context_processors.py:27) | **solo si superusuario en `/admin/`** → 1-2 SELECT a `operaciones_ejecucioncron` en cada página del admin | 0 (corta antes) | +1-2 SQL por página |

Medido en el admin (Postgres local, tablas casi vacías): `/admin/` y `/admin/comercial/cotizacion/` = 16-17 SQL, 16-27 ms para staff y superusuario con TOTP.
Conclusión: el stack de middleware **no es un problema para tráfico anónimo**; el costo de una petición anónima lo marcan las consultas de la vista y el rate limit.
Un solo ajuste de higiene: el gate TOTP debería comprobar primero `request.path.startswith('/admin/')` antes de tocar `request.user` (hoy `usuario.is_authenticated` se evalúa antes de mirar la ruta,
aunque `and` corta después), lo que quita `Vary: Cookie` de las rutas públicas. Es una condición de orden, mismo comportamiento.

## 4. Rate limiting (`core_erp/ratelimit.py`)

### 4.1 Escrituras por petición
`rate_limit` → `_contar` (ratelimit.py:50-73): `cache.add` + `cache.get` + `cache.set` sobre `DatabaseCache`. Secuencia SQL medida (petición en estado estable de una IP ya vista):
`SELECT COUNT(*)`, `BEGIN`, `SELECT key,expires`, **`INSERT` que falla** (el `add` de Django hace INSERT aunque la clave exista y vigente; `IntegrityError`, `ROLLBACK`),
`SELECT key,value,expires`, `SELECT COUNT(*)`, `BEGIN`, `SELECT`, **`UPDATE`**, `COMMIT` = ~10 sentencias y 1 UPDATE efectivo por petición limitada. Con IP nueva: `COUNT`+`SELECT`+`INSERT` + `SELECT`.
- Consecuencia 1: en el log de Postgres local se acumularon **10,661 errores "duplicate key value violates unique constraint"** en pocos minutos de prueba. En Railway eso es ruido de log y trabajo inútil.
- Consecuencia 2: `SELECT COUNT(*) FROM qkt_cache` en cada `set` (cada petición hace 2); costo O(filas ≤ 10,000+).
- Consecuencia 3: el número de rutas limitadas: cotizador APIs (60/min/IP, 6 rutas), `cotizador_enviar` (10/min), portal (acceso 20, evento 10, pdfs 10, privacidad 10), webhooks (WhatsApp 300/min, Openpay, Jibble), login. `/` y legales NO tienen rate limit.
- Efecto medido sobre capacidad: `api/cotizador/productos` 460 req/s con caché en BD vs 645 req/s con caché en memoria (+40 %), mismas condiciones.

### 4.2 Impacto a miles de peticiones/s
Cada petición limitada escribe en Postgres (WAL + vacuum de una tabla de alta rotación: 10,596 tuplas muertas tras la prueba). A 1,000 req/s a rutas limitadas serían ~1,000 UPDATE/s + 1,000 INSERT fallidos/s sobre
una sola tabla, además de lo que haga el ERP. La contención es por fila (una por IP), no global, pero sí hay `COUNT(*)` global. Y el worker sync está bloqueado mientras tanto.

### 4.3 Efecto lateral grave: culling borra el candado de Openpay
`CACHES` (settings.py:236-246): `MAX_ENTRIES=10000`, `CULL_FREQUENCY=4`. El *cull* de Django borra primero lo expirado y, si sigue sobre el tope, **un cuarto de las claves por orden alfabético de `cache_key`**.
Probado en local: se escribió `pago_openpay_en_curso:test` (comercial/views_openpay.py:219, candado anti-doble-cobro) y se enviaron ~18,000 peticiones desde IPs aleatorias a una API limitada durante 30 s.
Resultado: `lock presente tras carga: None` y `legal:doc:*` cero filas. Es decir, **un pico de tráfico público (o un barrido de bots) puede borrar el candado de pagos mientras alguien paga**. Misma tabla para
candados, caché de documentos y contadores = mala mezcla. Solución en §10 (c): separar cachés (rate limit/candados no deben compartir tabla con contadores de tráfico público, ni depender de ella).

### 4.4 Cómo obtiene la IP
`_client_ip` (ratelimit.py:19-47): con `ERP_RATELIMIT_PROXIES=1` (settings.py:20) toma la entrada de `X-Forwarded-For` contando 1 desde la derecha (la que añadió el edge de Railway). Hoy es correcto porque el DNS NO pasa por Cloudflare.
**Si se activa el proxy de Cloudflare (nube naranja):** la cadena pasa a `cliente, IP_de_Cloudflare` (más lo que añada Railway); con valor 1 la IP que verá el rate limit será una IP de Cloudflare compartida por miles de personas → todas comparten el mismo bucket → **429 masivos a usuarios legítimos y el rate limit de login del admin inservible**. Hay que:
- subir `ERP_RATELIMIT_PROXIES` a 2 (verificar primero con un endpoint de eco cuántas entradas llegan a Django: NO MEDIDO, depende de cómo Railway reescribe XFF), o
- leer `CF-Connecting-IP` (ver también rangos publicados por Cloudflare en https://www.cloudflare.com/ips/). Pero el origen sigue accesible por `erp-qkt.up.railway.app` (ALLOWED_HOSTS lo incluye, CLAUDE.md 2026-10-24), así que `CF-Connecting-IP` es falsificable directo contra Railway: solo confiar en él junto a un secreto de origen (cabecera que Cloudflare inyecta con una Transform Rule y el middleware valida) o conservar el conteo posicional de XFF.
- Los usuarios detrás de un NAT grande (celulares CGNAT, WiFi de oficina) comparten IP: 60 req/min por IP en las APIs del cotizador puede ser poco (el cotizador hace varias llamadas por interacción). Con CDN en el medio la mayoría de esas llamadas ni llegan al origen.
- El webhook de WhatsApp tiene 300/min por IP (views_whatsapp.py:149): Meta envía desde pocas IPs; un pico de mensajes por una campaña puede devolver 429 a Meta (que reintenta). NO MEDIDO.

## 5. Base de datos y conexiones

- `DATABASES` (settings.py:217-224): `dj_database_url.config(conn_max_age=500)`; **`CONN_HEALTH_CHECKS` no está activado**, sin pool (driver `psycopg2-binary`, requirements.txt; el pool nativo de Django 6 exige psycopg 3).
- Con sync workers, cada worker mantiene 1 conexión persistente (500 s). Con `--workers W --threads T` (gthread) cada hilo mantiene la suya: **W×T conexiones**. Ejemplos: hoy 2; 4×4 = 16; 4 réplicas × 4×4 = 64.
  `max_connections=500` alcanza cómodamente, pero ojo con los demás consumidores: servicio Programador (cron cada 5 min arranca un proceso Django que abre su conexión), hilos del agente de WhatsApp (services_agente.py:577, uno por conversación, sin tope, cada uno abre y cierra su conexión) y el hilo de estados de cuenta por correo (services_estados_correo.py:131).
- `--max-requests 1000` con jitter 100 (Dockerfile:59-66): a 300 req/s por worker se recicla cada pocos segundos; cada reciclaje cierra la conexión y reabre otra. En las pruebas con gthread aparecieron `Socket errors: read 24-132` por ese reciclaje bajo carga. Para tráfico público alto conviene subirlo o quitarlo (la memoria 400-500 MB indica que no hay fuga grave; WeasyPrint sí infla memoria, ver §6).
- Sin PgBouncer: si se multiplican réplicas/hilos conviene un pooler (transaction pooling es incompatible con `SET`s de sesión y cursores server-side; Django ok en general). Alternativa: psycopg 3 + `OPTIONS: {'pool': True}`.
- Postgres pequeño local (tablas vacías): las consultas son ~1 ms; en producción con más datos las 10 de la landing deberían seguir siendo baratas, pero **NO MEDIDO contra producción**.

## 6. Trabajo pesado dentro de peticiones

| Qué | Dónde | Costo | Problema |
|---|---|---|---|
| PDF WeasyPrint en el portal (cotización, plan de pagos, contrato, guía, factura) | views_portal.py (`portal_descargar_*`, `@rate_limit` 10/min/IP) | **~180 ms CPU, p50 1.75 s a 20 conc., 11 req/s en 2 workers** (medido en `cotizacion.pdf`) | bloquea un worker sync entero; 2 clientes descargando PDF a la vez = 100 % de la capacidad. Memoria alta por render |
| PDF en el admin (cotización, contrato, reportes, nómina, recibos, cierre) | comercial/views.py, reportes/views.py, `core_erp/documentos.py` | 0.2-2 s según reporte | comparte workers con el público |
| `cotizador_enviar` → `alertar_equipo_nueva_cotizacion` + `notificar_cotizacion` | views_cotizador.py:571-605, 522-538; comunicacion/services_notificaciones.py:115,754 | ≥2 correos Brevo (HTTP, sin timeout propio de anymail visible) y 2-3 WhatsApp Graph (timeout 8 s, services.py:27) **síncronos antes de responder** | peor caso 8 s × N llamadas con el worker ocupado. NO MEDIDO (sin credenciales). Es la ruta más cara de todo el flujo público |
| Pago Openpay del portal | views_openpay.py:131; services_openpay.py:425,512,587,628 | `requests.post` con timeout 20 s | un cobro lento retiene un worker hasta 20 s |
| Webhook WhatsApp → agente | views_whatsapp.py:152-184; services_agente.py:577 | el webhook responde rápido, pero lanza un **hilo daemon sin tope** por conversación que llama a Anthropic (timeout 60 s, `max_retries=2`, services_agente.py:1049) | en una campaña con muchos mensajes simultáneos: cientos de hilos, cada uno con su conexión Postgres y memoria; compiten por el GIL con los workers web |
| Estado de cuenta por correo | services_estados_correo.py:131 | hilo daemon | idem, volumen bajo |
| Cron "Programador" | core_erp/programador.py (41 tareas, 5 min) | proceso aparte | corre en otro servicio; golpea la misma BD |

## 7. Estáticos e imágenes

- `STORAGES['staticfiles']` = `whitenoise.storage.CompressedStaticFilesStorage` (settings.py:543): **comprime pero NO pone hash en el nombre**. WhiteNoise sirve con `Cache-Control: max-age=60, public` (medido en `/static/css/qkt_ui.css`). Es la razón del parche `?v=<commit>` en `static_v` (CLAUDE.md 2026-09-26).
  Pasar a `CompressedManifestStaticFilesStorage` daría nombres con hash y `max-age=31536000, immutable`. Riesgo: referencias a estáticos inexistentes en plantillas pasan de silencio a error en `collectstatic`/render (probar en CI). Con Cloudflare delante, `max-age=60` + "Edge TTL" por regla también sirve.
- Las páginas públicas casi no usan `/static`: la landing y el cotizador llevan CSS/JS inline; solo el favicon (max-age 1 d) y, en el portal, `logo.png` y `static/img/pagos/*.png` (portal/evento.html). El peso real está en HTML (66-103 KB) y en imágenes.
- Fuentes: `fonts.googleapis.com` (Cormorant Garamond + IBM Plex Sans, `display=swap`, landing y cotizador) y `cdn.jsdelivr.net` (flatpickr, cotizador). Dependencia externa de terceros en el camino crítico, pero no carga el origen. Existe `static/fonts/` propio (los contratos lo usan); autohospedar quita 2 saltos de DNS/TLS.
- Imágenes de la landing: todas son `background-image: url(...)` desde `media.quintakooxtanil.com` (R2 público), sin `<img>`, sin `srcset`, **sin `loading="lazy"`** (los slides de la galería, index.html:450, se descargan todos al cargar). El filtro `cldn` es no-op (`comercial/templatetags/cloudinary_opt.py:22-23`) → se sirve el archivo ORIGINAL subido (el sufijo `:1920` no hace nada). Tamaño real por imagen: **NO MEDIDO** (R2 no es accesible desde aquí). Estas descargas NO pasan por Railway (van a R2), así que no cargan al ERP, pero sí afectan la experiencia de 10,000 usuarios y el costo de R2/egress.
  Acciones: generar variantes (Cloudflare Images/Polish o variantes al subir), `<img loading="lazy" srcset>` o `background-image` con `image-set`, y que la primera pantalla (hero) sea la única eager.
- Sin `GZipMiddleware`: JSON/HTML salen sin comprimir desde el origen (el CDN lo hace en el borde).

## 8. Crecimiento de tablas

| Tabla | Crecimiento | ¿Purga? |
|---|---|---|
| `operaciones_ejecucioncron` | tareas `cada(5/10/15)` ≈ **800 filas/día** (~290k/año), con campo `salida` de hasta 5,000 car. + `error`; hoy 39k (dato del propietario) | **No hay** (grep sin resultados). Índice `(tarea,-programada_para)` ayuda a la consulta del vigilante, pero la tabla y su `salida` solo crecen. Retención sugerida 30-60 días en una tarea del programador |
| `qkt_cache` | una fila por (ruta, IP, ventana) y cada una vive 2×window | Sin limpieza propia: las expiradas solo se borran al superar 10,000 filas (`_cull`). Medido: 8,059 filas, 5.3 MB, 10,596 tuplas muertas tras ~100k peticiones de prueba. Con un pico de miles de IPs, `_cull` corre en CADA `set` mientras estés sobre 10k (DELETE + posible borrado de 25 %) |
| `django_session` | 1 fila por login de admin/portal; con `SESSION_SAVE_EVERY_REQUEST=True` se reescribe en cada petición autenticada | **No hay `clearsessions`** (grep). Crecimiento lento (personal interno), pero conviene programarlo |
| `comunicacion_mensajewhatsapp`, conversaciones | cada mensaje | Sí: `purgar_conversaciones_whatsapp` (1/2/5 años) |
| `comunicacion_comunicacioncliente`, `AceptacionLegal`, `LeadEvento`, `EventoVenta`, `EventoConversion`, `OpenpayTransaccion`, `CfdiSAT`, `AbonoIdentificado`, `Pendiente`, `Hallazgo`, `LogEntry` (admin) | por evento de negocio | Sin retención automática; volumen proporcional a ventas/clientes (no a visitas). `AceptacionLegal` y `Lead`/cotización sí crecen por cada solicitud del cotizador: un pico con bots puede generar miles de `Cliente`+`Cotizacion`+`AceptacionLegal`+correos reales (ver §10 anti-bots: Turnstile) |
| `RespuestaBloqueada`, `PreguntaSinRespuesta` | por turno del agente | sin retención |

## 9. Prueba de carga LOCAL

**Entorno (honesto):** PostgreSQL 16 local (no 17), misma máquina que gunicorn y que la herramienta de carga (`wrk`; `locust` instalado pero no se usó porque el generador en Python era el límite),
4 vCPU / 16 GB, Python 3.13 (el Dockerfile usa 3.12), `DJANGO_DEBUG=False`, BD con 70 productos/1 cotización. **Las cifras NO son comparables con Railway** (vCPU, red y latencia a Postgres distintas): sirven para comparar
configuraciones entre sí y para ver proporciones. Nunca se tocó producción ni dominios reales (Host header sintético + `X-Forwarded-Proto`). Rate limit: cada petición de `wrk` lleva una IP aleatoria en `X-Forwarded-For`
(simula miles de clientes distintos; con una sola IP se dispara el 429 en 60 req/min). Admin: usuario staff (sin TOTP; un superusuario añade 1 SQL), pidiendo `/admin/comercial/cotizacion/` y `/admin/comercial/producto/` cada 0.2 s DURANTE la carga pública.
50 conexiones concurrentes, 20 s por prueba. Scripts en el scratchpad (`run.sh`, `rand.lua`, `admin_timer.py`), fuera del repo.

### 9.1 Capacidad por configuración (req/s; latencia p50 / p90 de la ruta pública)

| Ruta | A: 2 sync (config actual) | B: 4 workers × 4 hilos gthread | C: A con caché en memoria (sin costo de `qkt_cache`) |
|---|---|---|---|
| `/` (10 SQL) | 307 req/s · 144 / 211 ms | 389 · 130 / 301 ms | 305 · 142 / 224 ms |
| `/cotizar/` (0 SQL) | 974 · 45 / 240 ms | 1,129 · 38 / 117 ms | 942 · 42 / 306 ms |
| `/api/cotizador/productos/?servicio=EVENTO` | 460 · 88 / 185 ms | 782 · 64 / 125 ms | 645 · 53 / 421 ms |
| `/aviso-de-privacidad/` | 651 · 55 / 328 ms | 998 · 48 / 86 ms | 753 · 41 / 543 ms |

Notas: la landing está limitada por CPU de renderizado de plantilla + 10 SQL (no por la caché). B mejora 25-70 % pero con 4 vCPU compartidas la ganancia está acotada; en Railway depende de los vCPU del plan.
B generó algunos `Socket errors: read` (24-132 por prueba) atribuibles al reciclaje de `--max-requests 1000`. Otras mediciones (A): `/robots.txt` 5,413 req/s; estático WhiteNoise 7,375 req/s; `/mi-evento/` 1,033 req/s;
`/mi-evento/<token>/` 142 req/s (20 conc., p50 139 ms, 32 SQL); `cotizacion.pdf` 11 req/s (p50 1.75 s). Un solo IP contra la API: 704 req/s, de las cuales 10,468/10,569 fueron 429 (el 429 también cuesta ~10 SQL: el contador se incrementa aun rechazando).

### 9.2 ¿El tráfico público degrada al ERP? (tiempo de la página del admin, p50 / p95 en ms)

Admin sin carga: `/admin/comercial/cotizacion/` **29 / 35**, `/admin/comercial/producto/` 63 / 73 (24 muestras).

| Carga pública simultánea | Config | cotización p50 / p95 | producto p50 / p95 |
|---|---|---|---|
| `/` (50 conc.) | A (2 sync) | 158 / 264 | 189 / 271 |
| `/` | B (4×4) | 74 / 385 | 219 / 501 |
| `/cotizar/` | A | 74 / 353 | 100 / 599 |
| `/cotizar/` | B | 143 / 477 | 367 / 910 |
| API productos | A | 104 / 185 | 151 / 521 |
| API productos | B | 142 / 610 | 283 / 856 |
| Legal | A | 70 / 883 | 110 / 407 |
| Legal | B | 267 / 618 | 305 / 917 |

**Conclusión:** sí hay degradación. Con carga saturante el admin pasa de ~30 ms a 70-270 ms (p50) y p95 de 35 ms a 350-910 ms; ninguna petición del admin falló. Más hilos no aísla: el pool de workers y Postgres siguen compartidos
(en B los p50 del admin incluso empeoran en algunos casos). Lo único que protege al ERP es que la carga pública NO llegue al mismo origen (CDN) y/o que el público corra en otro servicio con su propio pool (§10).
Caveat: wrk con 50 conexiones persistentes y sin pausa es una carga más agresiva que usuarios reales; el valor está en la proporción, no en el valor absoluto.

### 9.3 Qué NO se midió
Producción (ni hay acceso: instrucción expresa), p95 de Railway, R2, Brevo/Meta/Openpay/Anthropic (sin credenciales; no se hicieron llamadas externas), tráfico real de 10,000 usuarios (se extrapola, ver abajo), `cotizador_enviar` (POST con efectos), `max_connections`
real bajo carga.

### 9.4 Extrapolación (con cautela)
10,000 personas "a la vez" no son 10,000 req/s: son ~10,000 cargas de página en un minuto ≈ 170 páginas/s, cada una con ~1 HTML + 3-6 llamadas API. Contra el origen actual (2 workers; ~300 req/s para landing, ~460 para APIs en esta máquina) eso saturaría el origen
(≈170 landings/s + ≈800 API req/s) y, por la cola del worker sync, el admin sufriría de forma visible; con Cloudflare cacheando `/`, `/cotizar/`, legales y las 4 APIs de catálogo el origen vería solo la tasa de revalidación (unas pocas req/s), dejando para el origen únicamente
`cotizador_enviar`, `api/cotizador/total`, `api/disponibilidad` y el portal.

## 10. Recomendaciones priorizadas

Escala: Impacto (A/M/B) · Esfuerzo (S: horas, M: 1-3 días, L: >3 días) · Riesgo (b/m/a).

### (a) Borde Cloudflare (lo configura el propietario en el panel)
1. **Poner `quintakooxtanil.com` (apex y `www`) detrás del proxy** y crear Cache Rules con lista blanca de rutas (§2). Impacto A · Esfuerzo S · Riesgo m. Prerrequisitos obligatorios EN ORDEN: (i) cambiar `ERP_RATELIMIT_PROXIES`/lectura de IP (§4.4) ANTES de activar la nube naranja, (ii) la app debe emitir `Cache-Control` en esas rutas (§b-1). `erp.quintakooxtanil.com` conviene dejarlo en DNS-only o con proxy pero cache bypass total (el beacon de Web Analytics ya se inyecta ahí según middleware.py:171-175, lo que sugiere que erp. ya pasa por Cloudflare: **verificar**, NO MEDIDO).
2. **Reglas**: bypass `/admin*`, `/mi-evento*`, `/api/whatsapp*`, `/pagos*`, `/cotizar/enviar*`, `/cotizar/gracias*`; cache `/` (edge TTL 5-10 min), `/cotizar/` (cuando §b-2 esté hecho), legales (5 min), `/api/cotizador/productos|habitaciones|paquetes-evento|fechas-ocupadas` (60-300 s, query string en la clave), robots/sitemap/favicon.
3. **WAF + Turnstile** en `/cotizar/enviar/` (cada envío crea Cliente+Cotización+correos+WhatsApp reales; un pico de bots es costo y spam real) y rate limiting de borde por IP en `/api/*` y `/mi-evento*` (antes de llegar a Railway). Impacto A · S · b. Bot Fight Mode / Super Bot Fight para escáneres (ya hubo barridos de 250 rutas, CLAUDE.md 2026-11-13).
4. Compresión Brotli y HTTP/3 (automático al proxear). "Always Online" no sustituye lo anterior. Opcional: Polish/Mirage/Images o Cloudflare Images para la galería (§7).
5. Purga de caché al desplegar y al publicar un documento legal (API de purga o regla por URL) — hoy el propietario edita imágenes/FAQ/legales en el admin y espera verlo ya.

### (b) Cambios de app (Fase 1 sugerida)
1. **Cache-Control en vistas públicas** (`landing_publico`, `cotizador_publico`, `documento_publico`, APIs de catálogo): `public, max-age=60, s-maxage=300` + `Vary` sin `Cookie`. Y quitar `Vary: Cookie` de rutas públicas reordenando la condición del gate TOTP (§3). Impacto A · S · b.
2. **Cotizador cacheable**: endpoint de token CSRF (§1.3) y eliminar `{% csrf_token %}` del HTML. Impacto A · S-M · m (hay que probar el flujo completo de envío con y sin cookies).
3. **Rate limit fuera de Postgres o más barato**: (i) pasarlo a una caché en memoria por proceso o a Redis (el comentario de settings.py:231 ya lo anticipa), (ii) si se queda en BD, escribir una sola vez (`INSERT … ON CONFLICT DO UPDATE SET n=n+1 RETURNING n` en una tabla propia con un solo statement, o `cache.incr` real) y NO contar peticiones rechazadas, (iii) no aplicar rate limit a rutas ya cacheadas por CDN. Impacto A · M · m. **Prioridad máxima: separar el candado de Openpay y la caché legal de los contadores** (§4.3): candado en una tabla/clave que no se pueda culling-ear, p. ej. `select_for_update` sobre la cotización o tabla `LockPago` propia; caché de documentos en memoria. Impacto A (dinero) · S · b.
4. **Landing**: cachear en servidor el contexto/HTML (clave por `max(updated_at)` o invalidación por señal al guardar `ImagenLanding/Testimonio/Espacio/PreguntaFrecuente`) y reducir las 10 SQL; `select_related`. Impacto M · S · b.
5. **Sacar el trabajo lento de la petición**: `cotizador_enviar` (correos+WhatsApp) a `on_commit` + hilo o cola; PDFs del portal con caché por hash de contenido (guardar en R2 privado/archivos) en vez de regenerar; cola con límite para los hilos del agente de WhatsApp (pool fijo, p. ej. 4-8). Impacto A · M-L · m.
6. **Estáticos con hash** (`CompressedManifestStaticFilesStorage`) o TTL largo vía CDN; `GZipMiddleware` por si no hubiera CDN (bajo costo de CPU en 66-103 KB… ojo CPU: preferible en borde). Impacto B-M · S · b-m.
7. Imágenes: variantes responsivas + `loading="lazy"`, reactivar un `cldn` real (Cloudflare Images o procesar al subir) (§7). Fuentes autohospedadas. Impacto M (UX/costo R2) · M · b.
8. Retención: tarea del programador `purgar_ejecuciones_cron` (>45 días), `clearsessions` semanal, y `purga_cache` de `qkt_cache` expirada. Impacto B-M · S · b.

### (c) Base de datos
1. Activar `CONN_HEALTH_CHECKS=True`; ajustar `CONN_MAX_AGE` al número de hilos. Considerar psycopg 3 + pool nativo de Django o PgBouncer si suben réplicas/hilos. Impacto M · S-M · m.
2. Vigilar `qkt_cache`: `VACUUM`/autovacuum agresivo si se queda en BD (alta rotación); bajar `fillfactor` o moverla a `UNLOGGED` (no hay en `CREATE TABLE` de Django; se puede con SQL en una migración) — solo si no se mueve a Redis. Impacto M · S · m.
3. Índices: ninguna consulta pública sin índice se detectó con los datos de prueba; **verificar en producción con `EXPLAIN`** sobre `ImagenLanding(seccion, activo)`, `Producto(visible_cotizador, cotizador_*)` y `PortalCliente(token)` (único ya existe). NO MEDIDO con datos reales.
4. Réplica de lectura de Postgres para el servicio público (si se separa, §d-2), o al menos un usuario de BD de solo lectura con límite de conexiones para el servicio público.

### (d) Infraestructura Railway
1. **Más workers/hilos**: pasar de `--workers 2` sync a `gthread` (ej. 3-4 workers × 4 hilos) mejoró 25-70 % en pruebas locales; la ganancia real depende de los vCPU del plan (ver el plan de Railway; el propietario lo preguntó antes). Subir `--max-requests` (o quitarlo) para no reciclar workers a diario ritmo. Impacto M · S · b.
2. **Separar el servicio público del ERP** (mismo repo/imagen, 2 servicios): servicio `publico` (apex + `www`: landing, cotizador, API, legales, portal) con su propio pool de workers, escalable a N réplicas y sin acceso a `/admin/`; servicio `erp` (`erp.` : admin, PDFs, programador, webhooks internos). Cambios: variable `ERP_SERVICIO` que elige URLconf y ALLOWED_HOSTS, proveer a ambos la misma BD (o réplica de lectura para el público). **Dudas a resolver antes**: a qué host apuntan hoy los webhooks de Meta/Openpay y el `ERP_PORTAL_URL` (CLAUDE.md dice que el portal vive en `quintakooxtanil.com/mi-evento/`); el portal escribe (pagos, firma) y debería ir en el servicio público o en el ERP según el volumen esperado. Impacto A · L · m-a.
3. Réplicas múltiples exigen que el rate limit y los candados NO dependan de memoria por proceso (ya están en BD; si se pasan a Redis, provisionarlo en Railway) y que `--preload` + migraciones en el `CMD` (Dockerfile:56-58) corran solo en un servicio (con 2+ réplicas simultáneas `migrate` en cada arranque es una carrera).
4. Memoria: 400-500 MB con 2 workers; WeasyPrint (PDF) puede inflar. Con 4 workers ~1 GB + hilos del agente. Revisar el límite del plan.
5. Cron/Programador en servicio aparte (ya lo está) pero comparte BD: verificar que sus consultas pesadas (SAT, marketing, snapshots) no coincidan con picos.

### (e) Monitoreo y alertas
- Dashboard de Railway (CPU, memoria, req/s, p95/p99, 5xx) con alertas: p95 > 1 s, 5xx > 1 %, memoria > 80 %, CPU > 70 % sostenido, conexiones Postgres > 60 %.
- Postgres: `pg_stat_statements` (top consultas por tiempo, en particular `qkt_cache`), `pg_stat_activity` (conexiones), tamaño y tuplas muertas de `qkt_cache`/`operaciones_ejecucioncron`.
- Cloudflare Analytics: tasa de aciertos de caché (objetivo > 90 % en `/` y legales), top rutas al origen, eventos de WAF/rate limit/Turnstile.
- Monitor externo sintético (UptimeRobot/Better Stack/Cloudflare Health Checks) a `/`, `/cotizar/`, `/api/cotizador/productos/?servicio=EVENTO` y al login del admin (tiempo de respuesta).
- Alerta propia (ya existe el vigilante del programador) si una vuelta se retrasa > 10 min por saturación; añadir la métrica "filas de `qkt_cache` > 8,000" y "candado de pago perdido".
- Prueba de carga repetible: guardar `rand.lua`, `admin_timer.py` y `run.sh` en el repo (Fase 1) y correrlos contra un entorno de preproducción en Railway (nunca producción), con la Fase (a)/(b) aplicadas, para fijar un SLO antes de la campaña.

### Orden sugerido (qué primero)
1. (b-3) separar candado Openpay de la caché de tráfico y arreglar el rate limit — riesgo de dinero, bajo esfuerzo.
2. (b-1, b-2, b-4) Cache-Control + cotizador cacheable + landing con caché — habilita el CDN.
3. (a-1, a-2, a-3) Cloudflare: proxy + reglas + Turnstile, con `ERP_RATELIMIT_PROXIES` ajustado antes.
4. (b-5) PDFs/correos fuera de la petición; (d-1) gthread y max-requests.
5. (b-8, c-1) retención y salud de conexiones; (e) monitoreo.
6. (d-2) servicio público separado solo si, tras 1-5, la prueba de carga en preproducción lo exige.
