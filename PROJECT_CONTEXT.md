# PROJECT_CONTEXT — ERP-QKT

Resumen de contexto para trabajar con este repo sin tener que cargar todo el
árbol de archivos. Generado para reducir el consumo de contexto en Claude
Projects — ver `.claudeignore` para lo que se excluye de lectura.

## Qué es

ERP interno de **Quinta Ko'ox Tanil** (eventos y pasadía; Hospedaje
se retiró en 2026-12, Issue #567, y Airbnb en 2026-09, Issue #311),
construido sobre **Django 6** con el admin de Django (tema **Jazzmin**) como interfaz principal — no hay frontend
separado tipo SPA. Incluye además un cotizador público y un portal de
cliente, ambos servidos con templates Django normales.

- **Backend**: Django 6, PostgreSQL en producción (`db.sqlite3` solo local/dev).
- **Admin theme**: `django-jazzmin`, con un sidebar agrupado a medida (ver
  `comercial/templatetags/qkt_sidebar.py` + `templates/admin/base.html`) que
  anida modelos sueltos en carpetas sintéticas (ej. "Ventas", "Pagos") no
  soportadas nativamente por Jazzmin.
- **PDFs**: `weasyprint` (contratos, cotizaciones, planes de pago, reportes).
- **Storage de archivos**: Cloudflare R2 vía `django-storages` (S3; bucket
  público + bucket privado con URLs firmadas, ver `STORAGES` en
  `core_erp/settings.py`). `cloudinary`/`django-cloudinary-storage` siguen
  instalados solo porque migraciones históricas los importan.
- **Email**: `django-anymail`.
- **Pagos en línea**: integración directa con la API REST de Openpay
  (tarjeta, efectivo/Paynet, SPEI) — sin SDK, requests HTTP directas
  (`comercial/services_openpay.py`).
- **Deploy**: Railway (`railway.json`, `Dockerfile`, `gunicorn`).
- **CI**: GitHub Actions (`.github/workflows/ci.yml`) — corre la suite de
  tests de Django en cada push/PR.

## Apps Django (`INSTALLED_APPS`)

| App | Responsabilidad |
|---|---|
| `comercial` | Núcleo del negocio: cotizaciones, clientes, productos/inventario, pagos, portal de cliente, cotizador público, landing, descuentos. La app más grande con diferencia. |
| `contabilidad` | Catálogo de cuentas, pólizas, movimientos contables, conciliación bancaria, estados de cuenta. |
| `nomina` | Empleados, expediente, condiciones de pago y recibos, que salen solos de Jibble (`sync_jibble`, en el programador). Personal eventual por evento (alta IMSS, dispersión BBVA, cuotas) en `services_eventuales.py`. |
| `facturacion` | Solicitudes de factura y configuración del contador. |
| `comunicacion` | Registro/envío de comunicaciones al cliente (emails transaccionales, recordatorios). |
| `reportes` | Módulo centralizado de reportes PDF/Excel que reutiliza datos de las demás apps (`reportes/services/*.py` por dominio). |
| `cumplimiento` | Permisos, licencias, constancias y contratos de servicio con vigencia, costo, expediente y avisos de vencimiento (Issue #403). Sin contabilidad; solo Dirección por defecto. |
| `marketing` | Prospectos, pauta (Meta y Google Ads), indicadores de adquisición, decisiones, conversiones, referidos y reseñas (Issue #468). Solo superusuario. |
| `core_erp` | Proyecto Django: `settings.py`, `urls.py` raíz, rate limiting (`ratelimit.py`), auth config. |

## Modelos principales por app

### `comercial` (el dominio central)

- **Catálogo / inventario**: `Insumo`, `SubProducto`, `RecetaSubProducto`,
  `Producto`, `ComponenteProducto`/`ProductoComponente` (paquetes),
  `PlantillaBarra`, `Proveedor`, `Compra`, `MovimientoInventario`,
  `CostosBarra`.
- **Ventas**: `Cliente`, `Cotizacion` (máquina de estados — el modelo más
  grande del proyecto, ~400 líneas), `ItemCotizacion`, `ContratoServicio`,
  `TipoEvento`, `Temporada`, `Descuento`/`DescuentoAplicado`.
- **Pagos**: `Pago` ("Pagos" en el admin — ya reflejados en
  cuenta), `PlanPago`/`ParcialidadPago`, `RecordatorioPago`,
  `OpenpayTransaccion` (log de cada cargo/webhook de Openpay),
  `PortalCliente` (token de acceso del portal público).
- **Landing / cotizador web**: `ImagenLanding`, `TestimonioLanding`,
  `EspacioLanding`, `PreguntaFrecuente`.
- **Gastos**: `Gasto`.

### `contabilidad`

`CuentaContable`, `UnidadNegocio`, `CuentaBancaria`, `Poliza`,
`MovimientoContable`, `ConciliacionBancaria`, `ConfiguracionContable`,
`SaldoApertura`, `EstadoCuentaBancario`, `MovimientoEstadoCuenta`.
Las pólizas se generan automáticamente vía signals cuando se registran
`Pago`s, comisiones de Openpay, etc. (ver `contabilidad/signals.py`).

**Dos cuentas BBVA** (Issue #499): «Ingresos» (`BANCO_PRINCIPAL`, 102.02.01) recibe cobros y «Pagadora» (102.02.04) paga
pauta, suscripciones, proveedores y reembolsos. `CuentaBancaria.rol` (AMBOS/COBRO/PAGO) es solo una preferencia por
defecto (`CuentaBancaria.pagadora(unidad)`); `Pago`/`MovimientoDeposito.cuenta_bancaria` vacío = `BANCO_PRINCIPAL` y el
resolver único es `signals.cuenta_banco_de()`. **El estado de cuenta manda**: una compra que aparece en el estado de otra
cuenta propia se reapunta sola (`services_compras.reapuntar_banco_de_compra`). **Cuenta puente 102.03**
(`TRASPASOS_EN_TRANSITO`): cada punta de un fondeo entre cuentas propias se asienta contra ella y su saldo ≠ 0 = traspaso
con una punta pendiente; BBVA imprime «TRASPASO CUENTAS PROPIAS» en las dos cuentas y solo el abono nombra el origen, así
que el cargo se empareja con ese abono (`services_reglas_banco.asentar_fondeos`, `parejas_de_fondeos`; sin pareja espera
al otro estado y, con ambos procesados, es retiro del dueño). **Cambio manual de cuenta** (corrección, no flujo normal):
`services_cuenta_bancaria.cambiar_cuenta_bancaria`, acción «Cambiar cuenta bancaria» en Pagos y en Movimientos de depósito
(`/admin/comercial/movimientodeposito/`, fuera del menú). `CuentaBancaria.operaba_en(anio, mes)` evita avisos y bloqueos
por cuentas que aún no existían en un mes. El flujo de efectivo muestra los traspasos aparte.

### `nomina`

`Empleado`, `ReciboNomina`.

### `facturacion`

`ConfiguracionContador`, `SolicitudFactura`.

### `comunicacion`

`ComunicacionCliente` (historial de emails/notificaciones enviadas).

### `cumplimiento`

`Tramite` (catálogo) → `RequisitoTramite`; `Vigencia` (cada obtención/renovación, con
documento oficial) → `DocumentoExpediente`; `AvisoVencimiento` (bitácora e idempotencia
de avisos). Semáforo en `services.estado_tramite()`; avisos en `services_avisos.py`
(`manage.py avisar_vencimientos`); expediente PDF/ZIP en `services_expediente.py`.

### `marketing` (Issue #468, 8 fases; solo superusuario)

Modelos: `Lead`/`LeadEvento` (prospecto y su bitácora; etapa derivada de mensajes, visitas y cotizaciones; guarda `ctwa_clid`
y `gclid/gbraid/wbraid`, nunca montos), `Campana`/`Anuncio`/`GastoPublicitario` (pauta por plataforma META o GOOGLE; gasto
diario sin IVA en MXN, único por anuncio, fecha y fuente), `ParametroMarketing` (supuestos), `SnapshotKPI`,
`Decision` + `comunicacion.Hallazgo`, `AccionAnuncio` (bitácora de acciones en Meta), `EventoConversion` (bandeja de salida
hacia Meta CAPI y Google Ads, `plataforma`), `Referido`, `AutorizacionMedios`, `ResenaGoogle`.

Servicios (`marketing/services/`): `pipeline` (embudo), `motivos`/`retencion`/`barrido` (pérdida y anonimización a 1 año),
`proveedores` (`ProveedorMeta`, `ProveedorGoogle`; REST con `requests`, apagados sin credenciales), `gasto` (sincronización
idempotente), `conciliacion` (gasto con IVA contra cargos bancarios clasificados como publicidad; solo lee contabilidad),
`kpis`/`snapshots` (CPL, CAC, ROAS cobrado sin IVA, por servicio, campaña, plataforma y cohorte), `decisiones`, `acciones`
(solo Meta, simulación por defecto), `conversiones` y `conversiones_google` (outbox con consentimiento MARKETING y baja),
`referidos`, `medios`, `resenas`, `contenido`.

Comandos (todos en `core_erp/programador.py`): `sincronizar_prospectos`, `sincronizar_gasto_anuncios` (Meta y Google, y concilia
el mes anterior desde el día 5), `generar_snapshot_marketing`, `generar_decisiones_marketing`, `revisar_respuesta_prospectos`,
`enviar_eventos_conversion` (cada 15 min), `mantener_referidos`, `sincronizar_resenas_google`.

Variables (catálogo en `docs/variables_entorno.md`): `META_ADS_*`, `META_CAPI_*`, `META_PIXEL_ID`, `META_WA_WABA_ID`,
`GOOGLE_ADS_*` (credenciales OAuth, developer token, cliente, versión y las dos acciones de conversión),
`GOOGLE_BUSINESS_*` (reseñas), `ERP_MARKETING_*` (tolerancias, interruptor y tope de acciones).

Google Ads es solo lectura (gasto y campañas) más conversiones offline por clic (Lead y Purchase); no hay escritura: las
acciones de un clic son únicamente de Meta.

### `operaciones`
Actividades del personal (mantenimiento y preparación de servicios). `PlantillaChecklist` + `ItemChecklist` (qué, quién, cada
cuánto; cadencias en `calendario.py`), `TareaProgramada` (lo asignado un día) con sus `PuntoTarea` (copia de la lista y resultado
de la revisión) y `FotoTarea` (evidencia por WhatsApp). `services.py` genera y manda; `services_supervision.py` arma el tablero,
la revisión y el desempeño. Pantallas en `/admin/operaciones/actividades/`. Aquí también vive el programador (`EjecucionCron`).

### `reportes`

`ReporteGenerado` (registro de reportes exportados; la lógica de cada
reporte vive en `reportes/services/{comercial,contabilidad,facturacion}.py`).

## Rutas / arquitectura clave

Todo se enruta desde `core_erp/urls.py` (ver ese archivo para el listado
completo). Grupos principales:

- **`/admin/`** — Admin de Django + Jazzmin. `admin/` en sí está sobreescrito
  para mostrar un dashboard de KPIs (`ver_dashboard_kpis`) en vez del index
  default. Cada app registra sus modelos en su propio `admin.py`.
- **Portal del cliente (público, sin login)** — `/mi-evento/<token>/...`:
  acceso por token (`PortalCliente`), descarga de PDFs (cotización, plan de
  pagos, contrato) y checkout de pagos Openpay
  (`portal_procesar_pago_openpay`). Vistas en `comercial/views_portal.py`.
- **Cotizador público** — `/cotizar/...`: formulario de cotización
  autoservicio + APIs JSON de disponibilidad/productos/paquetes
  (`comercial/views_cotizador.py`).
- **Landing pública** — `/` (`comercial/views_portal.py::landing_publico`).
- **Webhook Openpay** — `POST /pagos/openpay/webhook/`, protegido con Basic
  Auth (no CSRF, es servidor-a-servidor). Confirma cargos asíncronos
  (efectivo/SPEI) que se iniciaron como `in_progress` en el checkout.
  Ver `comercial/views_openpay.py` + `comercial/services_openpay.py`.
- **Reportes** — `/admin/reportes/...` (`reportes/urls.py`, namespace
  `reportes`): selector + un endpoint por tipo de reporte (balanza, estado
  de resultados, CxC, facturas, etc.), todos exportan PDF.
- **Contabilidad** — `/admin/contabilidad/reportes/...` (namespace
  `contabilidad`): balanza y estado de resultados con filtros propios
  (fuera del módulo genérico de reportes).
- **Calendario unificado** — `/admin/calendario/` (+ `eventos/` por AJAX,
  acotado a `start`/`end`): cotizaciones y bloqueos de
  fechas (`comercial/views_calendario.py`). La disponibilidad de fechas
  vive en `comercial/disponibilidad.py`.
- **Nómina / Facturación** — sin rutas propias; ambas
  apps se anidan como submenú de "Contabilidad" en el sidebar (ver
  `SUBMENU_PARENTS` en `qkt_sidebar.py`) aunque son apps Django separadas.

## Convenciones notables

- **Sidebar del admin agrupado a mano**: Jazzmin solo soporta un nivel
  (app → modelos). `comercial/templatetags/qkt_sidebar.py` +
  `templates/admin/base.html` agregan agrupación sintética de 2 niveles
  extra (`MODEL_SUBGROUPS`, con soporte para `children` anidados) para
  carpetas como "Ventas" (con "Clientes" anidado dentro) y "Pagos".
- **Pagos de Openpay siempre traducidos**: Openpay regresa `description` en
  inglés; nunca se muestra ese texto crudo al cliente — se traduce por
  `error_code` o se usa un mensaje genérico en español
  (`_mensaje_error_openpay` en `services_openpay.py`).
- **Idempotencia de pagos**: `OpenpayTransaccion.openpay_id` es único;
  tanto el checkout como el webhook usan `update_or_create` para tolerar
  reintentos sin duplicar cargos. Un candado corto en cache
  (`portal_procesar_pago_openpay`) además evita doble cobro por envíos
  casi simultáneos del mismo formulario.
- **Pólizas contables automáticas**: se generan vía signals al crear un
  `Pago` o al confirmar una comisión de Openpay — `contabilidad` nunca se
  toca a mano desde `comercial`.
- **Rate limiting simple** basado en cache de Django (`core_erp/ratelimit.py`,
  decorador `@rate_limit`), usado en endpoints públicos sensibles (checkout).
- **Tests**: cada app trae sus propios `test_*.py`/`tests.py` (no hay
  carpeta `tests/` centralizada); `comercial` es la que más suite tiene por
  ser el núcleo del negocio.

## Qué NO está en este resumen

- Detalle campo por campo de cada modelo (leer el `models.py` de la app
  correspondiente si se necesita).
- Migraciones (`*/migrations/`) — excluidas explícitamente en `.claudeignore`;
  no aportan contexto de arquitectura, solo historial de esquema. Para ver
  el estado actual de un modelo, leer su `models.py`.
- Contenido de templates HTML individuales.
- `graphify-out/` — reporte de análisis de dependencias generado
  automáticamente (ver `GRAPH_REPORT.md` ahí dentro si se necesita ese nivel
  de detalle); excluido de `.claudeignore` por tamaño.
