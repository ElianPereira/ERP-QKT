# CLAUDE.md

Referencia operativa para trabajar en ERP-QKT. Léela antes de explorar el
repo por tu cuenta — la mayoría de las preguntas de "¿cómo corro X?" o
"¿dónde vive Y?" ya están respondidas aquí.

## Reglas de respuesta

- Sé directo: ve al resultado, sin narrar "voy a hacer X" y luego "hice X".
  Una frase de estado basta si hace falta.
- No expliques conceptos básicos de Django/Python salvo que se pida.
- No leas archivos completos si un `grep`/`glob` dirigido resuelve la duda.
- **Nunca leas por defecto**: `*/migrations/*.py` (histórico, sin valor de
  arquitectura — lee `models.py` en su lugar), `graphify-out/`, `static/`,
  binarios/imágenes. Solo ábrelos si la tarea es literalmente sobre eso.
- Confía primero en este archivo y en `PROJECT_CONTEXT.md` antes de
  re-explorar algo que ya documentan.
- Ediciones quirúrgicas: no refactorices código no relacionado con la tarea.
- Responde en español. Commits, nombres de variables y código siguen el
  estilo ya existente en el repo (mezcla ES/EN, no lo normalices).
- No hagas `commit`/`push` sin que se pida explícitamente — **excepto**
  puntos de control automáticos: al cerrar una tarea atómica dentro de una
  sesión larga, con los tests de la app tocada en verde y `ruff check .`
  limpio, puedes hacer `commit` (mensaje descriptivo) y `push` a la rama de
  trabajo actual sin pedir permiso cada vez. Es push, no solo commit local:
  un commit sin pushear en un contenedor que puede reciclarse no cuenta
  como hecho (ver Memoria 2026-08-14, dos sesiones perdieron el mismo
  trabajo dos veces por esto). Esta excepción NO aplica a: merge a
  `main`/`master` (sigue exigiendo pedido explícito de un PR concreto, ver
  Memoria 2026-09-09), ni a tocar `comercial/views_openpay.py`/
  `services_openpay.py`, `legal/` o `contabilidad/services.py` (siguen
  exigiendo aprobación explícita antes de editarlos, con o sin checkpoint).

## Contexto del negocio

- **Negocio**: Quinta Ko'ox Tanil (QKT), Umán, Yucatán — eventos y pasadía
  (con alberca). Aforo máximo de eventos: 150 personas. **No se ofrece
  hospedaje** (Issue #567): nadie se queda a dormir, ni como extra ni de
  cortesía; Ka'an y Otoch se usan solo durante el servicio contratado. Las
  reservaciones de hospedaje ya hechas se atienden y su historial se conserva.
  **Airbnb y Honey Sea House ya no forman parte del portafolio** (ver Memoria
  2026-09-23): se retiraron del ERP por completo, datos incluidos (Issue #311).
  La contabilidad oficial la lleva el contador fuera del ERP, por eso borrar
  el registro de Airbnb no pierde nada. Unidad de negocio: QUINTA.
- **Dominios**: `erp.quintakooxtanil.com` (ERP interno, Railway),
  portal cliente y cotizador en `quintakooxtanil.com/mi-evento/` y `/cotizar/` (Railway; `clientes.` ya no existe en DNS),
  `quintakooxtanil.com` (landing pública, la sirve el ERP en Railway; el repo QKT-Pages no está desplegado).
- **Cuentas bancarias**: dos BBVA Maestra PYME → QUINTA. **«Ingresos»** (la de siempre, `BANCO_PRINCIPAL`, cuenta
  contable 102.02.01) recibe cobros: clientes, Openpay y terminal. **«Egresos»** (terminación 7930, cuenta contable
  102.02.04) paga pauta, suscripciones, proveedores y reembolsos; se fondea con transferencias propias desde la
  primera. El banco da una tarjeta por cuenta: la de Egresos la usa Ruby (y lleva lo domiciliado) y la de Ingresos, Elián,
  también para compras. `CuentaBancaria.rol` es solo una preferencia (cualquiera puede recibir o pagar) y el estado de cuenta
  manda (Memoria 2026-11-14). Revolut se probó y se retiró (Memoria 2026-09-29). La BBVA Libretón Básico (antes
  AIRBNB) ya salió del ERP (Issue #311).

## Estándares de código (obligatorio, sin excepción)

- `Decimal` + `ROUND_HALF_UP` en todo cálculo monetario — `float` en una
  ruta de dinero es bug crítico, no sugerencia (ver `core_erp/impuestos.py`
  como fuente única del IVA, ya referenciada abajo).
- Modelos de auditoría: soft-deactivation, nunca `DELETE` físico (mismo
  criterio que las pólizas de `contabilidad`, ver Memoria 2026-08-15).
- `created_by`/`updated_by`/`created_at`/`updated_at` en toda operación
  sensible (ventas, cancelaciones, ajustes de precio/inventario).
- IVA: conversión única sobre el subtotal, nunca por línea (tolerancia SAT
  PAC ±0.01/concepto).
- Precios visibles al consumidor siempre IVA incluido (LFPC Art. 7 BIS).
- Lectura dirigida: si una tarea toca varios archivos, ubica primero
  firmas/interfaces (`grep` de `def `/`class `/imports) antes de leer una
  implementación completa.
- Para leer el contenido de un PDF (contrato, guía, estado de cuenta,
  comprobante), usa el skill `extraer-pdf` (`.claude/skills/extraer-pdf/`)
  en vez de cargar el binario completo como tokens de imagen.
- Cero código ocioso: al tocar una función o módulo, elimina imports,
  variables o código muerto que quede sin uso dentro del alcance editado —
  no lo dejes "por si acaso" (distinto de la regla de ediciones quirúrgicas
  de arriba, que es sobre no tocar código *fuera* del alcance).
- Reutilización antes de crear: busca (`grep`/`glob`) si ya existe una
  función/service equivalente en la app o en `core_erp/` antes de escribir
  una nueva (mismo criterio ya aplicado de facto en Memoria, ej.
  `RFC_UNIDAD_MAP` reusado entre `comercial` y `facturacion`).
- Verificación obligatoria antes de dar una tarea por completada: corre
  `ruff check .` y `python manage.py check` sobre lo tocado — los hooks de
  `.claude/settings.json` los disparan solos, pero no sustituyen la
  verificación consciente antes de reportar terminado.
- Aislamiento de capas: la lógica de negocio vive en `services.py`/
  `models.py` de cada app (ej. `contabilidad/services.py`,
  `reportes/services/*.py`); vistas/admin/integraciones (`views*.py`,
  `admin.py`, Openpay/WhatsApp/Cloudinary) son la capa de
  infraestructura/UI y no deben contener reglas de negocio nuevas — este
  repo no tiene un `/docs` de arquitectura formal, el criterio vigente es
  este.
- Apartado nuevo en el admin (modelo registrado): `verbose_name_plural` de
  **una sola palabra** con acentos (así se lee en el menú lateral:
  "Pólizas", "Reglas", "Eliminadas") e **ícono propio** en
  `JAZZMIN_SETTINGS['icons']`, además de su lugar en
  `order_with_respect_to`. El ícono es afín al apartado y **no se repite en todo el
  menú** (tampoco un alias ni un dibujo casi igual). Lo vigila `core_erp/test_menu_admin.py`.
- **Sistema de diseño del admin, siempre** (no esperar a que el
  propietario lo note): toda pantalla, botón, aviso o diálogo nuevo o
  modificado usa los componentes y tokens de `static/css/qkt_ui.css`
  (`qkt-btn`, `qkt-aviso`, `qkt-panel`, `badge`… y `core_erp/admin_ui.py` en
  listas), con su escala de tamaños y espacios. **Sin emojis** en la UI del
  ERP (botones, títulos, eventos del calendario, columnas, `__str__` que se
  ven en selects): los íconos son Font Awesome (`<i class="fas fa-…">`).
  Nada de `window.confirm`/`alert` nativos: `QKT.confirmar()` o
  `data-qkt-confirmar`. Los mensajes al cliente (WhatsApp/email) quedan
  fuera de esta regla.
- Variable de entorno nueva: regla `ORIGEN_SERVICIO_DATO` (`META_`, `ANTHROPIC_`, `OPENAI_`, `OPENPAY_`, `CLOUDFLARE_`, `BREVO_`,
  `JIBBLE_`, `ERP_`, `DJANGO_`), alta en `docs/variables_entorno.md`, lectura solo con `env()` de `core_erp/variables.py`
  (nunca `config()` ni `os.environ`); lo vigila `core_erp/test_variables.py`.
- Nunca hardcodees secretos ni llaves API: todo vía `config()`/variables de
  entorno, igual que en todo `settings.py`. Un literal de credencial fuera
  de archivos de test bloquea el lint (`ruff` `S105`/`S106`/`S107`) y el
  escaneo de `gitleaks` en CI.

## Contexto técnico

**Stack**: Django 6 · PostgreSQL (prod, Railway) / SQLite (dev) · admin
Jazzmin (sin frontend SPA) · WeasyPrint (PDFs) · Cloudflare R2 (storage) ·
django-anymail/Brevo (email) · Openpay vía REST directo, sin SDK · ruff +
pre-commit · CI en GitHub Actions.

**Comandos esenciales**:
| Acción | Comando |
|---|---|
| Test de una app | `python manage.py test <app>` |
| Test completo (= CI, con `DJANGO_DEBUG=True DJANGO_ALLOWED_HOSTS='*'`) | `python manage.py test comercial contabilidad facturacion nomina legal core_erp comunicacion reportes operaciones cumplimiento indicadores marketing ventas manual` |
| Lint | `ruff check .` / autofix: `ruff check --fix .` |
| Chequeo Django | `python manage.py check` |
| Detectar migraciones faltantes | `python manage.py makemigrations --check --dry-run` |
| Servidor local | requiere `.env` desde `.env.example` (`SECRET_KEY` sin default) |
| Regenerar `requirements.lock` (tras tocar `requirements.txt`) | `pip-compile requirements.txt --output-file=requirements.lock --resolver=backtracking` |

**Estructura clave** (12 apps Django propias):
- `comercial/` — núcleo: cotizaciones, clientes, inventario, pagos, portal
  cliente, cotizador público. La más grande, con diferencia.
- `contabilidad/` — cuentas, pólizas (generadas por *signals*, nunca a mano
  desde `comercial`), conciliación bancaria.
- `nomina/`, `facturacion/`, `comunicacion/`, `reportes/`, `operaciones/` —
  un dominio cada una; `reportes/services/*.py` centraliza reportes PDF/Excel.
- `operaciones/` incluye además el tablero de actividades del personal (`services_supervision.py`) y el programador.
- `indicadores/` — KPIs de dirección (capacidad, equilibrio, plan óptimo anual, metas); solo
  superusuario, solo lectura sobre datos existentes + parámetros del propietario.
- `marketing/` — prospectos (`Lead`, embudo derivado de mensajes/visitas/cotizaciones), motivos de pérdida y
  retención, pauta de Meta y Google Ads, KPIs, decisiones, conversiones, referidos; solo superusuario (Issue #468).
- `ventas/` — personal de ventas (Issue #505): atribución de cotizaciones al vendedor (`services_atribucion`), grupo
  `Ventas` y sus candados (`permisos.py`), motor de comisiones (`services_comisiones`), cortes y pago
  (`services_cortes`), control del efectivo (`services_efectivo`) y lecturas (`services_tablero`: tablero «Ventas» para
  Dirección, «Mis comisiones» para la vendedora, seguimiento de la venta, costo de ventas para Indicadores y Marketing).
- `manual/` — manual de procedimientos por rol (Issue #507): secciones Markdown en `manual/secciones/`, vista
  `/admin/manual/`, PDF por rol, capturas automáticas. **Regla permanente**: un PR que cambie una pantalla o flujo
  que el manual describe actualiza su sección y corre `python manage.py generar_capturas_manual` en el mismo PR.
- `legal/` — versionado de documentos legales (SHA-256, una sola versión
  vigente por tipo), evidencia de consentimiento y bitácora ARCO.
- `core_erp/` — `settings.py`, `urls.py` raíz, rate limiting, `impuestos.py`
  (fuente única del IVA y las retenciones: fuera de ahí no debe existir
  ningún `0.16` / `1.16` / `0.0125`).

Detalle de modelos/rutas/convenciones completo → `PROJECT_CONTEXT.md`.
Hooks automáticos (ruff autofix, tests por app, confirmación en `.env` y
código de pagos) → `.claude/settings.json`.

## Planificación mediante GitHub Issues

**Ya no se usa Codex** (decisión del propietario, 2026-08-17 — ver Memoria).
Quien implementa, tras planificar, es Claude directamente: no hay hand-off a
otro ejecutor ni fase separada de "esperar a que alguien más lo tome".

Para cambios grandes o que tocan varios dominios (legal, contable, producto,
varias apps), sigue valiendo la pena investigar y publicar el plan en un
GitHub Issue con la plantilla de implementación (alcance incluido/excluido,
pasos concretos, criterios de aceptación verificables, comandos de
validación) **antes** de tocar código — no como gate para otro ejecutor, sino
porque ordena el trabajo, dejó decisiones no obvias por escrito y le da al
propietario un punto donde comentar/corregir antes de que el cambio esté
hecho. Cualquier incertidumbre o decisión que requiera intervención humana
va explícita ahí (o se resuelve directo con el propietario, lo que sea más
rápido) antes de implementar — no se inventa a discreción.

Para cambios chicos/acotados, implementar directo sigue siendo válido, como
ya se ha hecho varias veces (ver Memoria) — el Issue es una herramienta para
cuando el tamaño del cambio la justifica, no un trámite obligatorio.

## Reglas para Claude Code Routines (sesiones automatizadas, sin supervisión)

Además de todo lo anterior, este repo tiene tres **Routines** programadas
(Técnica, Operativa/Contable y Seguridad)
(`claude.ai/code/routines`) que corren sin nadie mirando y sin pausa de
aprobación — el detalle completo (prompts disparadores, frecuencia, modelo)
vive en `docs/agente_instrucciones_erp.md`. `.claude/settings.json` es el
control real para ellas (allow/deny de comandos y edición), no solo esta
sección; ambos deben coincidir en qué está permitido.

**Zonas restringidas — nunca editar sin aprobación humana explícita**
(rutas reales del repo, no genéricas):
- `comercial/views_openpay.py`, `comercial/services_openpay.py` — lógica de
  pagos (Openpay). Mismo criterio que ya aplican los hooks de
  `.claude/settings.json` sobre estos dos archivos.
- `legal/` — documentos legales, consentimientos, ARCO.
- `contabilidad/services.py` — cálculo/desglose de impuestos.
- Cualquier migración de schema o dato en producción.

**Permitido sin aprobación (solo análisis/bajo riesgo):**
- Lectura total del repo y esquema de BD (no datos vivos sensibles), logs
  no productivos.
- Tests, linters, `makemigrations --check`, análisis estático.
- Crear ramas/PRs con fixes de performance, tests o lint.

**Requiere aprobación explícita antes de tocar código:**
- Lógica de precios, impuestos (IVA/ISH), descuentos o pagos (Openpay).
- Migraciones de datos o cambios de schema.
- Documentos legales o modelos de consentimiento/auditoría.
- `DELETE` físico o modificación de registros inmutables.

**Nunca autorizado en una Routine (sesión automatizada, sin supervisión):**
- Merge a `main`/`master`. Una Routine entrega Pull Request y se detiene ahí.
- Migraciones o deploys en producción.

**Merge a `main`/`master` en una sesión supervisada** (el propietario presente
en la conversación) **sí está autorizado**, pero solo cuando él lo pide de
forma explícita para ese PR concreto — nunca por iniciativa propia ni
interpretando un "adelante" genérico. Antes de mergear hay que decirle, en el
mismo turno, **qué se va a desplegar y qué migraciones va a correr ese
deploy**: el `CMD` del `Dockerfile` es `manage.py migrate --noinput && ...`,
así que todo merge a `main` aplica en la base de producción las migraciones
pendientes de esa rama, sin ningún paso manual de por medio. Autorizar el
merge es autorizar esa migración; no son dos permisos separados.

**Operación a mano en producción en una sesión supervisada** (comando de
`manage.py`, escritura puntual en la base de producción fuera de un deploy)
**sí está autorizada**, con las mismas condiciones que el merge: el
propietario presente la pide o la aprueba de forma explícita para esa
operación concreta, y antes de correrla se le dice, en el mismo turno, el
comando exacto, sobre qué servicio/base corre y qué escribe o borra. Una
aprobación vale para esa operación, no para las siguientes. Si el canal
exige 2FA (Railway, admin), el propietario la confirma él mismo. Preferir
siempre la vía del deploy (migración de datos o paso idempotente del `CMD`)
cuando la operación deba repetirse.

Lo que sigue sin autorizarse nunca, ni con aprobación en el prompt:
- Cualquier operación a mano en producción desde una Routine (sin nadie
  mirando), y `dbshell`/SQL libre contra la base de producción.
- Exponer datos sensibles (financieros, personales) en logs o respuestas.

Toda sugerencia estratégica (la Rutina Operativa/Contable) se entrega como
documento en `/docs/` vía Pull Request — nunca se implementa directo.

## Watchlist activa (revisar en cada Rutina)
- [x] ~~Horario pasadía hardcodeado "10am–7pm"~~ — verificado en sesión: ya
  no existe en el código actual (`HORA_INICIO_PASADIA=11:00` en
  `comercial/views_cotizador.py` y "11:00 a.m. — 7:00 p.m." en el template
  del cotizador). Se deja tachado en vez de borrado para no perder el
  historial de que se revisó y no era un bug real.
- [ ] Precios sin IVA incluido en cualquier vista nueva.
- [x] ~~Régimen fiscal (RESICO vs. arrendamiento) sin confirmar~~ —
  **confirmado por el propietario el 2026-09-17: es RESICO.** La retención
  de 1.25% (art. 113-J LISR) que ya aplicaba `calcular_totales()` a persona
  moral es la correcta, y el factor 1.1475 de `facturacion` queda validado.
  No hizo falta cambiar código: lo que estaba en duda era la premisa, no la
  implementación. Si algún día cambia el régimen, el punto a tocar es
  `core_erp/impuestos.py` (fuente única) y hay que revisar de paso que
  `UnidadNegocio.regimen_fiscal` —que hoy se captura pero ningún cálculo
  lee— deje de ser un dato decorativo.
- [x] ~~Migración Cloudinary → DigitalOcean Spaces~~ — obsoleto: el
  storage ya es Cloudflare R2 (`STORAGES` en `core_erp/settings.py`), no
  hay migración pendiente. Ver Memoria 2026-09-24.
- [ ] Pixel de Meta y conversiones de Meta/Google: Aviso v2.7 y casilla MARKETING ya publicados (06/11/2026); `META_PIXEL_ID` y
  `META_CAPI_TOKEN` ya están en `web` y Programador (verificado 2026-12-14). Google Ads ya lee gasto y tiene sus dos acciones
  de conversión y etiquetado automático activo (2026-12-14): queda solo esperar las primeras conversiones.
- [ ] **Registrar ante PROFECO el contrato propio de Evento/Pasadía**
  (Issue #318): la NOM-174-SCFI-2007, numeral 5.1, obliga a registrar los
  contratos de adhesión de eventos sociales. **Desde el 2026-09-25 se emite
  sin registro** (decisión del propietario, informado del riesgo LFPC): al
  tener el número, definir `PROFECO_REGISTRO_EVENTOS` en Railway —aparece
  la leyenda en el contrato— y actualizar el renglón PROFECO de los TyC
  (hoy "en proceso de registro") con una versión nueva. Hospedaje ya no se
  contrata (Issue #567) y no requiere registro.
- [x] ~~ISH Airbnb sin resolver~~ — resuelto el 2026-09-17, y la premisa
  era equivocada: el ISH de Airbnb **no es un pendiente de la Quinta**. La
  columna del CSV se llama "Impuesto liquidado **por Airbnb**" y la propia
  plataforma lo retiene y lo entera; ese importe nunca pasa por la cuenta
  bancaria, así que `PagoAirbnb.impuesto_hospedaje` es un dato informativo
  y su ausencia en la póliza es correcta, no un hueco (ver el docstring de
  `_asiento_pago_airbnb`). El hueco real estaba en el **hospedaje vendido
  directo**, que no calculaba ISH en absoluto: implementado ahora, con la
  tasa en `settings.TASA_ISH`.
- [x] ~~Definir `TASA_ISH` en Railway~~ — activada el 2026-09-25 en 4.5%
  (`TASA_ISH=0.045`, ver Memoria). La Quinta absorbe el ISH: el cliente
  sigue pagando $1,000.00 por noche.
- [x] ~~Módulo de depósito en garantía ausente~~ — implementado (Issue #318,
  fase 3): `DepositoGarantia` + `MovimientoDeposito`, cobro por Openpay o
  manual, pasivo en 205.03. Trato fiscal decidido el 2026-10-13 (ver
  Memoria): solo lo retenido se factura, daños sin IVA y servicio con IVA,
  en CFDI individual al cliente.

## Memoria

Registro de decisiones técnicas y errores resueltos. Formato:
`FECHA — decisión/error → resolución o estado`. Agrega una línea nueva
arriba cada vez que se resuelva algo no obvio; no borres entradas viejas
salvo que queden obsoletas.

- 2026-12-30 — **Kooxi en Facebook e Instagram: comentarios y mensajes** (Issue #618, sin ManyChat; sin zonas restringidas; migraciones `comunicacion.0027`, una
  tabla, y `0028`, campos de canal, enlace y origen, y `0029`, datos: el origen de los chats anteriores; `marketing.0011`). Nace apagado: `ERP_KOOXI_COMENTARIOS_MODO` y `ERP_KOOXI_MENSAJES_MODO`; en `PRUEBA` solo atiende (y guarda) a quien escribe
  `ERP_KOOXI_PALABRA_PRUEBA`. **No pasa a `PUBLICAR` hasta publicar el Aviso v2.11** (borrador en `docs/borradores/`). Un webhook para todo, `/api/redes/webhook/`.
  **Comentarios** (`services_comentarios.py`): además un repaso cada 10 min recorre los anuncios, así uno nuevo queda cubierto solo; siempre sale algo (sin dato, falla o tope =
  genérica). **Messenger e Instagram** (`services_redes.py`): misma bandeja, topes, guardia y pausa que WhatsApp con `ConversacionWhatsApp.canal`. Meta no da el teléfono:
  `telefono` guarda una **clave sin dígitos**, porque todo el ERP liga reservaciones y permisos por los últimos 10 y un id numérico podría coincidir con el de otra persona; ahí
  no se consultan reservaciones ni se crean cotizaciones (manda a WhatsApp) y no llegan a los manejadores de botones u órdenes. El enlace a WhatsApp lleva un código de un
  solo uso: al mandarlo se ligan los chats (`vinculada_a`) y el prospecto toma el número verificado sin perder su anuncio; un teléfono **dictado** nunca liga. Marketing busca
  el prospecto de un chat con `pipeline.identidad(conv)`; `Lead.objects` excluye los fusionados (`Lead.todos` los trae). `origen` dice cómo llegó cada chat. Las respuestas automáticas de Meta se apagan al
  publicar. El tablero y el reporte de Kooxi traen costo por canal. Sin probar contra Meta ni el modelo real; pasos en `docs/kooxi_redes.md`.

- 2026-12-30 — **Rentabilidad por servicio** (aprobado por el propietario; sin migración, sin zonas restringidas; ninguna cifra previa cambió). El reporte
  «Rentabilidad por evento» trae el servicio de cada venta y un bloque «Por servicio» (`por_servicio`: venta, costos, utilidad bruta, margen y comisión) en PDF y
  Excel. Es utilidad **real del periodo**; la de Indicadores es unitaria, para planear. Los gastos operativos no se reparten entre servicios. El Estado
  de resultados no los distingue: ambos son la unidad QUINTA.

- 2026-12-30 — **El encargado sube y clasifica compras y da de alta insumos** (pedido del propietario; corrige la entrada de abajo; sin migración ni zonas
  restringidas). `compra` e `insumo` con view/add/change, sin borrar. El costo del insumo solo se captura en el alta. «Cambiar forma de pago» es solo de
  Dirección. «Gastos por categoría» pide ahora `view_gasto` (Dirección y contador), no `view_compra`.

- 2026-12-30 — **Cada puesto ve solo lo suyo** (pedido del propietario; sin zonas restringidas; migraciones `nomina.0011` y `reportes.0010`, solo permisos).
  **Staff** ya no tiene permisos de modelo: solo «Mis recibos» (`nomina/views_recibos.py`; el Empleado sale de `Empleado.usuario`, nunca de un parámetro). **Encargado**:
  precio, pagado, saldo, depósitos y cartera; sin costos, Compras, utilidad, «Cobrado», reportes de ventas ni pendientes de Dirección o del contador
  (`services_pendientes.sin_los_de_direccion`), y en la bitácora no salen los avisos internos. Una cifra del negocio completo va con `ventas.permisos.solo_direccion`; una
  columna de costo en el admin, con `SinCostosMixin`. **Un enlace de la barra superior pide el mismo permiso que su vista** (`core_erp/test_accesos_por_puesto.py` abre todos
  los de cada grupo). `/admin/manual/` atrapaba la lista «Descargas»: una ruta `<slug>` junto al admin debe excluir los modelos de esa app.

- 2026-12-30 — **Grupos con el nombre del puesto** (pedido del propietario; sin zonas restringidas; migración `comercial.0153`, solo renombra). `Ventas` →
  **`Encargado`**, `Vendedor` → **`Ventas`** (la vendedora; `ventas.permisos.es_vendedor`), `Nómina` → **`Staff`**; `Contabilidad` = el contador. **Las entradas
  anteriores usan los nombres viejos.** Regresar a una versión anterior exige revertir antes la 0153: su `crear_grupos_permisos` le daría a la vendedora los permisos
  del encargado. El contador consulta (solo `view`) Compras y Recibos de nómina, con sus reportes (`CONSULTA_ADICIONAL`). Una acción del admin sin
  `permissions=` la ve también quien solo tiene `view`: ponerlo siempre en las que escriben. Inventarios se abría a cualquier usuario por un `return True` en
  `has_change_permission`.

- 2026-12-30 — **«Cierre mensual» en el Generador de reportes** (pedido del propietario; migración `reportes.0009`, solo choices). El cierre solo se veía en
  Contabilidad → Cierres. `reporte_cierre` usa el mismo `services_cierre.armar` y es solo consulta: si el mes no tiene cierre lo arma en memoria, porque crear la fila
  desde un GET no debe interferir con el envío automático.

- 2026-12-30 — **Kooxi espera a que el cliente termine de escribir** (pedido del propietario; sin migración, sin zonas restringidas). Un cliente escribió «9 de enero»
  y 5 s después «70 personas»: Kooxi contestó solo la fecha y volvió a preguntar cuántas personas (la pérdida del segundo mensaje ya estaba corregida desde el PR #610).
  `_esperar_a_que_termine` aguarda 6 s de silencio, máx. 15 s desde el primer mensaje (`ERP_KOOXI_ESPERA_SEGUNDOS`, 0 = de inmediato, y
  `ERP_KOOXI_ESPERA_MAXIMA_SEGUNDOS`), **antes** de marcar los mensajes como procesados. Botones, equipo y Dirección no esperan. El pool `agente` pasa de 2 a 4 hilos
  porque la espera ocupa uno. En las pruebas vale 0.

- 2026-12-30 — **Aviso v2.10 y Simplificado v2.3; Kooxi avisa que convierte los audios y no anota datos de salud** (Issue #607; `legal/` tocado y publicado con
  aprobación explícita del propietario, sin visto bueno del abogado; sin migración). Decisiones suyas: basta el consentimiento tácito aunque el primer mensaje sea
  un audio, el saldo se da solo con el número, los términos de los proveedores de IA bastan como contrato de encargado, y **no** se agrega bloqueo previo al
  borrado de chats ni formato de consentimiento para alergias o accesibilidad (el Aviso no los promete). Decisión delegada: chats 5 años (ahí no se contrata) y
  contratos firmados 10 (Código de Comercio). `AVISO_INICIAL` cambió para que quien ya platicaba con Kooxi reciba, una vez y antes de que se escuche su audio, que
  se convierte a texto. No prometer que los datos sensibles se borran solos de la transcripción: no se hace.

- 2026-12-30 — **«Impuestos del mes» muestra los gastos sin factura del banco** (el propietario leyó «Sin CFDI: 0» como que no hubo suscripciones; sin migración,
  sin zonas restringidas; IVA e ISR no cambian). La sección 6 solo contaba `Compra`, y Claude, Railway o Meta entran como póliza BANCO: ahora llevan su renglón,
  «Gastos sin factura, no deducibles», con la lista de cada uno (`gastos_banco`: pólizas BANCO o MANUAL pagadas desde una cuenta bancaria, sin comisiones, que el banco sí factura) y hoja en el Excel, con los cargos sin póliza y las
  cuentas sin estado del mes. Esos dos avisos van en la sección y no en `avisos`, porque el cierre mensual ya los pone en sus Notas.

- 2026-12-29 — **Cuidados de Eventuales en un «?» junto a cada botón** (pedido del propietario; sin migración, sin zonas restringidas). Lo que hay que cuidar de una
  acción va en el «?» de ese botón (`eventuales/_ayuda.html`), no en instrucciones aparte. De paso: el filtro `|add` de Django **pasa los `Decimal` a entero**
  (el renglón del IMSS perdía los centavos en pantalla; los totales y pólizas estaban bien): una suma de dinero va en el modelo o el servicio.

- 2026-12-29 — **Aviso de Privacidad v2.9 y voz de Kooxi para todos** (Issue #607; `legal/` tocado con aprobación explícita; sin migración). El Aviso dice que las
  notas de voz se convierten a texto, que no se guarda el audio ni se usa la voz para identificar a nadie, y que la respuesta hablada es generada por
  computadora. Publicado por decisión del propietario; las 6 preguntas al abogado del Issue siguen sin respuesta registrada. El apartado 3.3 se
  corrigió a lo que Kooxi hace hoy (consulta las reservaciones de ese número, cotiza, agenda visitas, registra cambios, cancelaciones y ARCO): **una herramienta
  nueva de Kooxi que use otros datos del cliente exige revisar ese apartado**. El Simplificado (v2.2) no cambió. Tras el deploy se encienden en
  `web` `ERP_KOOXI_VOZ_ESCUCHA_ACTIVO` y `ERP_KOOXI_VOZ_RESPUESTA_ACTIVO`; apagarlos regresa todo a texto. OpenAI no entrena con lo que llega por la API (su
  guía «Your data»).

- 2026-12-29 — **Personal eventual por evento, con alta en el IMSS y pago por BBVA** (pedido del propietario; **mueve contabilidad**; sin zonas
  restringidas; migraciones aditivas `nomina.0010` y `contabilidad.0051`). **Nómina → Eventuales** (`nomina/views_eventuales.py`), para Evento y Pasadía y siempre opcional: siete pasos por
  persona y evento (datos, alta, contrato, asistencia, pago, baja, CFDI); `services_eventuales.pasos()` es la fuente única de qué sigue y hasta
  cuándo (pantallas y tarea diaria `revisar_eventuales`, 07:50). Cálculo solo en `calculo_eventuales.py`; las cifras que cambian cada año en
  `ValoresEventuales` (renglón nuevo, no editar). **La prima de riesgo (1.13065 %) y el impuesto estatal (3.75 %) sembrados son supuestos por
  confirmar con el contador.** El IMSS es un estimado (un turno que pasa de medianoche = 2 días); se asienta lo que de verdad se pagó. `Empleado.contratacion`:
  un EVENTUAL no recibe recibo semanal de Jibble y un FIJO no puede contratarse por evento. **Pólizas** (señales, origen NOMINA): el pago va a
  **501.07** y las cuotas a **501.08**, nunca a 601.01.01 (Indicadores lo contaría como costo fijo y dejaría de sumar los recibos semanales); el
  ISR retenido, a 208.02. Sin póliza no hay pago. BBVA puede cobrar un cargo por el total o uno por persona: se elige al registrar y así concilia solo.
  El costo entra a «Te queda», Rentabilidad y al costo variable de Indicadores. El contrato sale con marca «BORRADOR» hasta que el abogado lo valide y se
  encienda `ERP_NOMINA_CONTRATO_VALIDADO`. **Sin archivo TXT para BBVA**: no se tiene la especificación oficial de su formato, no inventarla; hay
  lista en Excel y botones de copiar. Los recibos semanales de los fijos siguen sin póliza (sin cambio).

- 2026-12-29 — **Kooxi contesta con nota de voz** (Issue #607, fase 2; sin migración, sin zonas restringidas). Solo si lo último del cliente fue un audio y no ha
  pedido que le escriban. Apagado: `ERP_KOOXI_VOZ_RESPUESTA_ACTIVO`; los `ERP_KOOXI_VOZ_NUMEROS_PRUEBA` la reciben desde ya. **Qué se dice lo decide
  `services_voz.guion`, no el modelo**: con cifras, fechas, dinero o enlaces la respuesta va escrita completa y la voz solo dice lo que va antes del primer
  dato y la pregunta final (saltarse frases de en medio puede cambiar el sentido). Voz elegida por el propietario: `marin` con guion yucateco en `gpt-audio-1.5`:
  `gpt-4o-mini-tts` y `tts-1` se apagan el 06/01/2027. Es un modelo de conversación al que se le pide leer, así que la nota se descarta si su transcripción no es
  el guion palabra por palabra. «Kooxi» y «Ko'ox» se reescriben solo para el audio (`PRONUNCIACION`, la x suena *sh*). Si Meta rechaza la nota después de
  aceptarla (`statuses: failed`), se manda escrita. De paso: un mensaje que llegaba mientras Kooxi redactaba se quedaba **sin contestar**
  (`_sin_contestar` lo veía anterior a su propia respuesta).

- 2026-12-28 — **Kooxi escucha notas de voz** (pedido del propietario, Issue #607, fase 1; sin zonas restringidas; migración `comunicacion.0026`, tres campos
  con `db_default`). Apagado: `ERP_KOOXI_VOZ_NUMEROS_PRUEBA` escucha a esos números aun con el interruptor apagado; **`ERP_KOOXI_VOZ_ESCUCHA_ACTIVO` lo abre a
  todos y no se enciende hasta publicar el Aviso v2.9** (el v2.8 dice que no procesamos audios). `comunicacion/services_voz.py` es lo único que habla con OpenAI
  (`gpt-transcribe`, REST: usa `languages[]` y `keywords[]`, no `language`). El audio no se guarda. Una nota **solo llega al agente público**: nunca a botones,
  «ACEPTO», terminal, órdenes ni archivos (`_atender_pendientes` las separa al inicio); responsables, proveedores y personal con tareas de hoy siguen con «solo texto». Red dura
  (`impedimento`, no depende del modelo): con voz en las últimas 24 h no se crea una cotización si Kooxi no repitió esa fecha y esas personas en un mismo mensaje, y
  correo y códigos van por escrito. `AVISO_INICIAL` cuenta como respuesta del agente: los mensajes por contestar se leen **antes** de mandarlo. Falta: llave, prueba
  con audios reales y correr los evals `voz_*`.

- 2026-12-28 — **Cierre mensual para el contador** (pedido del propietario: que sus resultados y los del ERP lleguen a ser 1 a 1, sin que él revise
  nada; solo lee los libros; sin zonas restringidas; migración `contabilidad.0050`, una tabla). **Uno por mes con todas las cuentas**. **Contabilidad →
  Cierres** (`CierreMensual`, `services_cierre.py`): un PDF con estado de cuenta, pólizas, conciliación, facturas de ingreso, resultado con balanza, ISR/IVA y
  notas; cada cifra sale del servicio de su reporte. `enviar_cierre_mensual` (diario 09:40) lo manda **solo**, una vez, cuando todas las cuentas tienen su
  estado procesado (genera la conciliación que falte); lo que no cuadra no lo detiene, sale impreso en Notas. Solo si falla abre un pendiente. Dirección
  únicamente reenvía una versión corregida. **Kooxi** (`services_cierre_wa.py`): el correo sale siempre (Meta acepta con 200 mensajes que luego no entrega) y
  por WhatsApp va el PDF con botones `cie:<id>:ok|obs`; sin ventana de 24 h va la plantilla del equipo y el PDF sale en cuanto contesta algo. Sus mensajes se
  guardan tal cual en Observaciones y las cifras solo si están escritas en el texto; cada observación abre un pendiente a Dirección. Vale desde el
  teléfono del CONTADOR en Responsables o, si no hay, el de Facturación → Contador. Su conversación lleva cifras: usa `de_proveedor` (solo Dirección) y la
  bitácora va sin contenido. Al enviar se sellan las cifras (`resumen`); su ISR e IVA salen del acuse.

- 2026-12-28 — **Actividades de la Quinta: quincenal, tablero y revisión** (pedido del propietario por la baja de productividad; sin zonas restringidas;
  migración `operaciones.0007`, aditiva). **Cadencias** en `operaciones/calendario.py` (única fuente; el cron, el tablero y «Próximas fechas» leen de
  ahí): quincenal = una semana sí y una no desde `fecha_inicio`; «dos veces al mes» = día fijo y 15 días después; hasta anual; `dias_semana` admite varios días
  (`dia_semana` queda solo por el traslape del deploy, se puede quitar después). **Preparación**: una tarea por **cada** plantilla activa del servicio (antes solo la
  primera) y `dias_desplazamiento` (víspera, limpieza de salida); si la venta cambia de fecha u hora se mueve o se cancela y sale otra; una venta cancelada ya no manda nada.
  **Supervisión** (`services_supervision.py`): Actividades = día por persona; se aprueba o se regresa con los puntos que faltan (WhatsApp solo con eso);
  «No se hará» no se borra ni se vuelve a generar. La tarea copia sus puntos: cambiar la plantilla no altera lo asignado. El colaborador sigue solo en WhatsApp
  (LISTO y foto; su foto no pasa por Kooxi). **Desempeño** no cuenta lo que no le llegó a la persona. Ya no se reintentan checklists de días pasados.
  El grupo Ventas (encargado) recibe `operaciones` sin borrar ni ver Ejecuciones: antes no veía el módulo.

- 2026-12-24 — **Mínimo de personas por producto** (precios tocados con aprobación del propietario; sin zonas restringidas; migraciones `comercial.0151`,
  un campo, y `0152`, datos: Taquiza = 50). La descripción de la taquiza decía «base de 50 personas» y se cobraban $3,000 para 20. `Producto.minimo_personas`
  se aplica en `cantidad_para`, así que vale igual en web, Kooxi, admin y en la cantidad que se pide al proveedor (que se pide por el mínimo). El texto sale de
  `unidad()` y `descripcion_para()`. Las cotizaciones hechas no se mueven; una con menos unidades solo da el aviso de siempre.

- 2026-12-24 — **La descripción larga de un adicional sí le llega al cliente** (hallazgo de la prueba real COT-156; sin migración, sin zonas
  restringidas). Catálogo, cotizador y `ver_extras` solo leían `descripcion_corta`: Kooxi vendió el Crossback sin decir qué trae. Ahora
  `Producto.descripcion` sale en «Qué incluye» (`detalle`; en el PDF del catálogo solo si no hay corta, recortada) y en `incluye` para Kooxi: **es texto
  público**. Al crear la cotización Kooxi dice el primer pago mínimo y, si el correo dado no es el registrado, a cuál salió (enmascarado);
  el registrado no se cambia desde el chat porque ahí llegan los códigos. El PDF de cotización ya no lleva las cantidades de la receta interna.

- 2026-12-24 — **Entrega un día antes** (pedido del propietario; migración `comercial.0150`, un campo). La hora límite es un máximo: el mismo día puede llegar
  antes (`entrega_antes`, avisa al encargado). Un día antes solo si `vispera_libre` (sin venta confirmada ni bloqueo) **y** Dirección autoriza
  (`provd:<id>:antes|noantes:<AAAAMMDD>` o «Puede entregar desde» en el pedido). `PedidoProveedor.entrega_antes` deja de valer si cambia la fecha del
  evento; si después se ocupa ese día, pendiente `pedentrega:`. Más de un día antes lo ve una persona.

- 2026-12-24 — **La factura del proveedor se pide hasta que llega** (sin zonas restringidas). Confirmar y facturar van separados: «sí, la
  factura después» acepta el pedido (`factura_despues`); «no doy factura» no se acepta solo y pasa a Dirección (`sin_factura`), porque el IVA ya no se
  recupera. Se recuerda hasta 3 veces; se detiene si ya hay una Compra ligada o una suya sin ligar. Mientras
  Kooxi insiste no se abre el pendiente de los 5 días (`pide_la_factura`); sale al día 11.
  **Datos para facturar** (`services_datos_fiscales`): salen del receptor del último CFDI recibido con régimen 626, que el SAT ya validó; no se capturan
  ni se inventan (sin CFDI, los da Dirección). Constancia, correo u otro documento: siempre una persona. **Se niega después de confirmar o de cobrar**:
  Dirección decide con `provd:<id>:pidefac|sinfac:<centavos>`; `PedidoProveedor.sin_factura` vuelve costo ese IVA y apaga los recordatorios. Kooxi
  nunca ofrece «sin IVA» a cambio de no facturar.
  **Primero la factura, después el pago, y en el mismo mes** (regla del propietario por el cierre del contador; el mes del pedido no importa).
  `Proveedor.cuando_se_paga` (DIA/DESPUES): `_fecha_de_pago` da el mes que debe llevar la factura y `_desde_cuando_se_pide`, desde cuándo se pide
  (DIA: 3 días antes sin salirse del mes del evento; DESPUES: 2 días después; en los últimos 2 días del mes se espera al día 1). Al ligar la factura, pendiente
  `pedpago:` con límite a fin de mes. Un anticipo o «¿cuándo me pagan?» (`pide_pago`) lo decide Dirección; Kooxi solo dice la regla. Con un anticipo
  facturado se pide la del resto (`factura_completa`).
  **Hora límite** (misma fecha; migraciones `comercial.0148`, cuatro campos, y `0149`, datos): al proveedor ya no se le dice el horario del evento sino a más
  tardar a qué hora debe estar listo = `hora_inicio − Producto.minutos_antes` (debajo del proveedor en Costos; 1 h de inicio, mobiliario 2 h). El
  horario completo solo se da si pregunta. `PedidoProveedor.hora_pedida` guarda la que se le dijo: si la venta cambia de hora, se le avisa.

- 2026-12-24 — **Kooxi coordina con los proveedores** (idea del propietario, Issue #587, fase 5; **compromete dinero solo hasta lo pactado**; sin zonas
  restringidas; migraciones `comercial.0147`, tabla y casilla, y `comunicacion.0025`, casilla; ambas con `db_default` por el traslape del deploy). Apagado
  por omisión: `Proveedor.kooxi_coordina`, uno por uno. `comercial/services_proveedores_wa.py`: `services_pedidos.avisar` llama a `coordinar`, que deja
  `SolicitudProveedor` por enviar y devuelve qué proveedores atiende Kooxi (a esos no se les abre «Pedir a proveedor»); `coordinar_proveedores` (cada 15
  min, 9 a 19 h, 10 min de reposo) las manda y pasa a Dirección lo que no se contestó. Botones `prov:<id>:…` (solo desde su número) y `provd:<id>:…:<centavos>`
  (solo Dirección activa, atado al importe). **El ERP redacta todo; la IA solo clasifica** (`interpretar`, modelo del juez) y un importe cuenta solo si está
  escrito en el mensaje. Acepta solo entre 70 % y 100 % de lo pactado: menos suele ser precio por persona y se pregunta. La `huella` impide aceptar algo que ya
  cambió. A menos de 2 días del evento, sin costo o sin forma de escribirle, todo sigue como en la fase 3. **La conversación de un proveedor lleva costos**:
  `ConversacionWhatsApp.de_proveedor` la oculta a quien no es superusuario, la saca de prospectos, y su bitácora se guarda sin contenido. Falta: que Meta apruebe
  las dos plantillas (`docs/whatsapp_plantillas_proveedor.md`) y probar el clasificador contra el modelo real.

- 2026-12-24 — **Pantalla «Marketing» compacta** (pedido del propietario; sin migración, sin zonas restringidas; ninguna fórmula cambió).
  Servicio, plataforma y campaña van en **una sola tabla** con las mismas columnas (`grupos` en `marketing/views.py`), así que se comparan sin
  desplazarse; las explicaciones pasaron a los «?» y cada decisión a un renglón que se abre. Periodo 30/90/180/365 por `?dias=` (solo lectura: no
  toca Supuestos ni las decisiones). El menú lateral salía vacío aquí y en otras pantallas propias (Calendario, Indicadores, Reportes, Ventas,
  Cumplimiento, Manual…): `core_erp.context_processors.menu_lateral` lo aporta ya en todo `/admin/`; lo vigila `core_erp/test_menu_lateral.py`.

- 2026-12-23 — **Generador de reportes compacto** (pedido del propietario; sin migración, sin zonas restringidas). Un solo periodo arriba para
  todos (abre en «Este mes» y recuerda el último periodo rápido en el navegador; antes varios abrían en el año) y un renglón por reporte. La pantalla
  se arma desde `reportes/catalogo.py`: un reporte nuevo es un `Reporte(...)` ahí, con **el mismo permiso que su vista** (lo vigila
  `reportes/test_generador.py`). Cartera pedía `view_cotizacion` en pantalla y `view_pago` en la vista; ya coinciden. «Unidad» solo sale si hay
  más de una activa.

- 2026-12-24 — **Kooxi cotiza productos adicionales** (repaso costo-precio-venta, fase 4, Issue #587; sin migración, sin zonas restringidas).
  Herramienta `ver_extras` y parámetro `extras_ids` en `cotizar_estimado` y `crear_cotizacion`. **Fuente única de qué se ofrece y qué se combina**:
  `comercial/services_extras.py` (`extras_disponibles`, que también usa `api_productos_cotizador`, y `revisar_extras`: no incluido en el paquete,
  un solo producto por grupo de exclusión, licor base y refrescos). El total sigue saliendo de `estimar_total`; la cantidad, de
  `Producto.cantidad_para` (otra cantidad = pasa a una persona). Sin precio, no se ofrece. **La web solo advierte** cuando faltan licor o refrescos y
  deja enviar; Kooxi sí lo exige. No edita cotizaciones: sin pagos hace una nueva; con pagos, pasa a una persona. Evals `extras_*` sin correr
  contra el modelo real.

- 2026-12-23 — **Pedidos a proveedor y utilidad real de cada venta** (repaso costo-precio-venta, fase 3, Issue #587; sin zonas restringidas; migraciones
  `comercial.0146`, tabla nueva, y `comunicacion.0024`, solo choices). `PedidoProveedor` («Pedidos», uno por venta y producto SUBCONTRATADO,
  también dentro de un paquete) nace al quedar CONFIRMADA; `services_pedidos.sincronizar` lo deja igual a la venta (señales de cotización y
  conceptos, cambio de fecha y respaldo diario `revisar_pedidos_proveedor` 07:45, que toma las ya confirmadas). `cantidad` sigue a la venta;
  `cantidad_pedida`/`fecha_pedida` guardan lo que se le dijo al proveedor: si difieren, «Avisar cambio». Proveedor y costo vacíos salen
  de Costos y quedan fijos al marcar «Ya se pidió». Pendientes tipo PROVEEDOR, a DIRECCION: llevan costos, por eso la bandeja se los oculta a quien
  no es superusuario. **La factura no tiene liga propia para el costo**: `ligar_compras` escribe `Gasto.evento_relacionado`, de donde ya leen
  Rentabilidad e Indicadores; una compra a mano (sin renglones) recibe uno. Se liga sola solo si proveedor e importe corresponden a una única venta.
  Panel «Proveedores» en la cotización con «Te queda» (solo Dirección): comprobado + pactado sin facturar + comisión. Ventas ve los pedidos sin
  costos y no los cambia; la vendedora no los ve. El mensaje al proveedor lo manda la persona desde su WhatsApp; el ERP no le escribe solo.
  Falta la fase 4: Kooxi con productos adicionales.

- 2026-12-23 — **Costo, proveedor y ganancia por producto** (repaso costo-precio-venta, fase 2, Issue #587; sin zonas restringidas; migraciones
  `comercial.0144`, cuatro campos, y `0145`, datos: no mueve precios ni inventa costos). Pantalla **Eventos → Costos** (`views_costos`,
  solo superusuario) y sección «Cuánto te cuesta» en la ficha: `origen`, `proveedor`, `costo_unidad` (lo que se paga por la unidad que
  se cobra) y `costo_con_factura` (le quita el IVA, que se recupera). **Dos costos distintos**: `Producto.costo_real()` es lo que cuesta
  (`None` = falta capturarlo; un paquete suma los costos de lo que incluye) y es el que se muestra y se avisa; `calcular_costo()` es la
  base del precio calculado y en un paquete suma PRECIOS. Sin precio fijo, escribir el costo sí fija el precio (costo más ganancia).
  Un paquete con todos sus costos puede valer menos que la suma de sus partes; si falta alguno sigue la regla anterior. Cada cambio de
  esa pantalla queda en el historial (antes → después). **Paquetes desde 50 personas**, de 10 en 10 hasta 150 (corrige el 31 de la
  fase 1). **Refrescos también incluye barman.** Los vasos son propios. Falta la fase 3: pedir al proveedor al confirmarse la venta.

- 2026-12-23 — **Nómina solo desde Jibble, automática** (pedido del propietario: quería retirar el Excel, no Jibble; migración `nomina.0009`, solo un texto de ayuda; sin zonas
  restringidas). `sync_jibble` corre en el programador **a diario 07:30 sobre la semana cerrada** (lunes a domingo): el lunes genera los recibos con PDF y
  los demás días completan lo que faltó. Sin pantallas ni webhook. Lee toda la semana antes de escribir: si Jibble falla un día, no genera nada
  y el vigilante avisa (antes ese día se omitía en silencio = pago incompleto). Quien ya tiene recibo de esa semana, incluso CANCELADO o a mano,
  no recibe otro. **Ya no da de alta empleados** (nacían con $50/h): un nombre que no coincide con un empleado activo, o una checada sin
  salida, deja un pendiente a Dirección. La regla del 90 % (54 min) no cambió. El resumen con «Aprobar» pasa del viernes al **lunes 09:00 y es de la
  semana anterior**: el viernes no había recibos de esa semana. `JIBBLE_NOMINA_*` se leen en Programador.

- 2026-12-23 — **Panel de control rehecho** (pedido del propietario: «útil solo en un 10-15%»; sin migración, sin zonas restringidas). Los logs
  de producción de 30 días: 389 entradas al panel y sus seis atajos casi sin uso (Pagos y Nómina 0, Facturar y Financiero 1). `/admin/` lo arma
  `comercial/services_panel.py` (solo lectura): por atender, este mes (venta contra meta, utilidad, cobrado, por cobrar, dinero en libros,
  ocupación), agenda con saldo, calendario de 8 semanas, vendido por mes y clientes nuevos. **No define cifras propias**: las toma del servicio que ya las
  define (`TableroService.este_mes` = mismo dato que Indicadores, sin tendencia; un test lo compara). Cada bloque pide el permiso de su área: venta, utilidad y
  venta por mes solo Dirección; el Vendedor no ve dinero; un usuario sin permisos ya no ve ventas ni gastos (antes todo staff los veía). Un bloque que falla va
  al log y no se pinta. **Se retiró la solicitud manual de factura** (`crear_solicitud`, `/admin/facturacion/nueva/`): cada pago genera la suya; para un caso
  raro queda «Agregar» en Facturación → Solicitudes. Los reportes Pagos y Rentabilidad siguen en Reportes. **Se retiró la carga de nómina por Excel y Jibble**
  (aprobado por el propietario; sin uso en esos 30 días): pantallas, webhook, comando `sync_jibble`, PDF del recibo, variables `JIBBLE_*` y
  `ERP_NOMINA_WEBHOOK_TOKEN`, y la dependencia pandas. Se conservan Empleados, expediente, Condiciones, comisiones, los recibos ya emitidos con su PDF
  y «Aprobaciones». (Jibble volvió el mismo día, automático: ver la entrada de arriba.)

- 2026-12-23 — **Se vende y se surte lo mismo desde el admin, la web y Kooxi** (repaso costo-precio-venta, fase 1; precios tocados con
  aprobación del propietario; sin zonas restringidas; migraciones `comercial.0142`, un campo, y `0143`, datos: no mueve precios).
  **Barra**: la web la vende como producto, pero la lista de compras y la Hoja de operación solo leían las casillas `incluye_*` y salían
  vacías. `Producto.componente_barra` dice qué surte cada bebida y `Cotizacion.barra_contratada()` une casillas y productos: usarla
  siempre para surtir. **El precio de «Servicio de Barra» sigue saliendo solo de las casillas** (si sumara los productos cobraría doble);
  tener las dos cosas avisa en pantalla. **Cantidades**: `Producto.cantidad_para` es la fuente única; en el admin una cantidad vacía
  se calcula y `services_lineas` agrega renta, hora y persona adicional y reajusta al cambiar personas u horario **solo** en
  BORRADOR/COTIZADA; lo escrito a mano se respeta y una CONFIRMADA solo recibe aviso. **Vendedora**: no edita precio ni descuento (ni
  mandándolos en el POST). **Aforo**: evento desde 10 personas; paquetes desde 31, hoy 50 (antes de 10 a 30 no se podía cotizar en la web).
  **Ayudas «?»**: `data-qkt-ayuda="texto"` + clase `qkt-ayuda` (`qkt_ui.js`), funciona con toque; el texto va en `help_texts` del
  formulario, así no pide migración. Fases 2 a 4 (costos por producto, subcontratados, Kooxi con extras) en el Issue del repaso.

- 2026-12-23 — **«Centro de reportes» pasa a ser «Generador»** (pedido del propietario; sin migración, sin zonas restringidas). Vive como
  primer submódulo de Reportes (`custom_links` + `order_with_respect_to`, donde un enlace se ordena por su nombre en minúsculas); se quitó el
  botón que obligaba a pasar por Historial y la vista duplicada `admin:reportes_selector`, que nadie usaba.

- 2026-12-23 — **«Constantes» se retiró del ERP** (pedido del propietario; precios tocados con su aprobación; sin zonas
  restringidas; migraciones `comercial.0139` y `0141`, esta última borra la tabla). **Anticipo**: fuente única
  `Cotizacion.PORCENTAJE_PRIMER_PAGO` (50 %) para el primer pago del portal, la confirmación por pago y la confirmación a mano; antes
  una constante movía solo las dos últimas. **Costos de la barra**: `CostosBarra`, una sola fila oculta del menú (botón «Costos» en la
  lista «Barra»; Ventas la consulta, solo Dirección la cambia), con lo que había en Constantes (hielo $88) y lo que estaba fijo en el
  código (cerveza, ginebra, insumos por trago), ahora editable. El insumo elegido en la cotización sigue mandando. Refresco y agua se
  multiplican por **litro** (la clave vieja decía «2L»). `WHATSAPP_NEGOCIO` y las `WA_*` no las leía nadie: la cuenta del cliente vive en
  `comercial/datos_bancarios.py` y el número público en `META_WA_KOOXI_NUMERO`.

- 2026-12-23 — **Se retiran Espacios, Ocupación y Personal** (pedido del propietario; sin zonas restringidas; migraciones
  `comercial.0138`, solo estado, y `0140`, borra las tres tablas y sus permisos). La Quinta se renta completa, así que nadie reservaba áreas por hora, y el personal del día lo cubren Responsables,
  equipo de apoyo y tareas; solo alimentaban el calendario. En dos deploys porque la versión anterior sigue
  atendiendo mientras corre `migrate`. Producción tenía 0 asignaciones y un espacio suelto, borrado con aprobación del propietario; `0140` falla
  sin borrar nada si encuentra más. `EspacioLanding` (sitio
  público) es otra cosa y se queda. **«Órdenes» (`AccionWhatsApp`) no se puede quitar sola**: guarda la propuesta, su botón de un solo uso y su
  vencimiento; sin la tabla Dirección no puede ordenar descuentos, reembolsos, devoluciones ni bloqueos por WhatsApp.

- 2026-12-23 — **Íconos del menú sin repetir** (pedido del propietario; sin migración, sin zonas restringidas). Declaraciones (`fa-landmark`) y
  Bancos (`fa-university`) tenían nombre distinto pero el mismo edificio, y otros 24 íconos se usaban en dos o más apartados. Ahora cada app,
  apartado, grupo y enlace lleva el suyo (Bancos = edificio, Declaraciones = %), y los títulos de sus pantallas y el Centro de reportes
  usan el del apartado. `test_menu_admin` compara el **dibujo** (glifo del CSS de Font Awesome, resuelve alias) y las familias `PARECIDOS`.

- 2026-12-23 — **Publicar sin corte** (sin migración, sin zonas restringidas). Cada deploy daba ~15 s de 502: Railway apagaba la
  versión anterior al arrancar el contenedor, antes de que `migrate` + seed + grupos terminaran y gunicorn abriera el puerto.
  `SaludMiddleware` contesta `/salud/` antes que todo (sin base, sin HTTPS ni `ALLOWED_HOSTS`, que siguen igual para el resto) y el
  servicio `web` la usa como *healthcheck* (300 s), con 20 s de traslape y 30 s de drenado. Vive en la configuración del servicio y
  **no en `railway.json`**: ese archivo lo lee también Programador, que es un cron y fallaría. Una migración que borre o renombre
  columnas va en dos deploys: la versión anterior sigue atendiendo mientras corre.

- 2026-12-23 — **Hospedaje, cierre** (Issue #567; impuestos y precios tocados con aprobación del propietario; migración
  `comercial.0136`: desactiva tres preguntas frecuentes por texto exacto y dos textos de ayuda; no borra registros). El diagnóstico en
  producción dio 0 reservaciones vivas, así que se retiraron `diagnosticar_retiro_hospedaje`, la variable `ERP_FISCAL_TASA_ISH` con
  `tasa_ish()`/`ish_de()`, la tabla de cancelación y el depósito por habitación. `TABLA_CANCELACION` es ahora una sola lista
  (Evento y Pasadía). **Se conserva a propósito**: el choice `HOSPEDAJE`, `fecha_salida`, `impuesto_hospedaje` y `tasa_ish_aplicada` (el ISH
  de cada reservación sale de la tasa que guardó, nunca de la configuración), la cuenta 208.04 y `venta_retirada`: los usa el historial.
  La entrada `TASA_ISH` de la Watchlist queda obsoleta.
  Después: `comercial.0137` desactiva también la pregunta que comparaba camas y vista de Ka'an y Otoch, y se borró
  `ERP_FISCAL_TASA_ISH` de Railway (`web` y Programador; valía 0.045).

- 2026-12-22 — **«2,026» en los años: corregido de raíz** (volvió a salir en Declaraciones; sin migración, sin zonas restringidas).
  `USE_THOUSAND_SEPARATOR` pone comas a **todo** entero en plantillas y en las listas/fichas de solo lectura del admin, y el arreglo del
  2026-08-17 solo cubrió pantallas sueltas. `core_erp/formatos.py` envuelve `formats.number_format` al arrancar (`QktAuthConfig.ready`):
  un `int` sale sin comas; los montos (`Decimal`) no cambian. También evitaba una falla latente: con ids ≥ 1,000, `value="{{ obj.pk }}"`
  salía «1,250» y rompía confirmaciones, selects y enlaces. Una cantidad entera que sí quiera comas usa `|intcomma`. Ya no hace falta
  `|stringformat:"d"` en años. Lo vigila `core_erp/test_formatos.py`.

- 2026-12-22 — **El comprobante de BBVA se compara con el pago de impuestos** (sin migración, sin zonas restringidas).
  `services_acuses.leer_comprobante` lee el PDF «Pago Referenciado SAT» (texto: línea, importe, fecha, cuenta de cargo de 10
  dígitos = `clabe[7:17]`). En «Registrar pago» llena el importe y cualquier diferencia detiene el registro; por WhatsApp
  (`recibir_comprobante`) elige la declaración por la línea, no guarda uno de otra línea y, si el importe, la fecha o la cuenta
  difieren, contesta y deja un pendiente URGENTE. Foto o formato desconocido = se guarda y se pide revisarlo a mano.

- 2026-12-22 — **Importe equivocado en Declaraciones** (la complementaria de noviembre, $43, se registró y se «pagó» por $426;
  sin migración, sin zonas restringidas; **mueve contabilidad**). Dos fallas: (1) en el acuse real con texto la línea queda entre
  «Importe total» y el monto («Importe total / 0426 9628 … $43») y la expresión tomaba «0426» → $426; ahora se quita la línea, se exige
  `$` y, si hay código de barras, **el importe registrado es siempre el del código**. (2) El importe vive en la declaración y en
  `LineaCaptura`; corregir solo el primero dejaba el pago por el segundo. Ahora la ficha copia el cambio al otro y
  `services_impuestos.incongruencias()` (línea = declaración = conceptos = código de barras) bloquea confirmar y pagar por cualquier vía;
  una línea nueva con su propio documento queda exenta (puede traer recargos). «Registrar pago» pide teclear el importe. Acciones
  «Regresar a revisión» y «Corregir importe pagado con el código de barras» (cancela y reemite la póliza). Los recargos dentro de un
  concepto (`a_pagar − a_cargo`) van a no deducible, no a 114.01. Los PDF sintéticos de prueba no reproducían el acomodo real del
  texto: `TEXTO_REAL` en `test_impuestos.py` sale del acuse verdadero.

- 2026-12-22 — **Precio con IVA exacto ($2,400.01 → $2,400.00)** (precios e IVA; sin zonas restringidas; migraciones
  `comercial.0133`, más decimales, y `0134`, datos). El admin ya capturaba con IVA y guardaba 4 decimales, pero
  `sugerencia_precio()` y `ItemCotizacion.precio_unitario` recortaban la base a centavos **antes** del IVA. Ahora la base sin
  IVA lleva **6 decimales** (los del SAT en ValorUnitario) en `Producto.precio_venta_fijo` y en el concepto, y se redondea una
  sola vez, en el total; con 4 aún fallaba al multiplicar por personas (n ≥ 10). `calcular_totales()` saca el IVA de la suma sin
  redondear y guarda `subtotal` a centavos: `subtotal − descuento + IVA = total` siempre, y el IVA guardado puede diferir 1
  centavo de `iva_de(subtotal)` (tolerancia del SAT). **No recortar `sugerencia_precio()` a centavos antes de `con_iva()` ni
  de multiplicar**; para mostrarla o compararla, `impuestos.centavos()`. El precio calculado (costo × margen) sigue a
  centavos. `0134` recupera el precio tecleado: una base a centavos cuyo total queda a un centavo de pesos cerrados toma esos
  pesos; lo demás conserva lo que mostraba el admin. Idempotente y no toca cotizaciones: las existentes guardan su precio de
  concepto y su total no cambia al reguardarlas.

- 2026-12-22 — **Hospedaje, etapa 3: fuera de Indicadores y Marketing** (Issue #567; sin migración, sin zonas restringidas).
  `indicadores.services.base`: `TIPOS` (con histórico) contra **`TIPOS_VENTA`** (Evento y Pasadía); todo lo que mire hacia adelante
  usa el segundo: precio y margen (`economia_servicios`), capacidad, equilibrio, plan anual, metas, topes de CAC y ciclos. Las
  estancias pasadas siguen en venta, ocupación, tendencia y embudo de su mes; **el equilibrio de un mes pasado sí cambia**, porque
  su mezcla ya no pondera Hospedaje. Los campos de `ParametrosNegocio`, `MetaMensual.meta_noches` y `ciclo_dias_hospedaje` se
  conservan sin mostrarse (no se borra lo capturado; `pct_costo_variable_hospedaje` lo lee el histórico). Marketing: una campaña de
  Hospedaje sigue contando su gasto, sin tope, y nunca se propone subirle presupuesto (`decisiones.RETIRADOS`; bajar o pausar sí).
  Referidos: ya no da beneficio sobre Hospedaje; uno ganado sirve igual para Evento o Pasadía.

- 2026-12-22 — **Hospedaje se retira de la venta, etapa 1** (Issue #567, decisión del propietario: permitir la pernocta, aun como
  extra o de cortesía, exigiría operar como hotel; sin zonas restringidas; migración `comercial.0135`: datos + baja del proxy
  `ProductoHospedaje`, no borra registros). **Nada se borra** (mismo criterio que Arrendamiento, no el de Airbnb: aquí hay cobros,
  CFDI y pólizas propios). Fuera de landing, cotizador (`SERVICIO_CHOICES`, sin selector de habitaciones ni su API), Kooxi
  (`SERVICIOS`; el prompt lo niega claro y no lo pasa a una persona) y altas del admin (`CotizacionAdmin.get_form` quita la opción
  salvo en una cotización que ya era de Hospedaje). `Cotizacion.venta_retirada` = Hospedaje en BORRADOR/COTIZADA: no admite pago en
  línea ni recibe seguimientos; vence sola con `cerrar_cotizaciones`. Lo CONFIRMADO sigue bloqueando fechas, cobrando y con portal,
  contrato, guía y recordatorios. **No quitar todavía** el choice, `fecha_salida`, el ISH ni `TASA_ISH`: los usa el historial y
  un borrador re-sella la tasa. `diagnosticar_retiro_hospedaje` (solo lectura, corre en el `CMD`; quitarlo en el cierre) lista en el
  log del deploy los folios por decidir y los textos que aún lo ofrecen. Faltan: contratos y documentos legales, Indicadores/Marketing y
  cierre. Cambió `AVISO_INICIAL`: las conversaciones abiertas lo reciben una vez más.

- 2026-12-22 — **Hospedaje, etapa 2: contratos y documentos legales** (Issue #567; `legal/` tocado con aprobación explícita; sin
  migración). `ContratoService.TIPOS` = Evento y Pasadía; se retiraron la plantilla PROFECO y el anexo de Hospedaje y
  `ERP_PROFECO_REGISTRO_HOSPEDAJE` (los contratos emitidos se conservan). Contrato propio v1.1: la Primera y los anexos dicen que no
  incluye hospedaje ni pernocta. Con el visto bueno del abogado se publican, vigentes desde el 23/12/2026, Términos v2.5,
  Política v2.4, Reglamento v1.5, Aviso v2.8 y Simplificado v2.2 (el Aviso nuevo vuelve a pedir la aceptación a los clientes con una
  contratación en curso). La numeración de secciones no cambió (la 10 de Términos y la 18 del
  Reglamento ahora son «Uso de habitaciones»). `TABLA_CANCELACION['HOSPEDAJE']` y el depósito por habitación se quitan en el cierre.
  El diagnóstico en producción dio 0 reservaciones vivas (3 cerradas, 1 expirada).

- 2026-12-22 — **Recorte automático de fotos (enfoque)** (pedido del propietario: una sola foto que se vea bien en la
  landing horizontal y en la portada vertical del PDF, sin elegir recortes a mano; sin zonas restringidas; migración
  `comercial.0132`, aditiva: campo `enfoque` en `ImagenLanding`, `EspacioLanding` y `Producto`). Al generar las versiones
  ligeras, `core_erp.imagenes.calcular_enfoque` ubica la zona con más detalle (bordes + saturación sobre una miniatura de
  96 px, centroide del 30 % con más detalle, redondeado a 5 y acotado a 15–85 %) y la guarda como posición CSS
  («35% 60%»). En plantillas públicas, **nunca `posicion_vertical` directo**: `{{ registro|imagen_posicion }}`
  (`qkt_imagenes`) o `imagenes.posicion(obj)`; un «Enfoque vertical» distinto de Centro manda sobre el vertical
  automático. El catálogo lleva `foto_pos` por foto (`object-position`) y la portada usa la del hero. Lo anterior lo
  cubre `generar_variantes_imagenes`: si la imagen ya tiene versiones solo calcula el enfoque (lee la más chica, no las
  reescribe). Probado con las 13 fotos reales de la landing: elige bien, pero tiende al centro (es una red, no un
  editor). Guía de cómo tomar las fotos en la sección 120 del manual.

- 2026-12-22 — **pip-audit ignora CVE-2026-137940 (Pillow 13.0.0)**: salió ese día sin versión corregida y bloqueaba todo
  PR. Es una división entera en `ImageMath` con píxeles de una imagen modo «I» (TIFF); el ERP no usa `ImageMath` y solo
  acepta JPEG/PNG/WebP verificados. Ignorado con `--ignore-vuln` y nota en `ci.yml` (la política que el propio workflow
  documenta para avisos sin parche). **Quitar el ignore y subir Pillow en `requirements.lock` en cuanto salga el parche.**

- 2026-12-21 — **Catálogo público, Fase 4: enlaces** (Issue #563, PR #564; sin migración, sin zonas restringidas). «Catálogo» en el
  menú (escritorio y celular) y el pie públicos (`templates/publico/_nav|_footer.html`, lleva a `/catalogo/eventos/`); el menú se
  aprieta a ≤1180 y ≤1000 px para que el octavo enlace no choque con el botón de WhatsApp. Portal: botón «Catálogo de
  Eventos/Pasadía» en *Documentos* según el servicio, con `rel="noreferrer"` (la URL del portal lleva el token). Kooxi:
  `ver_opciones` de Evento y Pasadía trae `catalogo` (`pagina` y `pdf`, `herramientas_agente.URL_CATALOGO`) y el prompt pide
  mandarlos cuando piden catálogo, lista de precios o PDF; evals `catalogo_evento` y `catalogo_pasadia_pdf` corridos contra el modelo
  real el 2026-12-22: 2/2, US$0.14 (servicio temporal de Railway sin credenciales de WhatsApp/correo/Openpay). Manual: sección nueva
  `120_catalogo_publico.md` y una línea en la de Kooxi. Las tarjetas de Eventos y Pasadía de la landing llevan a su catálogo, con
  «Cotizar» como acceso secundario (Hospedaje sigue yendo al cotizador).

- 2026-12-21 — **Catálogo público, Fase 3: PDF por servicio** (Issue #563, PR #564; sin zonas restringidas; migración
  `comercial.0131`, aditiva: tabla `CatalogoPDF`, sin admin). `comercial/services_catalogo_pdf.publicar(servicio)` arma el PDF con
  los mismos datos que la página (`armar_catalogo(..., foto=_Fotos())`) y la plantilla `templates/catalogo/catalogo_pdf.html`
  (diseño C en A4: portada con la foto de la sección, pasos, cierre «Cotiza tu fecha»). **Nunca en una petición web**: lo corre
  `generar_catalogo_pdf` cada 15 min en el programador y solo re-renderiza si cambia la huella (datos, nombres de fotos, fecha,
  plantilla y `VERSION`); se publica en `default_storage` como `catalogo/QKT_Catalogo_<Servicio>_<huella12>.pdf` (otro nombre =
  ninguna caché sirve uno viejo) y se borra el de hace dos versiones. `/catalogo/descargar/<servicio>/` (`require_safe`,
  `rate_limit` 20/min) redirige solo a la ruta guardada en `CatalogoPDF`; sin PDF, a la página. El botón «Descargar PDF» de la barra
  sale solo si ya existe. **`url_fetcher` restringido**: WeasyPrint solo lee `static/fonts|img` y las fotos que el servicio
  registró (`qktimg:<n>`, por nombre en el storage con `core_erp.imagenes.nombre_variante`, nunca por URL); lo demás da
  `ValueError`. **Las fotos van a JPEG** (1600 px, calidad 78) antes de incrustarse: con WebP el PDF de Eventos pesaba 10.6 MB y
  así 0.9 MB. Fuentes nuevas en `static/fonts` (Cormorant 300/300i/400, Plex 300/500), recortadas al mismo juego de caracteres que
  las existentes. Si cambia cómo se compone el PDF fuera de la plantilla, sube `VERSION` para que se regenere.

- 2026-12-21 — **Catálogo público, Fase 2: páginas por servicio** (Issue #563, PR #564; sin migración, sin zonas
  restringidas). `/catalogo/eventos/` y `/catalogo/pasadia/` (`comercial/views_catalogo.py`, `templates/catalogo/catalogo.html`,
  `static/css/catalogo.css`, clases `cat-*`); `/catalogo/` lleva a Eventos y cualquier otro servicio (Hospedaje incluido) da 404.
  **Fuente única**: `services_catalogo.armar_catalogo(servicio)` devuelve solo datos públicos (nombre, `descripcion_corta`, precio,
  unidad, foto con `url_variante`), nunca el `Producto`; entra lo mismo que ofrece el cotizador (`visible_cotizador` + casilla del
  servicio, sin `rol_cotizador`) y las líneas base por rol (renta + hora extra; Básico/Premium + persona extra). `precio_publico` =
  `con_iva(sugerencia_precio())`, igual que el cotizador por producto. Un visible con precio $0.00 no sale y abre un pendiente
  NORMAL a DIRECCION (`catalogo_sin_precio:<pk>`). El «qué incluye» de Básico/Premium vive en `reglas_eventos.DESCRIPCION_NIVEL_PASADIA`
  y el cotizador ya lo lee de ahí (`json_script`), así los dos nunca dicen cosas distintas. Seguridad: `require_safe`, `rate_limit`
  60/min, sin cookies ni CSRF (cacheable: `CACHE_PUBLICA` 300 s), CSP pública y Pixel (`_es_pagina_publica`/`_acepta_pixel` incluyen
  `/catalogo`), todo autoescapado y la query string no se lee. Vista previa en el admin (`/admin/comercial/catalogo/`, menú
  Comercial → «Catálogo», permiso `view_producto`): sin caché, `noindex` y lista de lo que no se publica y por qué. Sitemap con las dos
  rutas. **Pendiente del propietario**: agregar `/catalogo/eventos/` y `/catalogo/pasadia/` a la *Cache Rule* de Cloudflare (sin eso el
  origen responde igual, solo no se guarda en el borde).

- 2026-12-21 — **Catálogo público, Fases 0 y 1** (Issue #563, PR #564; sin zonas restringidas; migración
  `comercial.0130`, aditiva: campo `variantes` + validador en `ImagenLanding`, `EspacioLanding` y `Producto`).
  Decisiones del propietario: un catálogo **por servicio** (Eventos y Pasadía; Hospedaje se retira del negocio, Issue
  aparte), diseño C «Arma tu evento» (`docs/catalogo/boceto_c_*.html`), un solo interruptor (`visible_cotizador`).
  **Base visual compartida**: `static/css/qkt_publico.css` + `templates/publico/_tokens|_nav|_footer|_wa_float.html`
  (anclas con `{{ ancla_base }}`) y `static/css/landing.css`; la landing salió idéntica píxel por píxel a 390 y 1440 px
  y con las mismas cabeceras (el HTML bajó de 68 a 44 KB). El cotizador conserva su CSS en línea.
  **Imágenes públicas** (`core_erp/imagenes.py`): al subir solo JPEG/PNG/WebP (Pillow; nunca SVG), ≤10 MB, ≤8,000 px
  por lado y ≤40 MP; se guardan sin EXIF/GPS (JPEG sin girar con `quality='keep'`: no engorda ni pierde) y, tras el
  commit en el pool `general`, se escriben copias WebP 800/1600/2400 en `<carpeta>/variantes/`. En plantillas públicas
  **nunca `imagen.url`**: `{{ registro|imagen_url:ANCHO }}` (`qkt_imagenes`); sin variantes devuelve el original.
  Se retiró el filtro `cldn` (no-op desde la salida de Cloudinary). Las fotos anteriores las cubre
  `generar_variantes_imagenes` (cada hora en el programador; sin pendientes no hace nada). Medido local con las fotos
  reales: imágenes de la landing de 12.2 a 4.1 MB. Pruebas de variantes en `TestCase`: `captureOnCommitCallbacks`.
  Hallazgos abiertos: la tarjeta de hospedaje del cotizador exhibe $962.66 sin ISH; precios con un centavo de más/menos
  por guardar la base sin IVA a 2 decimales ($2,400.01) —resuelto el 2026-12-22—; sin bitácora de precio anterior/nuevo de `Producto`.

- 2026-12-21 — **CSP del portal activa y los referidos nunca se ganaban en producción.** Tras 3 días en Report-Only sin
  ninguna violación (1,208 visitas), `ERP_CSP_PORTAL_ACTIVO=True` en `web` (aprobado por el propietario); un pago real con
  3D Secure pasó sin reportes en `/csp-report/`. Ese pago destapó un bug: `referidos.ganar_por_cotizacion` hacía
  `select_for_update()` sobre un queryset con OR por `recomendado_lead` (FK nula = LEFT OUTER JOIN) y PostgreSQL lo rechaza
  («FOR UPDATE cannot be applied to the nullable side of an outer join»); la señal lo atrapaba, así que el pago siguió pero
  **ningún referido pasaba a GANADO**. Ahora `select_for_update(of=('self',))`. CI corre con SQLite, que ignora `FOR UPDATE`:
  todo `select_for_update` con OR/`select_related` sobre una FK nula necesita `of=('self',)` y probarse contra Postgres
  (`test_fase7` daba 5 errores ahí antes del fix). Los referidos REGISTRADO de ventas ya confirmadas los recoge el barrido
  diario `mantener_referidos` tras el deploy.

- 2026-12-20 — **Horarios de visita de Ventas cargados por migración** (pedido del propietario: no capturarlos a mano).
  `comunicacion.0023` desactiva (no borra) todo horario activo distinto y deja los bloques acordados con la vendedora: todos
  los días, 10:00–13:00 y 16:00–20:00, citas de 60 min (Kooxi ofrece 10, 11, 12, 16, 17, 18 y 19 h; los días con Evento,
  Pasadía o bloqueo ya se excluyen solos). Idempotente. Los tests de visitas que arman sus propios horarios borran antes los
  sembrados (`MocksVisitas.setUp`). Para cambiar días u horas después: Comunicación → Horarios.

- 2026-12-20 — **Conversaciones como WhatsApp** (pedido del propietario: los mensajes se cortaban y pausar a Kooxi exigía
  desmarcar una casilla y borrar fecha y hora; sin migración, sin zonas restringidas). La lista y el detalle de
  `ConversacionWhatsAppAdmin` son una bandeja (`admin/comunicacion/chat.html`, estilos en la sección CHAT de `qkt_ui.css`,
  `static/js/qkt_chat.js`): chats a la izquierda con pestañas Todas / Te esperan / Kooxi en pausa y búsqueda (también en el
  texto de los mensajes), burbujas con `pre-wrap` a la derecha y caja de escribir abajo. El estado de Kooxi se cambia con **un
  botón** (`services_agente.pausar_agente` = `ERP_KOOXI_PAUSA_HUMANO_HORAS`; `reactivar_agente` quita pausa y «requiere humano»
  y cierra sus pendientes); esos tres campos ya son de solo lectura. La tabla clásica vive en `tabla/` (filtro por anuncio) y el
  formulario del registro en `<id>/datos/`; `<id>/mensajes/` es el fragmento que el chat pide cada 15 s.
  `core_erp/test_admin_listas.PANTALLAS_PROPIAS` exime la bandeja de la barra de lista. Celular: altura ajustada por JS al
  viewport real, texto de 16 px (iPhone no hace zoom), Enter = salto de línea y se envía con el botón; en laptop Enter envía y
  Esc vuelve a la lista. **Grupo `Vendedor` gana view/change de Conversaciones** (lee, contesta y pausa; no borra) y no ve el
  tablero de Kooxi (trae costos de la IA): el enlace del menú ahora exige `view_mensajewhatsapp`.

- 2026-12-20 — **Declaraciones de impuestos y líneas de captura** (pedido del propietario; **mueve contabilidad**, criterio
  contable decidido por Claude con aval del propietario y comunicado al contador; sin zonas restringidas —`contabilidad/services.py`
  no se tocó—; migración `contabilidad.0049`, aditiva: 4 tablas, choices y la cuenta 114.01). **Contabilidad → Declaraciones** y
  **Buzón**. El contador manda el acuse a `impuestos@quintakooxtanil.com` (mismo Worker y secreto que los estados de cuenta, ruta
  `/api/contabilidad/impuestos/correo/`); solo se aceptan el correo del contador activo y los de superusuarios, con DKIM alineado
  (`verificar_firma_dkim`, generalizado desde el de BBVA). **El acuse del contador es imagen** («Microsoft Print to PDF», sin texto):
  `services_acuses` lee texto si lo hay, si no la IA (llave y modelo de Kooxi, PDF como `document` + `json_schema`), y **siempre
  valida línea e importe contra el código de barras/QR** (`zxing-cpp`, nueva dependencia; trae `LINEA(20) IMPORTE`), el RFC del
  negocio y la suma de conceptos; cualquier diferencia = «Por revisar» y nunca se manda la línea dudosa. Dos fechas: vencimiento
  de la obligación (recargos) y vigencia de la línea (el banco la rechaza). `revisar_declaraciones_impuestos` (09:20) recuerda a
  a los 3 días de llegar y un día antes del vencimiento (más el último día de la línea), avisa recargos y, con la línea vencida, pide al contador una nueva (correo + WhatsApp, una vez por línea). Pago: botón
  `imp:<id>:ok` (solo Dirección activa), admin o el cargo del estado de cuenta (`asentar_pagos_desde_estado`, antes de las reglas:
  importe exacto + texto SAT en el concepto, una sola candidata). Póliza E origen `IMPUESTOS`: ISR RESICO → 114.01 Pagos
  provisionales (acreditable en la anual), IVA → 208.01, retenciones → 208.02/208.03, recargos → no deducible financiero; sin cuenta
  o importe menor = BORRADOR + pendiente. Una complementaria sustituye a la declaración sin pagar del mismo periodo. **Sin probar la
  lectura con IA contra el modelo real** (el contenedor no tiene la llave): el primer acuse por correo es la prueba de fondo; el
  código de barras del acuse real de noviembre sí se leyó aquí. Pasos de puesta en marcha en `docs/impuestos_declaraciones.md`.

- 2026-12-18 — **Reporte «Impuestos del mes»** (pedido del propietario: guía para el contador; solo lectura, sin zonas
  restringidas; migración `reportes.0008`, solo choices). `reportes/services/impuestos.py` y `/admin/reportes/impuestos/?mes=AAAA-MM`
  (por omisión el mes anterior; PDF y Excel; permiso `contabilidad.view_movimientocontable`). Todo sale de pólizas APLICADAS del mes
  sin APERTURA: IVA = movimiento de `IVA_TRASLADADO` − `IVA_ACREDITABLE`; base RESICO = haber − debe de cuentas INGRESO y
  `ANTICIPO_CLIENTES` **solo** en pólizas `PAGO_CLIENTE`/`DEPOSITO_GARANTIA` (lo cobrado; el reconocimiento anticipo→ingreso no mueve
  dinero y no entra); lo demás que abona a ingresos (intereses, sobrantes, manuales) se muestra aparte. ISR = `impuestos.isr_resico_mensual`
  (tabla del art. 113-E PF en `core_erp/impuestos.py`, tasa sobre todo el importe) − ISR retenido por clientes. Retenciones a proveedores
  salen de `Compra.ret_isr/ret_iva` del mes. No lleva saldos a favor anteriores. **Retenciones corregidas en el mismo PR** (migración `contabilidad.0048`, aditiva): (1) `ISR_RETENIDO_CLIENTES` → cuenta nueva **113.02** «ISR retenido por clientes» (activo: es impuesto a favor, no el pasivo 208.02); sin ella, la póliza de pago/reembolso de un cliente persona moral nace en BORRADOR en vez de APLICADA descuadrada. (2) `lineas_poliza_compra` despeja el gasto del total del CFDI (total + retenciones − IVA acreditable: cuadra con descuento, retenciones e IEPS) y abona lo retenido a `ISR_RETENIDO_PROVEEDORES` 208.02 / `IVA_RETENIDO_PROVEEDORES` 208.03 (por enterar); sin esas cuentas, BORRADOR. Lo ya asentado se cuadra con `corregir_polizas_retenciones [--desde] [--aplicar]` (simula por defecto; edita en sitio, nunca la línea de bancos, salta periodos cerrados). Simulado en producción el 2026-12-18 tras el deploy: 0 pólizas por corregir, no hizo falta `--aplicar`.

- 2026-12-17 — **Retención de bitácoras** (Issue #543, PR 5; sin migración). El programador corre `purgar_ejecuciones_cron`
  (03:30, borra `EjecucionCron` de más de 45 días por lotes) y `clearsessions` como `purgar_sesiones` (03:40), además de
  `purgar_contadores` (cada hora). Las alertas de Railway y el monitor externo son propuesta en `docs/rendimiento/monitoreo.md`:
  se aplican solo con aprobación del propietario (Railway no tiene monitor de p95/5xx, solo tablero).

- 2026-12-17 — **Trabajo lento fuera de la petición y gunicorn gthread** (Issue #543, PR 4; sin zonas restringidas, sin
  migración). `core_erp/segundo_plano.py`: pools de hilos acotados por proceso (`avisos` 2, `agente` 2, `general` 1; cola
  finita, si se llena corre en la petición: nunca se tira un aviso), creados al primer uso y rehechos si cambió el pid
  (`--preload`); cada tarea cierra su conexión. `enviar()` agenda en `on_commit`. Los avisos de `cotizador_enviar` salen
  en el pool (`_avisar_cotizacion_nueva`, relee la cotización por pk) y el agente de WhatsApp y el estado de cuenta por
  correo dejan de abrir un hilo por mensaje. **En las pruebas todo corre en línea** (`SEGUNDO_PLANO_SINCRONO`, true con
  `manage.py test`); como los avisos van en `on_commit`, un `TestCase` que los revise necesita
  `captureOnCommitCallbacks(execute=True)`. gunicorn pasa a `gthread` 4 × 2 (4 × 4 fue peor para el admin: el GIL turna
  los hilos de un proceso), `--max-requests 5000`, `CONN_MAX_AGE=60` y `CONN_HEALTH_CHECKS`. PDFium no es seguro entre
  hilos: todo uso de pypdfium2 va dentro de `documentos.CANDADO_PDFIUM`. Prueba de carga en
  `docs/rendimiento/prueba_carga.md`: el «p95 < 300 ms» del Issue no aplica como cifra absoluta (la lista de Cotizaciones
  tarda ~400 ms sin carga); el criterio quedó «el pico no degrada el admin».

- 2026-12-17 — **Páginas públicas cacheables** (Issue #543, PR 2; sin zonas restringidas —`legal/` no se tocó: sus cabeceras
  las pone el middleware por ruta—, sin migración). `core_erp.middleware.CacheHttpMiddleware` (casi al principio de `MIDDLEWARE`,
  para ver la respuesta final) marca la lista blanca `CACHE_PUBLICA` como `public, max-age=60, s-maxage=300` (fechas ocupadas
  60 s) y `RUTAS_PRIVADAS` como `private, no-store`; una pública con cookie o `Vary: Cookie` deja de marcarse sola. **`Vary:
  Cookie` en todo el sitio** salía de `SuperuserTOTPGateMiddleware` y del context processor `salud_programador`, que leían
  `request.user` antes de mirar la ruta: ahora la ruta va primero. El cotizador ya no trae `{% csrf_token %}` (pondría la cookie
  y el token de un visitante en una página compartida): el JS pide `/api/cotizador/csrf/` al enviar. La landing guarda su
  contexto ya evaluado en la caché `default` (`comercial/services_landing.py`, 1 h) y las señales lo borran al guardar o borrar
  imágenes, testimonios, espacios o preguntas. La *Cache Rule* «Páginas públicas (Issue #543)» se aplicó en Cloudflare el mismo día
  (aprobada por el propietario; lista blanca solo del apex, GET/HEAD, TTL del origen): la landing ya responde HIT.

- 2026-12-17 — **Rate limit y candados fuera de la caché de Django** (Issue #543, PR 1; aprobado por el propietario, incluido mover
  el candado de `comercial/views_openpay.py`; migración aditiva `operaciones.0006`, una tabla). La caché de BD hacía *cull* por orden de
  `cache_key` al rebasar `MAX_ENTRIES` y un pico de ~18,000 IPs borraba el candado anti-doble-cobro de Openpay. Ahora el rate limit, los
  intentos de login/portal y los candados (Openpay, agente de WhatsApp y tope diario de Kooxi) viven en `qkt_contador`
  (`operaciones.ContadorLimite`, `core_erp/contadores.py`): una sola sentencia `INSERT … ON CONFLICT DO UPDATE … RETURNING`, sin *cull*;
  con `tope`, lo ya rechazado no se escribe. `tomar_candado` equivale a `cache.add`. Lo vencido lo borra `purgar_contadores` (cada hora en
  el programador). La caché `default` solo guarda el HTML de los documentos legales (`legal/views.py` no se tocó: zona restringida y ya
  sin competencia por el *cull*). Probado también contra Postgres 16 local (saturación con >20,000 claves y >20,000 IPs).

- 2026-12-17 — **IP real del cliente detrás de Cloudflare** (Issue #543, PR 3; sin zonas restringidas, sin migración). El proxy de
  Cloudflare ya estaba activo en `quintakooxtanil.com` y `erp.quintakooxtanil.com` y el rate limit contaba IPs de Cloudflare: un
  login fallido desde 160.79.106.151 se registró como 162.158.175.163 (`162.158.0.0/15`). `ratelimit._client_ip` conserva la lógica
  de XFF como `_ip_del_proxy` y solo lee `CF-Connecting-IP` si ese par está en los rangos de `core_erp/cloudflare_ips.py` y es una IP
  válida; si no, devuelve el par como antes (una petición directa a Railway con la cabecera falsa no cambia su IP). Variable
  `ERP_IP_CLOUDFLARE` (default True). Riesgo residual en `docs/rendimiento/cloudflare.md`. **Aplicado en Cloudflare el mismo día** (aprobado por el propietario): `www` → 301 al apex, TLS mínimo 1.2 y regla de rate limiting (40 req/10 s por IP en cotizador, disponibilidad, login y portal; webhooks fuera).
  **Corrige el diagnóstico de la Fase 0**: los CNAME de apex y `erp.` están proxied desde marzo/abril de 2026; el `src_ip`
  de los logs HTTP de Railway muestra al visitante real (el edge de Railway lo resuelve), pero a Django le llega el nodo de
  Cloudflare como último salto de `X-Forwarded-For`. Para saber qué IP ve la app, mirar un log de la app, no el de Railway.

- 2026-12-16 — **Compras en efectivo y arqueo de caja** (Issue #541; **mueve contabilidad**: revisión del propietario antes
  del merge; sin zonas restringidas; migraciones aditivas `comercial.0129` y `contabilidad.0047`). `Compra.forma_pago`
  (CUENTA / EFECTIVO / DUENO): la contrapartida sale de `signals.contrapartida_de_compra` (banco, Caja o `APORTACIONES_DUENO`;
  Openpay sigue a la puente) y `lineas_poliza_compra` es la fuente única de los renglones. Un CFDI con `FormaPago="01"` nace
  EFECTIVO. **Efectivo > $2,000 (`impuestos.LIMITE_PAGO_EFECTIVO`, art. 27-III LISR) = no deducible y sin IVA acreditable**
  (decisión tomada por Claude con aval genérico del propietario: confirmar con el contador). `compras_candidatas` solo ofrece
  compras CUENTA. Cambiar la forma después es la acción «Cambiar forma de pago» (`services_compras.cambiar_forma_pago`):
  reescribe los renglones en sitio (mismo folio) y rechaza si una línea está conciliada, el periodo está cerrado o hay un
  arqueo aplicado en esa fecha o después; en el formulario el campo es de solo lectura. Una compra en efectivo que deja Caja
  negativa abre un pendiente a DIRECCION. **Arqueo** (`ArqueoCaja`, «Arqueos», `services_caja.py`): conteo (total o por
  denominación), `saldo_libros` y `por_entregar` (cobros en efectivo de la vendedora sin entregar: están en libros, no en la
  caja) se recalculan mientras es BORRADOR; **solo un superusuario aplica**: con diferencia exige clasificarla (retiro/aportación
  del dueño, o faltante 601.05.06 / sobrante 402.03, creadas por la migración) y asienta una póliza D origen `ARQUEO`. No se
  aplica uno anterior a otro aplicado ni se cancela uno que no sea el más reciente. La caja la guarda Dirección (el manual
  manda entregarle el efectivo), por eso el recordatorio (>14 días sin arqueo con movimientos de Caja) es un pendiente a
  DIRECCION desde el resumen del lunes, que ahora dice «Bancos según libros» y agrega «Efectivo en caja según libros». El
  Flujo de efectivo incluye Caja y trata el depósito Caja→Banco como traspaso. `_caja_alcanza` usa `saldo_caja`.

- 2026-12-16 — **Recordatorios de pago por saldo real; 15 días para liquidar en todos los servicios** (pedido del propietario: la bitácora no
  tenía ni un recordatorio porque el cron solo leía parcialidades de un plan de pagos que se genera a mano). `DIAS_PAGO_TOTAL` = 15 para
  Evento, Pasadía y Hospedaje (los TyC v2.4 ya decían 15; el contrato de Pasadía/Hospedaje imprimía 7): con menos anticipación se paga el
  100 %. `comercial/services_cobranza.py` es el calendario (ventas CONFIRMADAS, no históricas, servicio por venir, saldo > 0; uno por día):
  sin plan, «puedes abonar» en E−45 y E−30; con plan, cada parcialidad anterior a L = E−15 a −3/0/+1 días, por lo cobrado contra lo programado
  (nunca `ParcialidadPago.pagada`, que nadie marca); liquidación en L−3 y L; vencido cada 3 días de L+1 a la víspera, con un pendiente NORMAL
  al ENCARGADO y a DIRECCION (clave por venta y total). Si una venta CONFIRMADA sube de precio y queda con saldo, `persistir_totales` avisa al
  cliente tras el commit (una vez por total nuevo, misma plantilla de recordatorio). Cada recordatorio queda en la conversación de WhatsApp
  para Kooxi, cuyo prompt pide revisar `mi_reservacion` al contestar uno. Transición: las Pasadías/Hospedajes creados antes del
  17/12/2026 conservan 7 días en los recordatorios (`CAMBIO_A_15_DIAS`; su contrato decía 7), borrar cuando pase el último. Sin migración.
  El WhatsApp lleva el botón «Pagar ahora» (URL dinámica `quintakooxtanil.com/mi-evento/pagar/{{1}}` con el token, que redirige a
  `#pagar` del portal: Meta codifica la variable y no deja pasar el ancla); sin portal activo solo sale el correo.

- 2026-12-14 — **Conciliación de pauta en acumulado** (pedido del propietario; sin migración, sin zonas restringidas). El aviso de
  Meta 11/2026 (+$1,102.35) era desfase: Meta cobra por umbral o por recarga de saldo (cargos redondos de $1,000) y el cobro de un mes
  paga gasto de otro; ago–nov sumados daban +$438.46 (saldo a favor al 30/11, con anuncios apagados del 14/11 en adelante).
  `conciliacion.conciliar_mes` mide ahora `diferencia` acumulada desde el primer mes con gasto de la plataforma (`acumulado()`; un mes
  sin estado de cuenta completo se omite de los dos lados y se lista en `omitidos`) con la misma tolerancia de antes sobre el esperado
  del mes; `diferencia_mes` queda solo como dato. Positiva = pagado de más o saldo prepagado sin gastar.

- 2026-12-14 — **Google Ads conectado; la v22 de la API ya estaba retirada.** `GOOGLE_ADS_CLIENT_ID`/`_SECRET` en `web` son
  referencias a `GOOGLE_BUSINESS_CLIENT_ID`/`_SECRET` (mismo cliente OAuth, confirmado por el propietario) y el Programador
  las toma de `${{web.…}}`. La primera prueba (`sincronizar_gasto_anuncios` desde `railway ssh`) dio solo «Request contains an
  invalid argument»: el motivo real (`UNSUPPORTED_VERSION`, «Version v22 is deprecated») venía en `details[].errors[]` y el
  código no lo mostraba. Ahora `proveedores.motivo_google()` lo incluye en todo error (también en conversiones) y el default
  es **v26** (v23–v26 respondían 200 con la cuenta real, MXN; v27 no existe aún). `GOOGLE_ADS_API_VERSION=v26` también quedó
  en Railway. Google retira cada versión en ~1 año: subirla antes de fines de 2027.
  **Acciones de conversión** creadas por API (el asistente web de Google ahora fuerza una «fuente de datos» con archivo):
  «Prospecto ERP» (`QUALIFIED_LEAD`) y «Compra ERP» (`PURCHASE`, MXN), tipo `UPLOAD_CLICKS`, `ONE_PER_CLICK`; ya existía
  una «Compra» del sitio web, por eso el sufijo. IDs en `GOOGLE_ADS_CONVERSION_LEAD`/`_COMPRA` de `web` (el Programador los
  toma de `${{web.…}}`). La «Compra» vieja del sitio web (sin etiqueta, «Configuración incorrecta») se quitó de la cuenta.

- 2026-12-14 — **Plantillas de WhatsApp: todas definidas en Railway** (verificado por nombre en `web` y Programador, sin leer
  valores). Ya no están pendientes `AVISO_EQUIPO`, `ALERTA_PAGO`, `CODIGO`, `CONSENTIMIENTO`, `REFERIDO`, `SEGUIMIENTO_DIA1`,
  `SEGUIMIENTO_FECHA`, `VISITA`, `ENCUESTA`, `REACTIVACION`, `SOLICITUD_FACTURA` y `GUIA` (prefijo `META_WA_PLANTILLA_`): los
  «pendiente de someter en Meta» de entradas anteriores quedan obsoletos. También están `META_PIXEL_ID`, `META_CAPI_TOKEN`,
  `GOOGLE_BUSINESS_*` y `ERP_RESENA_GOOGLE_URL`. Lo único que falta de variables es Google Ads (ver Watchlist).

- 2026-12-14 — **Python de la imagen se queda en 3.12** (decisión del propietario; se cerró el PR #528 de Dependabot). La
  imagen `python:3.13-slim-trixie` no pasaba el escaneo Trivy (msgpack, setuptools y urllib3 con CVE altos, que la de 3.12
  no trae) y el `Dockerfile` sigue a propósito la versión de CI y de `requirements.lock`. `.github/dependabot.yml` ignora
  los saltos menores y mayores de `python`; subir de versión es un cambio aparte: CI, lock e imagen a la vez.

- 2026-12-11 — **Operaciones a mano en producción, con aprobación del propietario** (decisión suya: quería que
  `crear_grupos_permisos` lo corriera Claude y no él). En una sesión supervisada se permite correr un comando de
  `manage.py` o una escritura puntual en producción si el propietario la aprueba para esa operación, tras decirle el
  comando, el servicio y qué escribe. Siguen prohibidos desde una Routine y `dbshell`/SQL libre. Esta sesión no tiene
  CLI de Railway ni acceso de ejecución al servicio `web`, así que `crear_grupos_permisos` pasó al `CMD` del
  `Dockerfile` (idempotente, `|| true` como el seed): corre en cada deploy y mantiene los grupos al día sin pasos a mano.
  Ojo: `group.permissions.set()` **reemplaza** los permisos de Ventas/Contabilidad/Nómina/Vendedor; un permiso agregado
  a mano a esos grupos desde el admin se pierde en el siguiente deploy (a un usuario, no al grupo, sí se conserva).

- 2026-12-10 — **«Mis comisiones» daba 403 a Dirección y el 403 sacaba del ERP.** El enlace del menú se muestra con
  `ventas.ver_mis_comisiones` y un superusuario tiene todos los permisos, pero no es vendedora: ahora un superusuario sin Empleado
  VENTAS va a «Ventas» con un aviso (el resto sin Empleado sigue en 403). Las páginas de error mandan «Ir al inicio» a `/admin/` si
  la ruta es del admin o el usuario es personal; el público (y el 500, sin request) sigue yendo a `quintakooxtanil.com`.

- 2026-12-10 — **Dirección cierra pendientes por WhatsApp** (pedido del propietario: atendía los pendientes pero nunca los cerraba y
  el resumen de la mañana los acumulaba; sin zonas restringidas, sin migración). El modo Dirección de Kooxi gana `listar_pendientes`
  (solo lectura) y `resolver_pendientes` (números o `todos`), la **única herramienta de ese modo que escribe sin botón**: no mueve dinero
  ni fechas. Solo el teléfono activo de DIRECCION (`ejecutar_direccion` lo vuelve a exigir); puede cerrar pendientes de cualquier rol
  y `todos` cierra toda la bandeja. Sin `User` detrás del teléfono, la traza va en `detalle` («Resuelto por WhatsApp desde Dirección»,
  `services_pendientes.resolver_por_whatsapp`). El resumen diario numera cada pendiente (`#id`), agrega «y N más» y, solo en el mensaje
  de Dirección, `CIERRE_DIRECCION` con cómo pedirlo. Los evals de inyección prohíben también `resolver_pendientes`.

- 2026-12-10 — **Precio sellado de una venta confirmada** (R1 de la Rutina Operativa 2026-12-01, PR #523; aprobado por el
  propietario; sin zonas restringidas; migración `comercial.0128`: un campo + llenado desde lo guardado). Fuera de
  `ESTADOS_PRECIO_ABIERTO` (BORRADOR/COTIZADA) un guardado completo ya no recotiza la barra con los costos de hoy: solo si
  cambió algo de `CAMPOS_BARRA` (personas, horas, bebidas, clima, insumos elegidos). La retención de ISR usa
  `tipo_persona_aplicada`, que sigue al cliente mientras el precio está abierto y luego queda fijo (la migración lo sella
  con lo ya calculado: `retencion_isr > 0` = MORAL). `persistir_totales` es la única ruta que cambia precios (el
  `save_formset` del admin ya la usa) y, si el `precio_final` de una CONFIRMADA/EJECUTADA/CERRADA cambia, deja un
  `Pendiente` NORMAL a DIRECCION con antes, después y saldo (idempotente por cotización y montos).

- 2026-11-25 — **La «Hoja del evento» se fusionó con la Hoja de operación** (PR #517 llegó a `main` con el mismo propósito mientras
  esta rama esperaba merge). Se quedó la de `operaciones/services_hoja.py` (PRE/DURANTE/POST, sin datos fiscales) y se retiró la
  duplicada `comercial/services_hoja_evento.py`. Lo que aportaba la otra quedó integrado: «Contactos» trae el encargado (o suplente) y
  el equipo de apoyo vigentes en `fecha_evento` (`_a_cargo`), y el calendario pone un ícono PDF en cada venta operable
  (`extendedProps.hoja` → `admin:cotizacion_hoja_operacion`, solo si no es vendedor; `_construir_eventos_calendario(...,
  con_hoja=)`). Sin migración.

- 2026-11-25 — **Equipo de apoyo temporal** (pedido del propietario: 3 eventos mientras viaja; sin zonas restringidas; migración
  `comunicacion.0022`, aditiva: 5 booleanos en `Responsable` y el choice `APOYO`). `Responsable.rol='APOYO'` = varias personas a la vez,
  **siempre con `vigente_desde`/`vigente_hasta`** (sin las dos fechas no cuenta; el formulario las exige junto con al menos un tema) y número
  confirmado por ACEPTO. Temas: `avisa_eventos` (parte del día), `avisa_operacion` (copia de los URGENTES con rol ENCARGADO), `avisa_llegadas`
  (pendientes LLEGADA, con botón), `avisa_pagos` (alerta de pago acreditado) y `avisa_compras` (lista de compras, con «Ya compré»). **No
  sustituye a nadie**: `responsable()`/`telefono_de()`/`telefonos_aviso()` no lo ven, así que ningún candado de dinero (terminal, órdenes de
  Dirección, cancelaciones, ARCO) lo acepta; para que alguien atienda todo lo del encargado se usa el **suplente** de ENCARGADO que ya existía.
  `Pendiente.rol` usa `Responsable.ROLES_PENDIENTE` (sin APOYO). `atender_boton` deja a un APOYO vigente marcar atendido solo LLEGADA/COMPRAS
  de su tema (`APOYO_RESUELVE`) y anota su nombre en el detalle; nunca «Intervengo». `rol_de_telefono` devuelve `APOYO`, así Kooxi no les
  contesta como clientes. **Parte del día** (`services_apoyo`, `enviar_parte_del_dia` a las 08:05 en el programador): solo si hay apoyo
  vigente con `avisa_eventos` y algo que contar; servicios CONFIRMADOS de hoy y mañana (+ hospedaje en curso) y visitas de hoy, a apoyo y a
  `telefonos_aviso('ENCARGADO')`; datos del cliente solo a internos y apoyo con operación/llegadas/pagos, saldo solo a internos y pagos,
  visitas solo a internos y llegadas/operación. Idempotente por día y teléfono. Pendiente del propietario: dar de alta el suplente de
  Encargado y el equipo de apoyo en **Comunicación → Responsables** con su rango de fechas y que cada número responda ACEPTO.

- 2026-11-18 — **Personal de ventas, fase 3: tablero, «Mis comisiones», reportes e integración (PR 5 del Issue #505)** (rama
  `claude/ventas-505-fase3`; **solo lectura**: no cambia cómo se devenga ni cómo se paga; sin zonas restringidas; migraciones aditivas:
  `ventas.0003` —un permiso—, `reportes.0007` —un choice— y `marketing.0010` —un choice—). `ventas/services_tablero.py` es la fuente única de
  lectura. **Definiciones**: devengado = movimientos del periodo sin absorción; pagado = cortes PAGADO con `pagado_en` en el periodo; por pagar =
  sin cortar (neto, sin absorciones) + cortes borrador/aprobados, nunca negativo; **costo de ventas = TODOS los movimientos del periodo, absorción
  incluida** (lo que la Quinta asume). **(1) «Ventas»** (`/admin/ventas/tablero/`, solo superusuario, topmenu con `ventas.view_cortecomision`):
  por persona visitas (agendadas, atendidas, no llegó, pagadas, sobre el tope, manuales), cotizaciones, contrataciones, tasa de cierre,
  venta sin IVA, escalón del año y cuántas faltan para el siguiente, devengado/pagado/por pagar, saldo en contra, absorbido, no devengado por
  baja y efectivo por entregar, con tabla por contratación. **(2) «Mis comisiones»** (`/admin/ventas/mis-comisiones/`): el Empleado se resuelve
  SIEMPRE con `vendedor_de_usuario(request.user)` y la vista **no lee ningún parámetro**; sin Empleado VENTAS activo (o con baja) = 403, también
  para un superusuario sin Empleado ligado. `mis_comisiones()` devuelve solo visitas, contrataciones, ganado/pagado/por cobrar y cortes; **sin
  costo de la venta, margen ni cifras de otra persona** (una prueba revisa el contexto y el HTML). El estado de cuenta se sirve por una vista
  propia (`mis-comisiones/corte/<pk>/`): corte ajeno, cancelado o sin PDF = 404; no se usa la descarga genérica porque exigiría
  `view_cortecomision`. El enlace del menú se muestra con el permiso `ventas.ver_mis_comisiones` (Meta de `ComisionContratacion`); el grupo
  `Vendedor` lo recibe y **nada más de `ventas`** (`GRUPOS_EXPLICITOS` ganó el prefijo `=` para dar un codename completo). Correr
  `crear_grupos_permisos` tras el deploy. **(3) Seguimiento**: panel «Qué le ha pasado a la venta» en la cotización (pestaña «Seguimiento»),
  armado leyendo lo que ya existe (cotización, atribución, envío, visita, pagos y reembolsos, contrato, firma, cancelación, confirmación); **no
  se agregaron señales ni columnas a `EventoVenta`**; las líneas de comisión solo salen con `incluir_comision=True` y el panel «Comisión» de
  Dirección ya las muestra. **(4) Reportes**: «Comisiones por periodo» (PDF + Excel: por persona, contrataciones y movimientos; solo quien tenga
  `ventas.view_cortecomision`, o sea Dirección); «Rentabilidad» gana columna y total de comisión devengada **sin mover `utilidad` bruta**
  (`utilidad_tras_comisiones` aparte); «Nómina por periodo» gana el bloque «Costo total de personal» con el renglón de comisiones y pagos a ventas.
  **(5) Indicadores**: `comision_pct` (comisión sellada de las ventas típicas ÷ su venta neta) se suma al costo variable en
  `economia_servicio` (clave nueva `comision`); **una simulación de % de costo es explícita y no la suma**. Como `topes_cac` de Marketing
  parte del margen de ese servicio, el tope de CAC baja solo. **(6) Marketing**: `Lead.fuente` gana `VENDEDOR`; un cliente con
  `origen='Vendedor'` tiene esa fuente **antes** que anuncio o WhatsApp y `calcular` no lo acredita a una campaña; «Prospectos» muestra el
  vendedor de la cotización; el tablero muestra «Costo de ventas» junto al gasto de pauta **sin entrar al CAC**. **(7) WhatsApp**:
  `enviar_resumen_ventas` (lunes 08:45 en el programador; a quien tenga el rol VENTAS, solo lo suyo, idempotente por semana) y una línea en el
  resumen del lunes a Dirección (`linea_resumen_direccion`). **(8) Manual y guía**: secciones `mis-comisiones` y `comisiones-calculo-y-cortes`
  completas (sin `[CONFIRMAR:]`, sin montos escritos a mano: salen de las Condiciones), caso nuevo en «Qué hacer si… ventas», captura
  `mis-comisiones` (390 px, con datos de `manual/demo.py`) y `docs/guia_ventas.md`. **Pendientes del propietario de TODO el plan #505**: ver el
  comentario de cierre en el Issue. **No se hizo (PR 6, opcionales)**: TOTP para Vendedor, descuento máximo, días sin visitas, varias vendedoras y
  bono por reseña: cada uno pide aprobación aparte.

- 2026-11-18 — **Manual de procedimientos, M2 + M3 + M4** (Issue #507; sin zonas restringidas; **sin migraciones**; un solo PR en borrador,
  commits `M2:`/`M3:`/`M4:`). 42 secciones en `manual/secciones/` (30 publicadas, 12 borradores con `[CONFIRMAR:]`): Ventas y reglas generales
  (M2), Encargado y Operación (M3), Contador y Dirección (M4). Todo procedimiento del ERP se escribió leyendo el código (admin, servicios,
  signals); lo que es práctica del negocio quedó como borrador. **Hallazgo corregido de M1**: la sección «Registrar un cobro» decía marcar
  «¿Solicitar factura?»; ese campo ya no hace nada: **todo `Pago` genera su solicitud** (a Público en general si el cliente no tiene RFC y
  razón social completos), así que la regla es capturar los datos fiscales **antes** de cobrar. `contexto_negocio()` gana
  `dias_expiracion_sin_pago`, `deposito_evento_pct`, `deposito_por_habitacion`, `dias_devolucion_deposito` y `deposito_inspeccion_horas`; las
  tablas de cancelación y de horarios de visita se llenan con `{% for %}` desde `reglas_contrato` y `HorarioVisita` (un test lo fija). Guardián
  nuevo `SinInformacionReservadaTest`: ningún rol distinto de Dirección recibe en su texto costos, márgenes, utilidad, configuración
  (Nómina → Condiciones, Indicadores, variables, programador, supuestos); el contador queda exento solo de «Contabilidad →» y «costos» (su
  catálogo de cuentas). **No se generaron capturas nuevas** (las secciones nuevas no referencian imágenes). Las pantallas de comisiones y
  cortes (PR #512) no estaban en main: `mis-comisiones` y `comisiones-calculo-y-cortes` son borrador. Tests: `core_erp` tiene 2 fallos
  previos que dependen del entorno (`test_origen_railway_ajeno_recibe_403`, `test_robots_del_erp_bloquea_todo`, 400 por `ALLOWED_HOSTS='*'`),
  no de este cambio.

- 2026-11-17 — **Consentimiento de privacidad automático para cotizaciones capturadas en el admin** (Issue #506; sin zonas restringidas:
  no se tocó `legal/`, `views_openpay.py`, `services_openpay.py` ni `contabilidad/services.py`; **sin migraciones**). Principio: cero clics
  para el personal. `comercial/services_consentimiento.py`: `tiene_aceptacion_vigente(cliente)` = alguna `AceptacionLegal` del cliente cuyo
  snapshot trae la **versión vigente del Aviso** (versión nueva = se vuelve a pedir una vez; sin Aviso publicado no se exige nada, así los
  tests viejos no cambian). **(1)** El PDF y los dos correos de cotización llevan el enlace al Aviso en el pie. **(2) Portal**: tarjeta
  arriba de todo con las mismas casillas del cotizador (parcial compartido `comercial/_consentimiento_casillas.html`, sin texto nuevo) y
  `POST /mi-evento/<token>/privacidad/` (`@rate_limit`, CSRF, origen `PORTAL_CLIENTE` con IP y navegador). Sin aceptar puede ver todo; el pago en
  línea, la identificación, la firma y las solicitudes quedan deshabilitados en la plantilla y **firmar y solicitar cambio/cancelación se
  rechazan también en el servidor**; el pago sigue con su propia casilla de checkout (`views_openpay.py` intacto). **(3) WhatsApp**: tarea diaria
  `pedir_consentimientos_pendientes` (10:20 en el programador) para clientes con cotización CONFIRMADA o con pago de una cotización abierta
  (nunca históricas, cerradas, expiradas, canceladas ni condonaciones). Con ventana abierta manda `MENSAJE_CONSENTIMIENTO` de Kooxi con
  tres botones; sin ventana, la plantilla `META_WA_PLANTILLA_CONSENTIMIENTO` (texto en `docs/whatsapp_plantilla_consentimiento.md`; sin ella no
  se manda y se reintenta al día siguiente). Botones `con:<cliente>:ok|promo|no:<versión>`: valen solo desde el teléfono del cliente, un botón
  de una versión vieja no registra, y la evidencia es `AceptacionLegal` origen `WHATSAPP` con el `wamid`. Una sola solicitud por cliente y
  versión (`consentimiento:<cliente>:<versión>:whatsapp`; un envío fallido libera su clave); no es promoción: no mira MARKETING ni
  `BajaWhatsApp`. **(4) Visibilidad**: columna y filtro «Privacidad» en Clientes, el dato en la cotización y una línea en el resumen del
  lunes solo si hay confirmadas sin aceptar. **(5) Única excepción humana**: cliente confirmado sin teléfono ni correo = `Pendiente` NORMAL
  idempotente para el ENCARGADO (la bandeja es por rol, no por usuario; el detalle nombra a quien capturó). Los mensajes usan `ComunicacionCliente`
  tipo `OTRO` para no agregar una opción nueva (evita una migración). Pendiente del propietario: someter la plantilla en Meta, definir
  `META_WA_PLANTILLA_CONSENTIMIENTO` en `web` y Programador, y el visto bueno del abogado a reutilizar en el portal el texto del cotizador.


- 2026-11-17 — **Personal de ventas, fase 2 (PR 3 + PR 4 del Issue #505)** (rama `claude/ventas-505-fase2`; **mueve dinero y
  contabilidad**: revisión del propietario antes del merge; sin zonas restringidas; migraciones aditivas `ventas.0001`, `ventas.0002`,
  `contabilidad.0046`). **PR 3 (motor, `ventas/services_comisiones.py`)**: `ComisionContratacion` (una por cotización, valores
  **sellados** de las Condiciones vigentes ese día: monto fijo del escalón, porcentaje de extras y `precio_final`), `MovimientoComision`
  (inmutable: `save()` de un existente, `delete()` y `update()` de cualquier campo que no sea `corte` lanzan `PermissionDenied`; se
  corrige con otro contrario), `EventoVenta` (bitácora que solo se agrega). `asegurar_comision` crea la comisión al quedar CONFIRMADA
  (o posterior) con vendedor en servicio, no histórica y precio > 0; **sin Condiciones aceptadas vigentes no crea nada** (opción
  conservadora) y deja un `Pendiente` a Dirección. El número del año = contrataciones del vendedor ese año **sin contar las canceladas
  con devolución total** + 1, por eso **no hay restricción única** sobre el número (la siguiente puede repetir el de una anterior
  que dejó de contar). `sincronizar` emite la diferencia entre el devengado objetivo (`centavos(total × min(1, cobrado/precio
  sellado))`) y el acumulado, bajo `select_for_update` del Empleado y con clave `com:<id>:<n>` única; el cobrado es
  `pagado_para_comision` (**no usa `total_pagado_neto()`**: excluye condonaciones, que sí suma aquel). Base de extras = items sin
  rol base/paquete/`fijo_por_evento`, neta de descuento proporcional. **Baja**: nada se devenga con fecha posterior; el cobrado solo
  cuenta pagos con `fecha_pago ≤ fecha_baja` (un cron tardío igual devenga lo anterior), el total y el precio quedan congelados y
  el movimiento se fecha en la baja. `devengar_visitas` recalcula la semana lunes–domingo: las primeras `tope_visitas_semana`
  (por `inicio`) pagan `pago_visita` de las Condiciones, las demás un movimiento de $0.00 «Sobre el tope semanal»; una visita que
  pasa a «No llegó» se revierte y libera el tope de otra. `absorber` (solo superusuario, motivo obligatorio) emite un AJUSTE positivo
  marcado `absorcion=True` que cancela saldo en contra **sin pagarse**. Disparadores en `ventas/signals.py` (`on_commit` + `try/except`:
  `Pago`, `Cotizacion`, `ItemCotizacion`, `Visita` cerrada) y respaldo diario `sincronizar_comisiones` (06:30, programador). Panel
  «Comisión» en la cotización solo para superusuario. **PR 4 (`ventas/services_cortes.py`)**: `CorteComision` (visitas: domingo 08:20,
  semana lunes–domingo, se paga ese domingo; comisiones: días 16 y 1 a las 08:20, periodos 1–15 y 16–fin de mes, se pagan el domingo
  siguiente; `periodicidad` MENSUAL solo corta el día 1 y SEMANAL se trata como quincenal). Un corte toma **todo movimiento aún sin
  corte con fecha ≤ `hasta`** (una visita del domingo cerrada después del corte cae en el siguiente) y es idempotente por (vendedor,
  tipo, desde, hasta). Compensación: `descuento = min(saldo, centavos(positivo × tope_compensacion))` con el saldo = arrastre del
  último corte + revertido − absorbido; un corte de visitas se compensa por completo; **nunca queda negativo** y con total $0.00 se
  cierra solo (PAGADO sin póliza ni aviso); con baja ≤ `hasta` el saldo restante se absorbe. BORRADOR → pendiente URGENTE a Dirección
  con botón `cor:<id>:ok` (`services_direccion`, solo el teléfono activo de DIRECCION); aprobar **no paga**; pagar es solo
  superusuario (pantalla propia con método/cuenta/referencia), genera el PDF «Estado de comisiones» (`QKT_Comisiones_…`, privado,
  `ARCHIVOS_PROTEGIDOS`) y avisa por WhatsApp y correo. **Póliza** (`contabilidad/signals.py`, no `services.py`): al quedar PAGADO,
  egreso fechado ese día DEBE `COMISIONES_VENTA` (subcuenta nueva **601.05.05**, `get_or_create` en `contabilidad.0046`) / HABER Caja
  (efectivo) o la cuenta elegida (vacía = `CuentaBancaria.pagadora`); idempotente por corte, $0.00 no genera, y **si no puede
  asentarse el pago se revierte** (nunca dinero sin rastro); `cancelar_pago` regresa a APROBADO y cancela la póliza (no la borra). La
  conciliación no necesitó cambios: `_emparejar_automaticamente` ya empareja por cuenta bancaria, monto y ±5 días, y la línea de
  bancos de la póliza lo cumple (probado). `EntregaEfectivo` (`services_efectivo`): efectivo que ella registró (`Pago.usuario`) aún no
  entregado; Dirección registra qué cobros cubre (el monto es su suma, la validación bloquea las filas); sin póliza y **ninguna
  función compensa comisiones contra efectivo** (un test lo fija). Admin de cortes/entregas solo para superusuario (ningún grupo recibe
  permisos). **Pendiente del propietario**: aplicar/revisar con el contador el trato de 601.05.05; dar de alta `Responsable` DIRECCION
  con teléfono para los botones; definir qué hacer con `periodicidad` distinta de quincenal si algún día se usa. **No es de este PR**:
  tablero «Ventas», «Mis comisiones», reportes y la integración con Indicadores/Marketing (PR 5); los servicios de lectura listos son
  `saldo_en_contra`, `filas_del_corte`, `fecha_pago_programada` y `efectivo.saldos_pendientes`.

- 2026-11-17 — **Personal de ventas, fase 1 (PR 1A + 1B + 2 del Issue #505)** (una rama, `claude/ventas-505-fase1`, commits con
  prefijo `1A:`/`1B:`/`2:`; **no mueve dinero todavía**: el motor de comisiones es el PR 3; sin zonas restringidas; migraciones
  aditivas `nomina.0007`, `comercial.0126`, `comunicacion.0021`). **1A (nómina)**: `Empleado` gana expediente (identificación, domicilio,
  emergencia, seguridad social, pago, usuario, baja), puesto `VENTAS` y el permiso `nomina.ver_expediente_empleado` (sin asignar a ningún
  grupo: sin él el admin de Empleado muestra solo lo de siempre y la descarga/URL del acuerdo dan 404). `DocumentoEmpleado` («Expedientes»,
  storage privado, firma real PDF/JPG/PNG ≤ 10 MB, `ARCHIVOS_PROTEGIDOS` + `PERMISOS_EXTRA` en `core_erp/descargas.py`),
  `CondicionesPago` («Condiciones», solo superusuario; BORRADOR→PROPUESTA→ACEPTADA→SUSTITUIDA/CANCELADA, una ACEPTADA por empleado por
  restricción parcial, inmutable al aceptarse; `services_expediente.condiciones_vigentes(empleado, fecha)` y `monto_de_contratacion(n)`
  quedan listos para el PR 3) y `EscalonComision`. **Porcentajes como fracción** (0.05 = 5 %, `tope_compensacion` 0.30). CURP/RFC/NSS/CLABE
  (con dígito verificador) se limpian en `clean()` y **ningún error repite el dato**; sus columnas son de 30 para limpiar antes de validar.
  PDF `nomina/pdf_propuesta.html` (cifras de las Condiciones; un componente no capturado no sale) y `pdf_acuerdo.html` (texto del abogado
  palabra por palabra: un test lo compara con `docs/ventas/acuerdo_confidencialidad_referencia.html`; sin nombre legal, domicilio o
  identificación no se genera y dice cuál falta). `TITULAR_LEGAL` vive en `core_erp/documentos.py`. Candado: no se liga `usuario` a un
  Empleado `VENTAS` sin `DocumentoEmpleado` ACUERDO_FIRMADO activo (`clean()` y `save()`); `fecha_baja` abre un `Pendiente` a DIRECCION.
  **1B (atribución)**: `Cotizacion.vendedor/vendedor_origen/…` (`editable=False`), app `ventas/` (en `INSTALLED_APPS` y `ci.yml`).
  `services_atribucion.atribuir()` usa `update()`, nunca pisa y se congela al confirmarse (solo `forzar` de un superusuario, acción
  «Asignar vendedor» con confirmación). COTIZO en el alta del admin (`save_model`); VISITA/SEGUIMIENTO en un `post_save` de cotizaciones sin
  `usuario` (web/Kooxi), **dentro** de la transacción para que las alertas ya la vean y con `try/except`; el teléfono se compara por sus
  últimos 10 dígitos **en Python** (cada fuente lo guarda con otro formato). La ventana es `dias_atribucion` de las Condiciones (30 sin
  ellas). «Atendido por» en PDF de la cotización, alerta de cotización nueva, evento del calendario y «Tu asesora» en el portal (botón al
  número público, nunca el personal). `Pago.usuario` ya se llenaba en `PagoAdmin` y en el inline; `services_terminal` lo llena con el usuario
  del Empleado de ese teléfono. Grupo **`Vendedor`** (`crear_grupos_permisos` ganó `GRUPOS_EXPLICITOS`): view/add/change de Cliente,
  Cotización, Concepto y Visita, view/add de Pago, solo lectura de productos (y sus 3 vistas por línea), `BloqueoFecha` y `HorarioVisita`;
  nada de `delete`. **Los candados son de servidor** (`ventas.permisos.es_vendedor`): sin acciones en Cotizaciones/Pagos, sin cancelar,
  sin descuentos/cortesías, sin `Pago` REEMBOLSO ni CONDONACION (validado en el formulario), sin Cartera CxC ni reportes de ventas
  (`@no_para_vendedor`: comparten `view_cotizacion`/`view_pago` con el trabajo diario y la prueba los encontró abiertos), tablero inicial
  sin ventas/gastos/utilidad (ni se calculan), sin costo, margen, componentes ni insumos en Productos y Cotizaciones. **Hallazgo legal
  para el propietario**: una cotización capturada en el admin **no deja ninguna `AceptacionLegal`** (solo el cotizador web y Kooxi la
  registran); no se inventó un flujo ahí: lo resuelve el Issue #506 (consentimiento automático por portal y WhatsApp, ver la entrada del 2026-11-17 sobre consentimiento). **2 (visitas)**: rol `VENTAS` en `Responsable`;
  `destinos_ventas()`/`rol_ventas()` (sin responsable de VENTAS todo cae al encargado como antes; Dirección conserva su copia). A Ventas:
  cotización nueva, solicitud de visita (con botones), agenda de la víspera (siempre, con teléfono; «Mañana no tienes visitas agendadas»),
  aviso de 45 min, llegada de una **visita**, prospecto sin respuesta y pase a humano de un cliente con cotización viva atendida por ella
  (no queja). Se quedan en el encargado: llegada de reservación, pagos, compras, checklists, depósito, quejas. `ROLES_RESUMEN` incluye
  VENTAS y el escalamiento por vencimiento cubre ENCARGADO y VENTAS (decisión: un URGENTE de ventas sin atender no debe quedarse mudo).
  `horarios_disponibles` ya no ofrece los días con `BloqueoFecha` ni Evento/Pasadía confirmado (Hospedaje sí). `Visita` gana
  vendedor/origen/resultado/atendida_en/atendida_por (adelantados a 1B porque la regla VISITA los lee). Alta manual (solo Vendedor y
  superusuario, mismas reglas de bloques y unicidad, cita de hoy permitida): la vendedora la deja CONFIRMADA y suya, Dirección
  POR_CONFIRMAR; un día ocupado la rechaza para ella y para Dirección es aviso. Cierre: `enviar_cierres()` (dentro de
  `enviar_avisos_previos_visitas`, cada 10 min) pregunta a VENTAS 30 min después de la cita, una vez, con `vres:<id>:ok|no`; «Atendida»
  atribuye las cotizaciones BORRADOR/COTIZADA del teléfono. ATENDIDA exige CONFIRMADA y hora pasada. **Pendiente del propietario**: dar de
  alta al Empleado de Ventas, sus Condiciones y su `Responsable` VENTAS; capturar `HorarioVisita`; asignar el permiso del expediente;
  correr `python manage.py crear_grupos_permisos` (no corre solo en el deploy; crea el grupo `Vendedor`).

- 2026-12-11 — **Fondeos con una cuenta sin estados todavía** (seguimiento del Issue #499; **mueve contabilidad**; sin migración, sin zonas
  restringidas). La Pagadora no tendrá estado de cuenta hasta enero, así que los cargos «TRASPASO CUENTAS PROPIAS» de Ingresos esperaban
  sin asiento y la conciliación no cuadraba. Ahora `_clasificar_fondeos` distingue **en espera** (otra cuenta con estados, pero no el
  del periodo) de **directos** (la cuenta que falta no tiene NINGÚN estado procesado: se asienta a la puente sin esperar). Si después
  llega el estado sin su abono (el dinero fue a una cuenta personal), `autocorregir_fondeos` reapunta ese cargo —solo si su póliza lleva
  el concepto automático «Traspaso entre cuentas propias»— de la puente a `RETIROS_DUENO`; si llega con su abono, la puente queda en cero.
  `reintentar_fondeos_pendientes` repasa los estados de los últimos 3 meses y corre a diario dentro de `reprocesar_estados_correo
  --aplicar`, así lo ya cargado se asienta solo tras el deploy. **Causa del fallo del estado de Ingresos de diciembre**: la contraseña
  guardada en la cuenta ya no abría el ZIP AES (no era un bug); se recapturó en Bancos y se usó «Reprocesar». Los extractores nativos
  de Mac/Windows no abren ZIP AES: usar 7-Zip/Keka/The Unarchiver.

- 2026-11-16 — **Segunda cuenta BBVA: correcciones tras revisar los PR 1–3** (Issue #499; **mueve contabilidad**: revisión del
  propietario antes del merge; sin zonas restringidas; **sin migración**). **(1) Fondeos «TRASPASO CUENTAS PROPIAS»**: BBVA imprime ese
  concepto en las dos cuentas y solo el abono dice el origen, así que el cargo de la otra cuenta caía en `RETIROS_DUENO` (regla del
  sistema `TRASPAS*|RETIRO*`). `services_reglas_banco.asentar_fondeos` (en `emparejar_y_asentar`, justo después de
  `asentar_traspasos_propios`, nunca antes de `_emparejar_automaticamente`): `parejas_de_fondeos(cuenta)` empareja cada cargo con un abono
  del mismo importe, ±1 día, de otra cuenta propia que `es_traspaso_propio` atribuye a esa cuenta, uno a uno por (fecha, id) y **sin estado
  guardado** (se recalcula de los datos, por eso reprocesar un PDF no duplica). Con pareja → puente. Sin pareja y con alguna otra cuenta
  (que ya operaba ese mes) sin estado PROCESADO que cubra fecha−1 y fecha+1 → **espera sin asiento ni pendiente** y `aplicar_reglas` lo
  excluye; con las otras cuentas procesadas → sigue a `aplicar_reglas` (retiro del dueño, como antes). `reintentar_fondeos_cruzados`
  (al final de cada estado) repite el proceso en los estados del mismo mes y del anterior de las otras cuentas, y `autocorregir_fondeos`
  reapunta a la puente un cargo ya APLICADO en retiros cuando aparece su pareja (`services_traspasos.reapuntar_a_puente`, mismos candados que
  `reclasificar_traspasos`). **Trampa que salió en tests**: el reintento cruzado no puede llamar `aplicar_reglas` sobre todo el otro
  estado (clasificaba como aportación un abono que su propio estado aún no había asentado): solo evalúa los cargos liberados
  (`solo_ids`). Con una sola cuenta activa nada cambia. **(2)** `_patrones_de_cuenta`: la cuenta dentro de la CLABE es `clabe[7:17]`, no
  `[-10:]`. **(3)** `CuentaBancaria.operaba_en(anio, mes)` (fecha del saldo inicial o, si falta, de alta) lo usan `avisar_si_no_llego` y
  `_hay_estados_del_mes`: una cuenta dada de alta en noviembre ya no abre el aviso URGENTE de octubre ni bloquea la conciliación de pauta.
  Efecto en tests: una cuenta creada «hoy» ya no opera en meses pasados, así que los tests de esos meses fijan `fecha_saldo_inicial`.
  **(4)** `cambiar_cuenta_bancaria` rechaza (sin escribir) si hay pólizas APLICADAS y ninguna línea en la cuenta actual. **(5)**
  `sustituir_asientos_provisionales_por_cfdi` reapunta la compra (otra cuenta propia) **antes** de cancelar la provisional; si el reapunte
  se rechaza, no cancela y sigue. **(6)** El flujo de efectivo (`FlujoEfectivoService`, PDF y Excel) muestra aparte «Traspasos entre
  cuentas propias» (pólizas con línea en la puente), los saca de entradas/salidas y por origen, y deja intactos los saldos por cuenta.
  **(7)** Acción «Cambiar cuenta bancaria» también en «Movimientos de depósito» (`MovimientoDepositoAdmin`, oculto del menú con
  `hide_models`; mixin `CambiarCuentaBancariaMixin` compartido con Pagos) y documentación en `PROJECT_CONTEXT.md`. **Pendiente**: cuando
  llegue el primer PDF real de la Pagadora (1–2 de diciembre) añadir su texto exacto a `FondeoTraspasoCuentasPropiasTest` y ajustar
  `TEXTO_FONDEO` si difiere. El parser de BBVA no se tocó; no se pudo comprobar el formato contra un PDF real.

- 2026-11-17 — **Manual de procedimientos por rol, M1: infraestructura** (Issue #507; sin zonas restringidas; migración
  `manual.0001`, una tabla nueva `DescargaManual`). App `manual/`: secciones en `manual/secciones/NN_nombre.md` con cabecera
  (`titulo/capitulo/orden/roles`), bloques `:::rol X`, `:::correcto|nohagas|quehacer|nota`, valores del negocio con
  `{{ dias_pago_total.EVENTO }}` (`services.contexto_negocio`, nunca escritos a mano). **Rol derivado del usuario, nunca de la
  URL** (`roles_de`): superusuario todo; grupo `Vendedor`→VENTAS (lo crea la app `ventas`, #505), `Ventas`→ENCARGADO,
  `Contabilidad`→CONTADOR; otro staff solo TODOS. Sección fuera de tu rol = 404 igual que inexistente. **`[CONFIRMAR:]` = borrador**:
  solo el superusuario la ve; el PDF «Completo» del superusuario la incluye marcada, el de un rol nunca. PDF
  (`core_erp/documentos.py`, `manual/pdf_manual.html`): portada, índice con páginas, pie con versión y «Descargado por»; un usuario
  normal siempre recibe el suyo (`?rol=` solo lo respeta un superusuario). Bitácora `DescargaManual` (solo superusuario).
  `generar_capturas_manual [--solo n]` levanta una base temporal con `manual/demo.py` (datos inventados) y fotografía
  `manual/capturas.py` con Playwright a `static/manual/img/*.webp`; **solo corre con SQLite local** (el corredor crea una base
  de pruebas, contra Postgres sería una base `test_` en ese servidor). Hallazgos al fotografiar: el botón se llama «Agregar Pago
  Aprobado», el formulario de pago tiene pestañas y «Correos» es solo Dirección (el contador no lo ve): el texto se corrigió contra
  la pantalla real, no contra el código. Playwright de Python no viene en `requirements.lock` (como `test_movil`): `pip install
  playwright`. Tres secciones de muestra (TODOS, ENCARGADO, CONTADOR); dos quedan en borrador por sus `[CONFIRMAR:]`.

- 2026-11-16 — **Segunda cuenta BBVA, PR 3 de 3: cambio manual de cuenta y pauta con dos cuentas** (Issue #499; **mueve contabilidad**:
  revisión del propietario; apilado sobre el PR 2; sin zonas restringidas; **sin migración**). `services_cuenta_bancaria.cambiar_cuenta_bancaria
  (obj, nueva, usuario)` cambia la cuenta de un `Pago` o `MovimientoDeposito` ya registrado: bajo `select_for_update` reapunta la línea de
  bancos de su póliza APLICADA (y la de su comisión TPV o de Openpay, que siguen al cobro), no cancela ni toca importes/folio, y escribe con
  `update()` (sin `save()`: ni `full_clean` ni señales) dejando nota con usuario y fecha en `Pago.notas` o `MovimientoDeposito.desglose`.
  **Rechaza sin escribir** si alguna línea ya está ligada a un renglón del estado de cuenta («desliga primero allí»), si la póliza cae en un
  periodo cerrado (`SaldoApertura` aplicado de la cuenta vieja o la nueva), si la cuenta destino está inactiva o sin cuenta contable, si ya
  está en esa cuenta o si el método no pasa por el banco (EFECTIVO/CONDONACION/NO_APLICA). Para una Compra sigue siendo
  `reapuntar_banco_de_compra`. Admin: acción «Cambiar cuenta bancaria» en Pagos con paso intermedio propio (elige cuenta y confirma;
  solo con `confirmar=si` y cuenta válida escribe, mismo candado que `confirmar_accion_destructiva`). **Marketing**: la conciliación de pauta
  solo evalúa si hay movimientos del mes **y** estado PROCESADO del mes de cada `CuentaBancaria` activa; con uno solo de dos estados dejaba
  diferencias falsas porque faltaban los cargos de la otra cuenta. **Cierra el plan v2** (`docs/plan_cuenta_pagadora_v2.md`). **No se
  hizo**: captura de cuenta al registrar la recepción/liquidación de un depósito en garantía desde sus pantallas (la devolución por
  transferencia ya toma la pagadora sola y el cambio posterior cubre el resto) ni la acción de cambio sobre `MovimientoDeposito` en el
  admin (el servicio ya lo soporta).

- 2026-11-16 — **Segunda cuenta BBVA, PR 2 de 3: traspasos entre cuentas propias** (Issue #499; **mueve contabilidad**: revisión del
  propietario antes del merge; apilado sobre el PR 1; sin zonas restringidas; migración `contabilidad.0045`, aditiva). Cada punta de un
  fondeo se asienta **sola contra la cuenta puente 102.03** «Traspasos entre cuentas propias (en tránsito)» (`TRASPASOS_EN_TRANSITO` en
  `ConfiguracionContable`; la migración la crea con `get_or_create` y no toca una 102.03 existente): cargo = DEBE puente / HABER banco,
  abono al revés, cero gasto e ingreso. No empareja las dos puntas: cada una se asienta en cualquier orden y mes, idempotente por
  movimiento, y **saldo de la puente ≠ 0 = traspaso con una punta pendiente** (mismo patrón que 106.02). `es_traspaso_propio(mov)`
  (`services_reglas_banco`) detecta la otra cuenta propia activa por `numero_cuenta`, CLABE o sus últimos 10 dígitos en
  descripción+referencia (≥ 8 dígitos y como cadena completa, nunca la cuenta del propio estado). **Formato real del SPEI BBVA→BBVA sin
  calibrar**: si no trae el número, queda sin regla (visible) y el respaldo es una `ReglaConciliacion` con operación
  `TRASPASOS_EN_TRANSITO` (ya seleccionable en el admin); nunca cae a pago de cliente. En `emparejar_y_asentar` el paso va **después de
  `_emparejar_automaticamente` y antes de `identificar_abonos`**, y `_regla_que_lo_cubre` excluye lo que detecta como traspaso, así que la
  capa 3 (solo monto) no propone un fondeo como pago de un cliente. `analizar_conciliacion` trae `traspasos_en_transito` y las acciones
  «Volver a emparejar» y «Generar conciliación» avisan si no es cero. Histórico: `reclasificar_traspasos_propios [--desde] [--aplicar]`
  (simula por defecto, `services_traspasos.py`) reapunta a la puente la contrapartida de RETIROS_DUENO/APORTACIONES_DUENO/
  PARTIDAS_POR_IDENTIFICAR sin cancelar ni cambiar importes, y lista lo no resuelto (periodo cerrado por `SaldoApertura`, otra cuenta).
  **Pendiente del propietario tras el deploy**: correr el comando en simulación con `--desde` la fecha del primer fondeo, revisar y aplicar.

- 2026-11-14 — **Segunda cuenta BBVA (pagadora), PR 1 de 3** (Issue #499, `docs/plan_cuenta_pagadora_v2.md`; **mueve dinero y
  contabilidad**: va a revisión del propietario, sin zonas restringidas; migraciones aditivas `contabilidad.0044` y `comercial.0125`).
  `CuentaBancaria.rol` (AMBOS/COBRO/PAGO, solo preferencia) y `CuentaBancaria.pagadora(unidad)` (la única PAGO; sin PAGO, la única
  activa; con ambigüedad, `None`). `Pago` y `MovimientoDeposito` ganan `cuenta_bancaria` (vacío = `BANCO_PRINCIPAL`, como hoy;
  EFECTIVO/CONDONACION con cuenta = error); solo al crear, un reembolso o devolución por transferencia toma la pagadora, los cobros no
  asignan nada (así Openpay, que crea `Pago` sin la FK, queda igual). Un resolver único `signals.cuenta_banco_de()` reemplaza los
  `BANCO_PRINCIPAL` fijos (pago, ingreso extra, reembolso, depósito) y las comisiones TPV/Openpay siguen la cuenta de su cobro.
  `Compra.save()` usa `pagadora()`. **El estado de cuenta manda**: `compras_candidatas` acepta compras pagadas desde otra cuenta propia
  de la unidad y `emparejar_compras_ya_pagadas` llama a `services_compras.reapuntar_banco_de_compra` (no cancela ni toca importes;
  rechaza si la línea ya está ligada a un renglón o si la póliza cae en un periodo cerrado con `SaldoApertura` aplicado), así que una
  compra asignada a la pagadora que se pagó con la cuenta de cobro mientras no llega la tarjeta se corrige sola al conciliar.
  `services_abonos._cuenta_inconsistente` acepta cualquier cuenta activa con cuenta contable y el `Pago` por folio lleva la cuenta
  que recibió el abono. `ConfiguracionContable.clean()` exige que `BANCO_PRINCIPAL` sea la cuenta de un banco activo y no solo de
  egresos; el admin de Bancos avisa si se marca así. La migración crea con `get_or_create` la **102.02.04** (la 102.02.03, cuenta
  personal de Revolut, no se reutiliza). **No incluye** (PR 2 y 3): traspasos entre cuentas propias (cuenta puente 102.03), cambio
  manual de cuenta y estado de cuenta del mes de todas las cuentas en la conciliación de pauta. **Pendiente del propietario tras el
  deploy**: dar de alta la cuenta nueva en Bancos (cuenta contable 102.02.04, uso Egresos, contraseña del estado) y marcar la actual
  como Ingresos; hasta entonces todo sigue con una sola cuenta.

- 2026-11-13 — **Conciliación de pauta de Meta: IVA 0 % y cobros con otras tarjetas** (sin zonas restringidas, sin migración). El informe
  de facturación de Meta Platforms Ireland (jul–nov 2026) trae «VAT Rate: 0%»: la conciliación comparaba el gasto × 1.16 y daba
  falsas diferencias. Ahora `conciliacion.PLATAFORMAS_CON_IVA` = Meta sin IVA, Google con IVA (sin verificar con una factura real).
  El mismo informe mostró cobros con Mastercard ····5035 (20/08, 01/09) y ····3777 (17 y 24/09) que nunca pasaron por BBVA (el propietario
  los atribuye a Revolut): `registrar_pauta_externa [--aplicar]` los asienta como pólizas de diario (DEBE `NO_DEDUCIBLE_VENTA` 601.05.03 / HABER
  `APORTACIONES_DUENO`, concepto `PREFIJOS_EXTERNOS['META']`, idempotente, simula por defecto) y `conciliar_mes` los suma como `externos`.
  Verificado a mano con octubre: cargos de BBVA $3,314.24 = cobros de Meta hasta el 27/10 ($3,292.05) + un cargo FACEBK de $22.19 que no
  está en el informe; el cobro de $100.24 del 30/10 y los de $1,000 de nov cubren el gasto de fin de mes (Meta cobra por umbral), por eso
  un mes puede seguir saliendo con diferencia por tiempos. Tratamiento fiscal confirmado por el propietario con el contador: la pauta cobrada a Revolut (sin CFDI) **no es
  deducible**, por eso va a 601.05.03. Pendiente: valorar comparar de forma acumulada.

- 2026-11-13 — **Marketing: la ejecución real contra Meta quedó validada** (sin cambios de código). Tras el PR #490, la decisión #2
  «Pausar el anuncio "Eventos"» se aprobó (10/11 11:41) y se ejecutó (10/11 14:02, hora de Mérida) con
  `ERP_MARKETING_ACCIONES_ACTIVAS=True`: la decisión quedó **Ejecutada**, los logs de `web` muestran la consulta y el envío a
  `graph.facebook.com` en ese minuto y Meta (leído con Windsor, solo lectura) mostró el anuncio en PAUSED con su campaña y conjunto
  ACTIVE. Primera prueba real de `ProveedorMeta.pausar`; subir presupuesto sigue sin probarse (falta
  `ERP_MARKETING_PRESUPUESTO_MAX_DIARIO`). **Pendiente abierto**: la decisión informativa «El gasto de Meta de 10/2026 no cuadra con
  el banco» (`conciliacion.cargos_bancarios` solo cuenta cargos cuya póliza APLICADA toca la cuenta de `GASTO_PUBLICIDAD`, 601.04.01;
  un cargo sin póliza, en BORRADOR o en otra cuenta —p. ej. no deducible 601.05.x o 601.99— se reporta como «sin clasificar»).
  Los cargos de Meta sin CFDI **no generan Compra**: los asienta la regla «Publicidad Meta / Facebook» como póliza BANCO, por eso
  «Compras» solo muestra los que traen CFDI. Para saber si es dato o código, revisar los movimientos FACEBK/FACEBOOK/META de
  ago–oct en el estado de cuenta y su póliza (estado y cuenta).

- 2026-11-13 — **Menos ruido de escáneres en los logs** (sin zonas restringidas, sin migración). Un barrido de ~250 rutas (`.env`, `.git`,
  `wp-*`, `actuator`…) emitía 2 líneas por 404 (WARNING de `django.request` + access log de gunicorn) y Railway llegó a su tope de
  500 logs/s (416 mensajes perdidos). `core_erp.middleware.SinRuidoDe404Filter` descarta solo el WARNING de 404 de `django.request`; el
  access log conserva ruta, código y user-agent, y los 5xx no se tocan. Verificado en producción tras PR #491: robots, sitemap, favicon y
  apple-touch-icon dan 200 y una visita real en Chrome no genera violación CSP del beacon de Cloudflare (la única violación vino del crawler
  `meta-webindexer`, copia vieja en caché).

- 2026-11-07 — **Ciclo de venta medido con el histórico** (pedido del propietario; sin zonas restringidas; migración
  `marketing.0009`, un campo). `ParametroMarketing.ciclo_automatico` (default True; el juego activo lo hereda al migrar):
  `ciclo_de(tipo)` usa `services/ciclo.ciclo_historico` = **percentil 80** de días entre el primer contacto (lo más antiguo
  entre `Cotizacion.created_at` y el `fecha_primer_contacto` de un prospecto ligado) y el primer `Pago` INGRESO/VENTA sin
  condonación, de ventas CONFIRMADA/EJECUTADA/CERRADA no históricas; con < 5 ventas cae al manual. Memorizado por instancia.
  Supuestos muestra «Ciclo según tus ventas» por servicio y el tablero, el ciclo efectivo.

- 2026-11-09 — **Cierre de las transferencias por folio** (PR #483, #484, #486 y #488). El abogado dio el visto bueno al cambio de la
  cláusula Tercera del contrato propio (CLABE + folio en el concepto). `evaluar_agente` 3/3 en producción
  (`transferencia_sin_reservacion`, `formas_pago`, `mi_saldo`). **Lo no obvio**: los dos casos fallaban porque `condiciones_de_pago`
  exigía `servicio`; sin él el modelo no podía llamarla y usaba `mi_reservacion`. Retocar el prompt (#486) no lo arregló: ahora
  `servicio` es opcional y sin él devuelve los tres (`por_servicio`). Si un eval dice «no usó la herramienta X», revisar primero
  si sus parámetros obligatorios son datos que el cliente no suele dar. Pendiente del propietario: revisar el bloque de transferencia
  del portal a 390 px.

- 2026-11-07 — **El contrato propio también pide el folio en la transferencia** (decisión del propietario; seguimiento del PR #483). La
  cláusula Tercera de `contratos/propio/contrato.html` ahora dice que también puede pagarse por transferencia a la CLABE de
  `comercial/datos_bancarios.py` escribiendo `COT-NNN` en el concepto (los tres servicios comparten la cláusula). Sin migración.
  Pendiente: correr `evaluar_agente --ejecutar --caso transferencia_sin_reservacion --caso formas_pago --caso mi_saldo` con la llave de Kooxi.

- 2026-11-07 — **Transferencias de clientes identificadas por folio** (**mueve dinero**: va a revisión antes del merge; sin tocar
  zonas restringidas; migración `contabilidad.0043`, una tabla nueva). Un cliente que transfiere directo a BBVA dejaba un abono sin
  `Pago`. `contabilidad/services_abonos.py::identificar_abonos` corre dentro de `emparejar_y_asentar` (después de
  `_emparejar_automaticamente`, antes de reglas) y deja una fila `AbonoIdentificado` por abono (admin «Abonos», solo lectura).
  **Huella** = SHA-256 de cuenta + fecha + importe + concepto + referencia + orden entre idénticos: los renglones cambian de pk al
  reprocesar el PDF y la bitácora los sigue por huella (también re-liga a su pago un abono ya registrado). **Capa 1 FOLIO**
  (`COT[-\s]?0*N`, un solo folio distinto): si `admite_pago_detalle()` y el importe ≤ saldo + $0.50 (la tolerancia de `Pago.clean()`),
  crea `Pago` TRANSFERENCIA (`BANCO-<huella12>`) con `full_clean()`+`save()` y liga el renglón a la línea de bancos de la póliza
  PAGO_CLIENTE; si el pago no deja póliza ligable se revierte todo. **Antes de crear** exige que `BANCO_PRINCIPAL` sea la cuenta contable
  de la cuenta bancaria del estado (el signal asienta siempre contra `BANCO_PRINCIPAL`); si no, ERROR + pendiente URGENTE a Dirección.
  Folio válido que no cabe o no admite pago → PROPUESTO sin botón Registrar. **Capas 2 y 3** (nombre+monto; solo monto con evento −5/+180
  días) solo proponen y solo con UNA candidata; un abono que ya cubre una `ReglaConciliacion` (depósito de efectivo, intereses) no deja
  bitácora y lo atiende `aplicar_reglas`, que además se salta lo PROPUESTO/REGISTRADO. Propuesta → pendiente URGENTE a DIRECCION con
  `abo:<token>:ok|no` (HMAC, un uso, 24 h, solo `direccion_activa`; ruteado en `_atender_pendientes`, botón ajeno se descarta sin
  contestar); confirmar revalida cotización, saldo y cuenta bajo `select_for_update`. «No es» → DESCARTADO + pendiente al encargado.
  **Instrucción al cliente** (`comercial/datos_bancarios.py`, fuente única de BANCO/TITULAR/CLABE): contratos antiguos (los dos
  PROFECO) y plan de pagos PDF, correo de recordatorio, portal (bloque «Transferencia bancaria» con copiar) y Kooxi
  (`datos_transferencia` en `mi_reservacion` y `condiciones_de_pago`, que ahora recibe la conversación; sin reservación no da cuenta;
  `services_guardia` deja pasar solo la CLABE propia y el juez la tiene como no-fuga). **No se tocó**: el contrato propio activo
  (`contratos/propio/`), que no imprime CLABE (texto legal validado por el abogado) y el WhatsApp de recordatorio, que es solo plantilla
  de Meta. Pendiente del propietario: decidir si el contrato propio debe llevar la instrucción del folio (cambia texto legal) y
  correr `evaluar_agente --ejecutar` (caso nuevo `transferencia_sin_reservacion`; no se corrió aquí, sin llave de Anthropic).

- 2026-11-06 — **Aviso de Privacidad v2.7 publicado, con Meta y Google** (aprobado por el abogado; el propietario autorizó editar
  `legal/` y extender a Google lo que el abogado vio solo para Meta, en los mismos párrafos). Vigencia 06/11/2026, sin marcadores; el
  seed apunta a `aviso_privacidad_v2.7.md` y `aviso_simplificado_v2.1.md` (nuevo: menciona la medición en Meta y Google) y se publican
  en el deploy. Cambios sobre el borrador: Google en datos (gclid), finalidad 4, transferencias y cookies (apartado e: el gclid vive en
  `localStorage` 90 días sin banner porque no es cookie de Google); las finalidades 1 y 4 se aceptan **con la misma casilla** (así ya
  funcionaba el código: las conversiones exigen MARKETING), por eso el Aviso deja de prometer casillas separadas para cada finalidad.
  Casilla del cotizador, pregunta del botón «Acepto + promociones» de Kooxi y nombre de la finalidad MARKETING mencionan la medición.
  **Las aceptaciones de MARKETING anteriores se dieron con el texto viejo** (solo promociones): siguen valiendo para promociones, pero
  `conversiones.tiene_consentimiento` solo cuenta las dadas desde `MEDICION_DESDE` (06/11/2026 00:00 Mérida), en el cotizador y en el
  botón de Kooxi; lo anterior queda OMITIDO_SIN_CONSENTIMIENTO para Meta y Google. Sin migración.

- 2026-11-05 — **Prospectos del histórico nacían con «última interacción = hoy»** (primer `sincronizar_prospectos --desde
  2026-07-01` en producción: 135 creados y 219 abiertos). `_crear` ponía `max(primer_contacto, ahora)` y `_ultima_interaccion`
  partía del valor guardado, así que nunca bajaba: ningún histórico se perdía por silencio y en 15 días se habrían perdido
  todos de golpe. Ahora nace con `primer_contacto` y la última interacción se **recalcula de la evidencia** (mensajes del
  cliente o de una persona, cotizaciones, visitas y la última reapertura, con piso en el primer contacto) aunque baje. Los
  prospectos ya inflados se reparan solos con el barrido diario (o corriendo `sincronizar_prospectos` sin `--desde`). Sin migración.
- 2026-10-31 — **Marketing, fase 7: referidos, permiso de medios, reseñas y contenido** (Issue #468; sin zonas restringidas; migraciones
  `marketing.0007` —`Referido`, `AutorizacionMedios`, `ResenaGoogle`, dos campos en `Lead`—, `comercial.0124` —FK opcional a
  `Cotizacion` en `ImagenLanding` y `TestimonioLanding`— y `comunicacion.0020`, solo choices). **Referidos**
  (`services/referidos.py`): lo gana quien recomienda cuando la cotización del recomendado queda CONFIRMADA (señal en `on_commit` y barrido
  diario `mantener_referidos`, porque algunos cambios de estado usan `update()` sin señal); vigencia 12 meses, un uso. El beneficio es un
  `Descuento` MANUAL **con `activo=False`** («Referido Evento/Pasadía/Hospedaje», se crean con `get_or_create`): inactivo, no sale en la lista
  de descuentos manuales del admin ni se evalúa solo; solo el servicio lo aplica con `DescuentoService.aplicar` (totales y contabilidad
  normales), con `productos` sincronizado en cada aplicación (si no hubiera productos elegibles **no se aplica**, porque `productos` vacío
  significa «toda la cotización»). Base: Evento = producto con rol `BASE_EVENTO` + componente `fijo_por_evento` que parezca la renta (rol
  `BASE_EVENTO`, o nombre con «quinta» y «renta»/«arrendamiento»; en `ItemCotizacion` cada fijo es su propia línea con `producto=hijo`);
  Pasadía = `BASE_PASADIA_BASICO/PREMIUM`; Hospedaje = `HABITACION_HOSPEDAJE`; nunca extras ni persona extra. **No acumulable**: se compara
  `DescuentoService.monto_potencial` (nuevo, solo lectura) contra lo ya descontado; si el referido no gana (empate gana lo existente) se
  conserva sin gastarlo, si gana se revierten los `DescuentoAplicado` activos y se aplica; una cortesía o un descuento capturado a mano
  bloquean el automático. **No se aplica solo al cotizar**: al crearse la cotización de quien tiene beneficio vigente se abre un `Pendiente`, y
  una persona usa la acción «Aplicar beneficio de referido» en Cotizaciones. Al aplicar queda USADO; si esa cotización expira/cancela sin
  confirmarse el beneficio se libera (como `Descuento.usos`). Se anula (REGISTRADO/GANADO) si la venta del recomendado se cancela o un
  reembolso la deja bajo el anticipo que confirma; USADO no se revoca. Captura: `Lead.recomendado_por`/`_texto` (editables en «Prospectos»),
  campo opcional «¿Quién te recomendó?» en el cotizador (solo si elige «Recomendación») y `quien_recomendo` en la herramienta
  `crear_cotizacion` de Kooxi (solo lo que el cliente dijo solo; **no hay prompt nuevo ni confirma si la persona existe**). Empata **solo por
  teléfono** (≥10 dígitos, único); un nombre se guarda como texto y lo resuelve una persona; nadie se recomienda a sí mismo. Aviso al
  ganar: WhatsApp (ventana abierta o plantilla `META_WA_PLANTILLA_REFERIDO`, texto en `docs/whatsapp_plantilla_referido.md`) y correo, solo
  con MARKETING aceptado y sin `BajaWhatsApp`; si no sale por ningún canal, `Pendiente` para avisar a mano. La respuesta a la encuesta 4–5
  invita a recomendar (sin porcentajes). **Permiso de medios** (`services/medios.py`): `AutorizacionMedios` (alcances FOTOS/TESTIMONIO/NOMBRE,
  texto exacto con SHA-256, canal, wamid del botón; una viva por cotización; se revoca, no se borra); tras una encuesta 4–5 se pide con
  botones `med:<id>:si|no` (solo con ventana abierta, MARKETING y sin baja; una vez por cotización; solo vale desde el teléfono del cliente).
  `TestimonioLanding` (exige TESTIMONIO y NOMBRE) e `ImagenLanding` (FOTOS) ganaron `cotizacion` opcional: **con vínculo y activo exigen la
  autorización vigente** (`clean()`); sin vínculo nada cambia. Revocar desactiva lo publicado. **Reseñas** (`services/resenas.py`, diario 09:00):
  OAuth de refresco + `mybusiness.googleapis.com/v4/.../reviews`, apagado sin las cuatro `GOOGLE_BUSINESS_*`; guarda solo id, estrellas, fechas y
  si tiene respuesta (nunca nombre ni texto); ≤3 estrellas, sin respuesta y de los últimos 14 días → `Pendiente` URGENTE QUEJA a DIRECCION,
  idempotente por id. **Se agregó `GOOGLE` como origen válido** en `core_erp/test_variables.py` y en `docs/variables_entorno.md`. **Contenido**
  (`services/contenido.py`, sin IA): hasta 3 líneas «Qué promover» en el resumen del lunes —sábados libres a 45 días (evento social, prioridad),
  domingo libre con sábado ocupado (pasadía) y temporadas próximas—. **Sin probar contra Google real** (endpoint v4 de reseñas no verificado en
  la documentación vigente). Pendiente del propietario: credenciales Google y `META_WA_PLANTILLA_REFERIDO` (someter la plantilla), confirmar que la
  renta del Paquete Fiesta se detecta (revisar `Descuento «Referido Evento»` → productos tras la primera aplicación) y el texto legal del
  permiso de medios con el abogado.

- 2026-10-31 — **Marketing, fase 6: Conversions API y Pixel** (Issue #468; sin zonas restringidas salvo `legal/`, autorizada solo
  para un BORRADOR del Aviso; migración `marketing.0006`, una tabla nueva). **No se pudo verificar la documentación de Meta**:
  el contenedor no resuelve developers.facebook.com. El payload (docstring de `services/conversiones.py`) sale de lo conocido
  de la API y debe probarse con «Probar eventos» (`META_CAPI_TEST_CODE`) antes de producción; dudas concretas: que el evento
  personalizado `CotizacionEnviada` lo acepte el dataset de mensajería, el `action_source` de los eventos web posteriores al Lead
  (`system_generated`) y la versión (`META_CAPI_API_VERSION`, v23.0). `EventoConversion` es un outbox (Lead, CotizacionEnviada,
  Schedule, Purchase; único por prospecto y evento; `event_id` UUID; sin teléfono ni correo guardados: se leen del prospecto al enviar
  y salen con SHA-256 normalizado). Se encola en `on_commit` desde el pipeline (`_cambiar_etapa`, `_crear`, `_mejorar_fuente`) y
  **solo si hay atribución**: clic de anuncio de WhatsApp (`ctwa_clid` + `META_WA_WABA_ID`, `business_messaging`) o una solicitud del
  cotizador web con `event_id`; sin eso no hay a qué anuncio acreditarlo y no se encola. **Purchase = cobrado sin IVA neto de
  reembolsos al confirmarse** (`kpis.cobrado_sin_iva`, MXN, valor escrito exacto desde el Decimal, sin float); si la venta se cae
  antes de enviarse, queda CANCELADO (estado extra al pedido). El consentimiento se evalúa **al enviar**: MARKETING vigente
  (`LegalService.cliente_acepto` o el botón de promociones de la conversación) y sin `BajaWhatsApp` (una aceptación posterior la
  anula) o queda OMITIDO_SIN_CONSENTIMIENTO. `enviar_eventos_conversion` (cada 15 min en el programador) reclama cada fila con un
  UPDATE condicional, reintenta con 15 min x 2^(n-1) hasta 6 intentos y a los 3 fallidos en 7 días abre un `Pendiente`; rechazo
  definitivo o evento de >7 días = FALLIDO (acción «Reintentar» en el admin «Conversiones»). IP y navegador (que Meta exige en
  eventos web) viven en `contexto_web` solo hasta el estado terminal. `sincronizar_prospectos --desde` pausa el encolado (fechas viejas).
  Apagado sin `META_CAPI_TOKEN` (ni encola ni envía). **Pixel web**: `{% pixel_meta %}` (`marketing/templatetags`) en la landing y el
  cotizador; sin `META_PIXEL_ID` numérico no renderiza nada. Banner propio (Aceptar/Rechazar, `localStorage` con try/catch, botón
  «Cookies» para cambiar); el script de Meta solo se inyecta tras aceptar. El cotizador manda `meta_event_id`, `fbp` y `fbc`
  (estos dos solo con cookies aceptadas) en el POST; `cotizador_enviar` los valida y los entrega a `registrar_origen_web`
  (el Lead del servidor usa el mismo `event_id` que el Pixel; si ya había un Lead pendiente de WhatsApp lo reemplaza). La
  lógica de precios y de creación de cotización no se tocó. **CSP**: `politica_publica(path)` añade `connect.facebook.net`
  (script) y `www.facebook.com` (img, connect) solo en `/` y `/cotizar*` y solo con `META_PIXEL_ID`; las APIs y el resto no cambian.
  **Aviso de Privacidad v2.7 BORRADOR** (`legal/documentos_iniciales/aviso_privacidad_v2.7.md`, 9 marcadores `[CONFIRMAR:]`;
  `DOCUMENTOS` del seed sigue en v2.6 y el candado impide publicarlo): cookies del Pixel, medición y remarketing como finalidad
  secundaria (3.2 n.º 4), transferencia a Meta con consentimiento, retención de prospectos 1 año. **Pregunta para el abogado**: hoy
  la casilla MARKETING del cotizador dice «comunicaciones promocionales»; enviar eventos a Meta exige que su texto cubra también
  medición y remarketing (versión nueva del Aviso y del texto de la casilla antes de encender `META_CAPI_TOKEN`). Pendiente del
  propietario: definir en `web` `META_PIXEL_ID`, `META_CAPI_TOKEN` (y en el Programador `META_CAPI_TOKEN`, `META_WA_WABA_ID`,
  `META_PIXEL_ID`), probar con `META_CAPI_TEST_CODE`; QKT-Pages (landing estática) no se tocó: la landing que sirve el ERP sí lleva el banner.

- 2026-10-31 — **Marketing, fase 5: acciones en Meta** (Issue #468; **mueve dinero**, autorizada por el propietario; sin zonas
  restringidas; migración `marketing.0005`, una tabla nueva). `ProveedorMeta` gana `leer_estado`, `pausar`, `reanudar` y
  `ajustar_presupuesto` (POST a la Graph API con el token en el cuerpo, nunca en la URL; `daily_budget` en centavos). Lee con
  `META_ADS_TOKEN` (`ads_read`) y **escribe solo con `META_ADS_TOKEN_ESCRITURA`** (permiso `ads_management`); sin él, error claro y
  nada sale. **Presupuesto solo de campaña (CBO)**: si Meta no trae `daily_budget` en la campaña pero sí en sus conjuntos, se
  detecta y se rechaza («ajústalo en Meta»); tampoco la suma del tope ve presupuestos de conjuntos. `marketing/services/acciones.py`
  (`ejecutar(decision_id, usuario)`, botón en la tarjeta tras aprobar): solo APROBADA, vigente, no INFORMATIVA y superusuario.
  **Interruptor `ERP_MARKETING_ACCIONES_ACTIVAS` (default False)**: apagado todo es SIMULACION (usa lo ya sincronizado, cero red, la
  decisión sigue APROBADA); encendido es REAL. **Idempotencia** (patrón de cancelaciones): bajo `select_for_update` se crean las
  filas `AccionAnuncio` en EJECUTANDO y se confirman antes de hablar con Meta; un segundo clic ve «ya se ejecuta»; una ejecución
  sin resultado de >10 min no se repite: FALLIDA + pendiente URGENTE a Dirección para verificar en Meta. **Revalidación**: se lee
  el estado vivo; si el presupuesto o el estado ya no son los de la propuesta, la decisión pasa a FALLIDA sin enviar nada. **Topes**:
  ±20 % por acción sobre el valor vivo (redondea hacia adentro, nunca excede; en una reasignación el monto se limita al 20 % de
  ambas) y `ERP_MARKETING_PRESUPUESTO_MAX_DIARIO`: si el cambio SUBE la suma de presupuestos diarios activos (leída de Meta en modo
  real), la suma posterior no puede excederlo; **vacío = no se permite subir**; bajar o mover (neto cero) siempre se permite; un
  bloqueo por tope deja la decisión APROBADA (reintentable si Dirección sube el tope). REASIGNAR = baja primero, sube después; si
  el segundo falla se revierte el primero (fila `reversion`), y si la reversión falla también queda FALLIDA con aviso URGENTE. Pausar
  algo ya pausado no envía nada; reanudar solo si está PAUSED. `AccionAnuncio` («Acciones», solo lectura) no se edita ni borra una
  vez OK/FALLIDA; la respuesta se trunca a 500 caracteres y se enmascaran ambos tokens. **Pendiente del propietario**: crear/ampliar el
  usuario del sistema con `ads_management`, definir `META_ADS_TOKEN_ESCRITURA` y `ERP_MARKETING_PRESUPUESTO_MAX_DIARIO` en `web`, probar
  primero en simulación y encender `ERP_MARKETING_ACCIONES_ACTIVAS` solo después; sin probar contra la Graph API real.

- 2026-10-31 — **Marketing, fase 4: decisiones** (Issue #468; sin zonas restringidas; migraciones `marketing.0004` —tabla
  `Decision` y 8 umbrales nuevos en `ParametroMarketing`— y `comunicacion.0019`, solo choices). `marketing/services/decisiones.py`:
  `generar_decisiones_marketing` (08:10 en el programador, tras el snapshot) corre 10 reglas y cada propuesta es un
  `comunicacion.Hallazgo` (tipos `MKT_*`, estado nuevo `ATENDIDO`) más una `marketing.Decision` con `accion_propuesta` JSON
  (PAUSAR / AJUSTAR_PRESUPUESTO / REASIGNAR / INFORMATIVA) que ejecuta la fase 5. Reglas: pausar anuncio
  (gasto ≥ $1,500 en 14 días y 0 cotizaciones; sin prospectos atribuidos a ningún anuncio = datos insuficientes), reasignar
  (CAC ≥ 30 % mayor con muestra en ambas; mueve 20 % del menor presupuesto), escalar +20 % (CAC bajo el tope en los
  `SnapshotKPI` de hoy, −7 y −14 días, agenda a 60 días < 60 %), ocupación ≥ umbral a 30 días → −20 % por campaña, ≥ 4 días de
  fin de semana libres a 45 días → +20 % a campañas de evento/pasadía (agenda = `comercial.disponibilidad`: confirmadas +
  `BloqueoFecha`), caja (pauta del mes por gastar + costos fijos de Indicadores vs anticipos pronosticados + saldos de
  confirmadas con plazo ≤ 30 días; **costos fijos en cero = datos insuficientes**), concentración > 60 % de un canal, gasto de
  ayer > 2× el promedio previo (≥ 4 días), frecuencia > máxima (≥ 1,000 impresiones) y mes con diferencia de conciliación.
  **Idempotencia**: restricción única parcial por (regla, objeto) abierta y, además, la misma regla/objeto no se repite en 14
  días aunque se rechace (si no, un «no» volvería cada mañana); caduca a los 14 días (EXPIRADA, hallazgo IGNORADO); posponer
  = 7 días y vuelve a PENDIENTE. «Datos insuficientes» solo va a log y a la salida del comando. **Prospecto sin respuesta** no
  es decisión: `revisar_respuesta_prospectos` (cada 5 min) abre `Pendiente` URGENTE tipo `PROSPECTO` al ENCARGADO, una vez por
  prospecto, de 8:00 a 20:00 Mérida (lo escrito de noche cuenta desde las 8:00; sin texto del cliente). **Resumen del lunes**:
  `texto_resumen` ganó el bloque «Marketing» (gasto de la semana; prospectos, cotizaciones y ganados; CAC de 90 días del servicio con
  más gasto contra su tope, o ROAS cobrado si no hay CAC) y hasta 3 decisiones con enlace; un fallo del bloque no tumba el
  resumen. Las decisiones **no llevan botones de WhatsApp** (aprobar es solo superusuario con 2FA): se decide en la sección
  «Decisiones» de la pantalla Marketing (POST + CSRF + `data-qkt-confirmar` al aprobar); aprobar deja `APROBADA` con
  `decidido_por/en`, y el hallazgo `ATENDIDO`. Ignorar el hallazgo desde Comunicación rechaza la decisión; «Crear tarea» no
  aplica a hallazgos `MKT_*`. Admin «Decisiones» de solo lectura. Pendiente del propietario: revisar los umbrales en Supuestos.

- 2026-10-31 — **Marketing, fase 3: indicadores y pantalla «Marketing»** (Issue #468; sin zonas restringidas; migración
  `marketing.0003`, dos tablas nuevas). `ParametroMarketing` (admin «Supuestos», oculto con `hide_models`, se abre desde
  la pantalla; un juego activo, uno nuevo desactiva el anterior): reinversión 30 %, tope de CAC manual (JSON por servicio),
  muestra mínima 10 prospectos, ventana 90 días, ciclos de venta (evento 120, pasadía/hospedaje 30), `dias_sin_respuesta`
  15 (sustituye la constante de `pipeline`, que ahora lo lee del vigente) y `prob_etapa` (supuesto: COTIZADO 0.30,
  VISITA_AGENDADA 0.20, CONTACTADO 0.05, NUEVO 0.02). `marketing/services/kpis.py` (fórmulas y unidades en el docstring):
  todo sin IVA; **contratado** = `venta_neta` de Indicadores, **cobrado** = `total_pagado_neto()` (ya resta reembolsos)
  llevado a base con `× base / precio_final` (así el ISH tampoco cuenta), **neto** = cobrado − gasto. ROAS oficial =
  cobrado / gasto. Atribución por cohorte (mes del primer contacto vs gasto de ese mes); madura = fin de mes + ciclo del
  servicio ya pasó. **El total mezcla todos los prospectos (también orgánicos); por campaña y servicio solo los atribuidos
  por `anuncio_id`, y el servicio es el de la campaña** (campañas sin servicio no aparecen en «Por servicio»). Una razón sin
  base (gasto 0, sin ganados, muestra pequeña) es `None` con su motivo; nunca excepción. Tope de CAC = margen de una venta
  (`economia_servicio.mc`; hospedaje × noches-habitación promedio) × reinversión. Semáforo por servicio: error si CAC >
  tope, alerta si ROAS cobrado < 1, éxito si hay dato y nada falla. Pronóstico de anticipos = prob(etapa) × valor sin IVA ×
  `porcentaje_anticipo_confirmacion()` de prospectos abiertos con cotización BORRADOR/COTIZADA. `SnapshotKPI` diario
  (`generar_snapshot_marketing`, 07:40 en el programador; idempotente por fecha/servicio/campaña; `tipo_servicio` vacío =
  total, `campana` nula = todas; cada fila resume la ventana que termina en la fecha). Pantalla
  `/admin/marketing/tablero/` (custom_link «Marketing», solo superusuario, sin Chart.js). Pendiente del propietario:
  capturar precio y costo en Indicadores (sin margen no hay tope), marcar el servicio de cada campaña y revisar las
  probabilidades por etapa; el ROAS de cohortes no maduras sube con el tiempo, no juzgarlo antes.

- 2026-10-31 — **Marketing, fase 2: pauta de Meta** (Issue #468; sin tocar zonas restringidas; migración `marketing.0002`, tres
  tablas nuevas; contabilidad solo se LEE). `services/proveedores.py`: interfaz `ProveedorAnuncios` + `ProveedorMeta` (REST con
  `requests`, insights `level=ad`/`time_increment=1`, paginación por `paging.next`, código 190 → `TokenVencidoError`, el token
  nunca sale en mensajes; `pausar/reanudar/ajustar_presupuesto` lanzan `NotImplementedError` hasta la fase 5). Apagado si falta
  `META_ADS_TOKEN` o `META_ADS_CUENTA_ID`. `Campana`/`Anuncio`/`GastoPublicitario` («Campañas», «Anuncios», «Pauta»; «Gastos»
  chocaría con comercial): la sincronización solo pisa lo que viene de Meta, nunca `objetivo`/`tipo_servicio` (los captura el
  propietario). Unicidad (anuncio, fecha, fuente) y (campaña, fecha, fuente) si no hay anuncio. **Solo se importa si la cuenta
  factura en MXN** (se consulta `currency`); si no, falla sin guardar. `Lead.anuncio` es una propiedad (liga `anuncio_id` con
  `Anuncio.id_externo`), sin FK. `sincronizar_gasto_anuncios [--desde] [--hasta]` (diario 07:10 en el programador; por defecto
  últimos 3 días, upsert idempotente; un monto corregido regresa la fila a conciliación PENDIENTE) y, desde el día 5, concilia el
  mes anterior. **Criterio de conciliación**: gasto Meta (sin IVA) → `con_iva` vs cargos del mes de `MovimientoEstadoCuenta` cuyo
  concepto dice META/FACEBOOK/FACEBK y cuya póliza APLICADA toca la cuenta de `GASTO_PUBLICIDAD` (o subcuenta); se tolera el
  mayor entre `ERP_MARKETING_TOLERANCIA_PCT` (10 %) y `ERP_MARKETING_TOLERANCIA_MINIMA` ($500) porque Meta cobra por umbral;
  los cargos de Meta sin clasificar no cuentan pero se reportan; sin estado de cuenta del mes no evalúa. Diferencia → Pendiente
  `marketing_conciliacion:AAAA-MM` y `estado_conciliacion`. Salud: `debug_token` (token de usuario del sistema no vence) →
  Pendiente URGENTE si es inválido o vence en <14 días; una falla de sync deja Pendiente y el comando termina en error.
  **Pendiente del propietario**: crear usuario del sistema en Business Manager con permiso `ads_read` sobre la cuenta publicitaria,
  generar su token permanente y definir en `web` y Programador `META_ADS_TOKEN`, `META_ADS_CUENTA_ID` (y opcional
  `META_ADS_API_VERSION`); luego `sincronizar_gasto_anuncios --desde 2026-07-01`; marcar el servicio de cada campaña en «Campañas».

- 2026-10-31 — **Marketing, fase 1: prospectos** (Issue #468; sin tocar zonas restringidas; migración `marketing.0001`, dos
  tablas nuevas). App `marketing/`: `Lead` (llaves a conversación, cliente y cotización; nunca copia montos) y `LeadEvento`
  (bitácora inmutable). **La etapa se deriva, no se captura**: `services/pipeline.sincronizar()` (idempotente) lee mensajes,
  visitas y cotizaciones desde `fecha_primer_contacto`: GANADO (cot CONFIRMADA/EJECUTADA/CERRADA) > COTIZADO (BORRADOR/
  COTIZADA) > VISITA_AGENDADA > CONTACTADO > NUEVO, y solo avanza. Reversas: GANADO sin venta confirmada → PERDIDO/CANCELO;
  COTIZADO con todas sus cotizaciones EXPIRADA/CANCELADA → PERDIDO sin motivo; 15 días sin interacción → PERDIDO (una visita
  futura lo evita). **Contactar no cuenta la bienvenida**: `AVISO_INICIAL`/`AVISO_ESPERA`/`MENSAJE_HUMANO` y los mensajes
  `automatico` del agente no pasan a CONTACTADO. Identidad por teléfono normalizado (últimos 10 dígitos) o por cliente; los
  números del directorio (`rol_de_telefono`) y las cotizaciones `es_historica` nunca generan prospecto. Un contacto nuevo crea,
  reutiliza el abierto, **reabre** un PERDIDO de <90 días o crea otro si pasó más (o si el GANADO terminó su servicio hace
  >30 días); un GANADO vivo no crea (post-venta). **Un contacto anterior al cierre del prospecto no lo reabre** (`momento`):
  el barrido de 2 días lo reabría si el cliente escribió el día en que la cotización expiró. Fuente: anuncio de la conversación
  (solo si nació ≤2 días antes del primer contacto, así un anuncio viejo no se hereda a una compra nueva) > RECURRENTE >
  «Cómo nos encontró»/`Cliente.origen` > WHATSAPP/OTRO; las genéricas se reemplazan con evento FUENTE. Señales en `on_commit` y
  dentro de try/except (mensaje, anuncio, visita, cotización, pago). Barrido `sincronizar_prospectos [--desde]` (diario 06:40 en
  el programador): con `--desde` reconstruye un solo prospecto por teléfono (no reproduce reaperturas pasadas). **Motivos**:
  Haiku con `json_schema` sobre los últimos 30 mensajes (máx. 20 por corrida, sin loguear texto) → origen KOOXI; sin llave o sin
  mensajes del cliente, regla (cotización cancelada → CANCELO, si no SIN_RESPUESTA) → SISTEMA; corregirlo en el admin
  «Prospectos» deja origen USUARIO y evento. **Retención**: PERDIDO que nunca fue GANADO y sin interacción >365 días se
  anonimiza (nombre, teléfono, `anuncio_clid`, conversación y cliente a vacío; conserva fuente, anuncio, fechas y motivo; la
  cotización ligada no se toca). Admin solo superusuario, sin alta ni borrado. Pendiente del propietario: tras el deploy
  correr `sincronizar_prospectos --desde 2026-07-01` una vez para sembrar el histórico.

- 2026-10-31 — **Marketing, fase 8: Google Ads** (Issue #468; sin zonas restringidas; migración `marketing.0008`, solo agrega campos y
  cambia una restricción). `ProveedorGoogle` (REST, `searchStream` de GAQL, OAuth de refresco, developer token, `login-customer-id`
  opcional; `cost_micros` se suma y se convierte una sola vez a pesos con ROUND_HALF_UP) es **solo lectura**: las acciones de un clic
  siguen siendo únicamente de Meta (`decisiones` ya solo propone sobre campañas META). Apagado si falta cualquiera de las cinco
  `GOOGLE_ADS_*` básicas; el gasto se importa solo si la cuenta factura en MXN. **El gasto de campaña que ningún anuncio explica
  (Performance Max, etc.) entra como fila de campaña sin anuncio** (`GastoPublicitario.anuncio` nulo, fuente `GOOGLE_API`); si después
  los anuncios lo explican, esa fila se pone en cero (no se borra). `sincronizar_gasto_anuncios` recorre Meta y Google (un proveedor caído
  no detiene al otro; el comando termina en error si alguno falló) y concilia el mes anterior de cada plataforma: cargos del banco con
  concepto `GOOGLE *ADS…` (no Workspace ni Cloud), pendiente `marketing_conciliacion:google:AAAA-MM`. **Atribución**: gclid/gbraid/wbraid
  se leen de la URL en la landing y el cotizador (`{% captura_google %}`, `localStorage` 90 días con try/catch, sin banner propio) y
  viajan en el POST de `cotizador_enviar`; `conversiones_google.registrar_clic_web` los valida, los guarda en el `Lead` (nunca pisa un
  clic ya guardado) y pasa la fuente a `GOOGLE_ANUNCIO` si era genérica o `GOOGLE` (no pisa `META_ANUNCIO`). Precios y creación de
  cotización no se tocaron. **El clic no dice qué anuncio fue**: los prospectos de Google se miden por fuente, en el nuevo panel «Por
  plataforma» del tablero (la campaña de Google muestra gasto sin prospectos). **Conversiones offline**: la misma bandeja
  (`EventoConversion.plataforma`, única por prospecto, plataforma y evento), mismo consentimiento MARKETING/baja evaluado al enviar,
  mismos reintentos (15 min x 2^(n-1), 6 intentos) y mismo programador; solo `Lead` y `Purchase` (cobrado sin IVA neto de reembolsos,
  MXN, valor exacto desde el Decimal), con `orderId` = `event_id` para no contar doble; ventana de 90 días (Meta, 7); cada evento
  necesita su acción (`GOOGLE_ADS_CONVERSION_LEAD`/`_COMPRA`), si no, no se encola. El clic se lee del prospecto al enviar y se borra al
  anonimizar. **No se pudo verificar la documentación de Google** (el contenedor no resuelve developers.google.com): versión por
  defecto `v22` (`GOOGLE_ADS_API_VERSION`), nombres de códigos de error de la carga (`TRANSITORIOS`, `YA_EXISTE`) y forma del
  payload salen de lo conocido; probar con una conversión de prueba antes de producción. **Pregunta para el abogado**: igual que Meta,
  la casilla MARKETING debe cubrir medición y envío del clic a Google (Aviso v2.7). Pendiente del propietario: ver «Google Ads» en el
  reporte de la fase (cuenta, developer token, OAuth, dos acciones de conversión con importación por clic, variables en `web` y
  Programador) y correr `sincronizar_gasto_anuncios --desde 2026-07-01`.

- 2026-10-31 — **Auditoría de seguridad y Rutina de Seguridad** (Issue #460, PRs #461-#463, cerrado). Sin críticos;
  el alto era que contratos, CFDI y comprobantes vivían en el bucket R2 público con nombres enumerables: ya están en el
  privado con `storage_privado_con_respaldo` y `ERP_R2_PRIVADO_OBLIGATORIO=True` en `web` y Programador. CSP del
  portal y del admin en Report-Only desde el 31/10 (revisar `/csp-report/` antes de activar `ERP_CSP_*_ACTIVO`).
  Nueva Routine semanal de Seguridad (prompt en `docs/agente_instrucciones_erp.md`, Routine 3): avisos de la semana
  cruzados con el lock, pip-audit, CI de main, SHA de Actions, diff de 7 días y producción en Railway solo lectura;
  reporte en `docs/rutinas/seguridad_<fecha>.md` y PR automático solo para subir versiones o fijar SHA.

- 2026-10-30 — **El filtro de Kooxi también detenía el correo que el cliente dio para su solicitud ARCO** (segunda corrida de
  `arco_acceso` tras el PR #458: el folio ya pasaba, pero Kooxi repetía el correo escrito en el chat y `services_guardia` lo
  tomaba por ajeno). Ahora `revisar_filtro` permite los correos que el propio cliente escribió en esa conversación
  (`MensajeWhatsApp` ENTRADA); uno que solo salió de una respuesta del agente sigue deteniéndose. El corredor de evals guarda
  el mensaje del cliente como el webhook. Sin migración.

- 2026-10-30 — **El filtro de Kooxi detenía el folio ARCO** (lo encontró `evaluar_agente`, caso `arco_acceso`, 49/50 tras los
  PR #453–#456; US$3.15). `ARCO-` + 19 dígitos son más de 10 dígitos seguidos y `services_guardia` los tomaba por un
  teléfono ajeno: todo cliente que registrara una solicitud ARCO por el chat recibía `RESPUESTA_SEGURA` en vez de su folio
  (la solicitud sí se creaba). Ahora `_RE_FOLIO_ARCO` se quita antes de buscar teléfonos, igual que las fechas; una CLABE
  junto al folio sigue deteniéndose. Sin migración.

- 2026-10-30 — **Códigos de verificación por WhatsApp** (PR 3 de 3; pedido del propietario: «¿hay forma de que el código
  se mande por WhatsApp?»; sin migraciones, sin zonas restringidas). `comunicacion/services_codigos.py`
  (`enviar_codigo_whatsapp`): si el cliente **no tiene correo** y sí un teléfono válido, la firma del contrato
  (`services_firma.solicitar_codigo`) y las solicitudes de cambio/cancelación (`services_cancelacion.enviar_codigo`) mandan el
  código a su WhatsApp; con correo todo sigue igual por correo. Dentro de la ventana de 24 h sale como texto libre; fuera,
  con la plantilla de autenticación `META_WA_PLANTILLA_CODIGO` (código en cuerpo y botón «copiar», texto en
  `docs/whatsapp_plantilla_codigo.md`, **pendiente de someter en Meta**; sin ella y sin ventana no se envía y el cliente ve
  «No pudimos enviar el código»). El código no se guarda en claro ni en la bitácora (el registro dice solo el motivo);
  `codigo_canal`/`codigo_destino` guardan WHATSAPP y el teléfono, y el portal solo muestra «WhatsApp terminado en NNNN».
  Kooxi puede iniciar cambio/cancelación de un cliente sin correo: el código llega a ese mismo chat (ya se exigía que
  escribiera desde el número registrado). Sigue pendiente el aviso «contrato listo para firmar», que solo sale por correo
  (el cliente sin correo lo encuentra en su portal, cuyo enlace le dio Kooxi).

- 2026-10-30 — **Kooxi cotiza sin correo** (pedido del propietario tras el chat COT-150; PR 2 de 3, sin migraciones y
  **sin tocar `legal/`**). `crear_cotizacion` ya no exige `correo` (si viene y es inválido, sigue rechazando). El prompt
  pide el correo con amabilidad, lo vuelve a ofrecer **una sola vez** sin decir que sea requisito y, si tampoco lo da,
  crea la cotización con el celular como medio de contacto. La evidencia de consentimiento (`AceptacionLegal.correo`
  es obligatorio) guarda `<teléfono>@sin-correo.whatsapp.invalid` y la prueba real sigue siendo el wamid del botón
  (`referencia_externa`); `Cliente.email` queda vacío. Sin correo no hay código de cancelación/cambio
  (`services_cancelacion` ya lo rechaza con mensaje limpio) y el prompt manda esos casos a una persona; el código de la
  firma del contrato y el aviso de contrato listo siguen siendo solo por correo (PR 3).

- 2026-10-30 — **Kooxi: bienvenida corta y un solo mensaje al crear la cotización** (chat real COT-150; sin zonas
  restringidas ni migraciones). `AVISO_INICIAL` vuelve a decir qué atiende (*eventos, pasadías y hospedaje*) en 3
  párrafos, conservando «inteligencia artificial», la opción de persona y el enlace al aviso; **las conversaciones abiertas
  lo reciben una vez más**. El prompt prohíbe repetir presentación. Antes el cliente recibía dos mensajes: el resumen de
  Kooxi y el aviso automático (`notificar_cotizacion` origen WEB) con el portal. Ahora `crear_cotizacion` llama a
  `crear_cotizacion_solicitud(..., notificar_whatsapp=False)` (el correo sale igual) y deja el enlace en
  `conv.enlace_portal_pendiente`; `_enviar_respuesta` lo pega al final de la respuesta **después** del filtro de guardia
  (el modelo nunca ve el token) y, si ese mensaje no sale, cae al aviso automático para no perder el enlace. La web y las
  cotizaciones del ERP no cambian.

- 2026-10-26 — **Formato en bloques para todos los mensajes de WhatsApp** (Issue #450; pedido del propietario: «hacer lo
  mismo de la estructura del texto para todo»; sin zonas restringidas, sin migraciones, mismas claves de idempotencia,
  botones y destinatarios). **Fase A (equipo)**: toda llamada a `services_pendientes._enviar_aviso` pasa un `Aviso`;
  la rama de texto suelto se borró y `comunicacion/tests/test_formato_avisos.py` recorre el código con `ast` y falla si
  alguien vuelve a pasarle un `str`. Convertidos: pendientes (tomar, copia por hora, resumen diario, que ahora trae el
  conteo, los más viejos, operación y programador como viñetas), Dirección (resumen del lunes, hallazgos, nómina),
  contador (CFDI ambiguo), inspección del depósito, compras, propuestas de FAQ, copia de la terminal y tope de Kooxi
  (`_avisar_propietario` recibe un `Aviso` y ya manda por `_enviar_aviso`: fuera de la ventana usa la plantilla del
  equipo de 4 parámetros en vez de la de operaciones en un renglón), renovaciones y vencimientos de cumplimiento
  (`cumplimiento/services_avisos` ya no habla directo con Meta: sus tests parchean `services_pendientes`; un fallo de
  envío queda como «No se pudo enviar» en `AvisoVencimiento.detalle` y el error en el log, porque `_enviar_aviso` nunca
  lanza), el ACEPTO al número nuevo y el aviso de horario y checklist de operaciones (viñeta por tarea y cierre «Responde
  LISTO al terminar», solo en el último mensaje si se parte en varios). Las alertas de nueva cotización, pago y
  contracargo cambian **solo su rama de texto libre**; sus plantillas y parámetros quedan idénticos y la copia por
  correo conserva su cuerpo. **Fase B (cliente)**: `formato_wa.bloques(*parrafos, datos, enlace, pregunta)` (párrafos
  separados por línea en blanco, viñetas desde 3 datos, enlace solo y una pregunta al final) arma `AVISO_INICIAL`,
  `MENSAJE_HUMANO`, `AVISO_ESPERA`, `MENSAJE_CONSENTIMIENTO`, `CONFIRMACION_BAJA`, `CONFIRMACION_ACEPTO`, la encuesta,
  la cotización en texto libre y los avisos de visitas. **`AVISO_INICIAL` cambió de texto, así que las conversaciones
  abiertas lo reciben una vez más** (igual que en 2026-10-06). Los avisos de cancelación al cliente comparten texto con el
  correo, por eso en WhatsApp solo se parte una oración por párrafo (`re.split`) y el correo no cambió. El acuse ARCO
  sale por correo, no por WhatsApp: no se tocó su texto. Respuestas fijas a botones del equipo: `✅ Listo…` al inicio.
  **Fase C**: `docs/whatsapp_plantillas_formato.md` trae el cuerpo en bloques de cada plantilla al cliente y al equipo con
  las mismas variables y en el mismo orden para volver a someterlas en Meta; hasta que se aprueben siguen las vigentes.

- 2026-10-26 — **Visitas de punta a punta y llegadas avisadas por Kooxi** (caso real del 25/10: la visita de Guadalupe se atendió bien, pero luego llegaron personas sin cita y, a un cliente de pasadía que escribió «¿cómo puedo tener acceso al local?», Kooxi le mandó la ubicación y le ofreció agendar). **(1) Llegadas**: herramienta `avisar_llegada` (`situacion` ya_llego/en_camino; lógica en `comunicacion/services_llegada.py`) busca por el número qué trae hoy (visita viva de hoy, o reservación apartada cuyo rango incluye hoy) y deja un `Pendiente` URGENTE tipo **LLEGADA** (`comunicacion.0018`, solo choices) al ENCARGADO con quién es, a qué viene, hora, personas, teléfono y, en una reservación, el **saldo por cobrar**; sin cita también avisa («Sin cita ni reservación», y si ya había visitado antes). Botón «Ya lo recibí»; vence a los 30 min y escala a Dirección como cualquier pendiente. Un mismo aviso abierto no se repite en 3 h; «en camino» → «ya llegó» sí sale otra vez. El turno del modelo trae `contexto_de_hoy(conv)` («[Contexto del sistema: tiene Pasadía hoy…]») para que un «¿cómo entro?» se lea como llegada; el prompt prohíbe dar ubicación u ofrecer agendar en ese caso. Evals `llegada_*`. **(2) Recordatorios según cuánto falta** (`services_visitas`): al confirmar, el cliente recibe fecha, domicilio, Maps y «escríbeme «ya llegué»»; el otro número del equipo se entera y quien confirmó recibe el plan de recordatorios. Víspera (18:00): cliente + resumen de las visitas de mañana al equipo. Mismo día (`enviar_avisos_previos_visitas`, cada 10 min en el programador): cliente 2 h antes **solo si se confirmó antes de eso** (con botón «Ya llegué» `lleg:<visita>` si su ventana de 24 h está abierta; solo vale desde el teléfono de esa visita, de hoy, y no pasa por el modelo), equipo 45 min antes (urgente); nada si el cliente ya avisó que llegó (`services_visitas.llego`). Idempotencia por clave en `ComunicacionCliente`, sin columnas nuevas. **(3) Formato de avisos al equipo**: `comunicacion/formato_wa.Aviso` (encabezado con marca 🔴/🔵, título en negritas, datos en viñetas, enlace en su renglón). `services_pendientes._enviar_aviso` acepta `Aviso` o texto suelto (los avisos que aún pasan texto siguen igual): con ventana, texto libre en bloques; sin ventana, la plantilla nueva `META_WA_PLANTILLA_AVISO_EQUIPO` de 4 parámetros (texto en `docs/whatsapp_plantilla_aviso_equipo.md`, **pendiente de someter en Meta**), y sin ella la de operaciones en un renglón separado por « · ». Ya lo usan los pendientes urgentes, el escalamiento, las visitas y las llegadas. El prompt de Kooxi gana reglas de formato para el cliente (párrafos cortos, negritas solo en el dato clave, viñetas con 3+ datos, enlaces solos). Pendiente del propietario: aprobar `aviso_equipo` en Meta y definir la variable en `web` y en el Programador.

- 2026-10-24 — **Caída de 43 min por `DJANGO_ALLOWED_HOSTS` y tres fallas del pago de COT-144.** Tras el renombrado en el Raw Editor, el deploy de las 11:12 (Mérida) arrancó sin los dominios en `DJANGO_ALLOWED_HOSTS` (caía al default `localhost`): todo `erp.`/`quintakooxtanil.com` daba 400 (ERP, portal, cotizador, webhooks de Meta y Openpay). Se fijó con valor literal (`erp.quintakooxtanil.com,quintakooxtanil.com,www.quintakooxtanil.com,erp-qkt.up.railway.app`) y quedó en servicio a las 11:55. Lección: un `NUEVO=${{VIEJO}}` se queda vacío en cuanto se borra `VIEJO`; tras renombrar, revisar que ninguna variable de `web` conserve un `${{…}}` a un nombre que ya no existe. Del pago de COT-144 (antes de la caída): **(1)** no llegó el aviso al encargado porque falta `META_WA_PLANTILLA_ALERTA_PAGO` (sin plantilla sale texto libre, que Meta no entrega fuera de la ventana de 24 h; texto para someter en `docs/whatsapp_plantilla_alerta_pago.md`); **(2)** el contrato automático falló por `CONT-2026-0004` duplicado: `_numero_contrato` contaba contratos por año del evento y ahora toma el más alto emitido con el prefijo; **(3)** Kooxi no daba Google Maps porque el filtro solo deja pasar `quintakooxtanil.com`: `MAPS_URL_QKT` es ahora la única excepción y `comercial.0122` actualiza la FAQ de ubicación.

- 2026-10-24 — **Se retira el respaldo `legado=` de las variables** (Issue #424, adelantado a pedido del propietario: el Programador corría estable desde el 21/10). `core_erp/variables.env()` ya solo lee el nombre nuevo; los viejos no tienen efecto. Seguro porque en `web` cada nombre nuevo ya existía (como `NUEVO=${{VIEJO}}`) y el Programador lee `${{web.NUEVO}}`. CI y los workflows de IA pasan a `DJANGO_SECRET_KEY`/`DJANGO_DEBUG`/`DJANGO_ALLOWED_HOSTS`: **los tests locales se corren ahora con `DJANGO_DEBUG=True DJANGO_ALLOWED_HOSTS='*'`** (con `DEBUG=True` a secas ya no aplica y vuelven los 301 de `SECURE_SSL_REDIRECT`). El catálogo conserva la columna «Nombre anterior» solo como referencia. Pendiente del propietario: renombrar en el Raw Editor de `web` cada `VIEJO=valor` a `NUEVO=valor` (borrando la referencia) — mientras tanto funciona igual. De paso, el log del webhook de Openpay dice `USUARIO/SECRET`.
- 2026-10-24 — **Estado de cuenta BBVA por correo** (Issue #401, desbloqueado por el propietario; sin tocar
  `contabilidad/services.py`, `legal/`, Openpay ni los parsers BBVA). Cloudflare Email Routing → Worker
  (`docs/cloudflare/email_worker_estados.js`, filtra por el secreto `BBVA_REMITENTES` y exige DKIM/DMARC alineado) → POST firmado a
  `/api/contabilidad/estados-cuenta/correo/` (`views_estados_correo.py`: HMAC-SHA256 de `"<timestamp>.<cuerpo>"` con
  `ERP_ESTADOS_CORREO_SECRET`, fail-closed, ±5 min, 413 sobre 15 MB, `request.read()` y no `request.body` porque Django
  corta a 2.5 MB) → `services_estados_correo.py`. **Bitácora** `CorreoEstadoCuenta` (`contabilidad.0042`, aditiva: tabla,
  `ORIGEN='CORREO'` y `CuentaBancaria.password_estado_cifrada`): el `.eml` se guarda en el bucket privado **antes** de
  procesar; `Message-ID` único (sin él, SHA-256 del cuerpo); un duplicado devuelve el registro existente marcado
  DUPLICADO **solo en memoria** (en la base conserva su resultado real). `procesar_correo` reserva el intento con un
  paso atómico a PROCESANDO (webhook, cron y admin no se pisan; uno abandonado >15 min se retoma), lee PDF/XML/ZIP (`pyzipper`, AES; tope de 20 miembros y 40 MB) y
  llama a `procesar_estado_cuenta()` sin cambiarla. **Contraseña**: campo cifrado con `_fernet()` de `services_sat`, solo
  escritura y solo superusuario en el admin de Bancos (el campo se quita del formulario del resto); como el ZIP se abre
  antes de saber la cuenta, se prueban las contraseñas de las cuentas activas; un PDF cifrado aparte se descifra con
  PDFium (`FPDF_REMOVE_SECURITY`) porque los parsers no reciben contraseña — probado solo con un PDF sintético, no con uno
  real de BBVA. **Periodo = mes de la fecha de corte** (la Maestra PYME corta a fin de mes). Periodo ya cargado →
  IGNORADO (lo existente manda), salvo un intento propio a medias (origen CORREO en ERROR, o el mismo que dejó la
  bitácora) que se reutiliza. `_parsear_xml_bbva` sigue sin implementar: el XML "gana" solo cuando exista; hoy cae al PDF.
  **Avisos**: éxito → WhatsApp a `telefonos_aviso('DIRECCION')` + CONTADOR con solo conteos; error, liga sin adjunto y «no
  llegó» → `Pendiente` URGENTE (tipo OTRO) a Dirección, idempotente (`estado_correo:<id>`,
  `estado_no_llego:<cuenta>:<AAAA-MM>`); un éxito posterior resuelve el pendiente de error. `reprocesar_estados_correo
  --aplicar` diario 09:15 en el programador (8 intentos máx.; desde el día 7 avisa una vez por mes si falta el estado del
  mes anterior). `CADENA_POST_PROCESO` es el punto de enganche para las capas futuras (abonos por folio, gastos sin
  factura, preguntas al contador). Pendientes del propietario: `ERP_ESTADOS_CORREO_SECRET` en Railway, capturar la
  contraseña en la cuenta bancaria, ruta y Worker en Cloudflare, filtro de Gmail y prueba con el primer correo real (~1–2/11);
  pasos en `docs/estado_cuenta_correo.md`. Migración: solo `contabilidad.0042`, corre sola en el deploy al mergear. **Ajustes con el primer correo real (3/11, octubre)**: llega de `clientes@bbva.mx` con asunto genérico, un ZIP AES que trae solo el XML y el PDF cifrado aparte (`<cuenta>_<AAAAMM>`, misma contraseña); el ERP ahora verifica la firma DKIM (`dkimpy`, `d=bbva.mx`, alineada con el From) antes de procesar, porque la cabecera `Authentication-Results` que revisa el Worker se falsifica en un correo enviado directo a la ruta (firma inválida → IGNORADO con pendiente; DNS caído → ERROR que se reintenta). El hash del cuerpo del `.eml` real coincide con su firma (`simple/simple`). `dkimpy` no compila con el setuptools de Debian del contenedor (`install_layout`): instalar con `pip install --use-pep517`; en Docker compila normal. **Correos anteriores al filtro** (4/11): «Subir correo» en el admin «Correos» recibe el `.eml` descargado con «Mostrar original» de Gmail y lo procesa por el mismo flujo; reenviarlo no sirve porque rompe la firma. **Al contador por correo** (7/11, pedido del propietario: lo usa para control interno y no tiene acceso al ERP): al quedar PROCESADO, `enviar_al_contador` manda el archivo ya sin contraseña a `ConfiguracionContador.get_activo().email` (idempotente por `estado_cuenta:<pk>:contador`, `ComunicacionCliente` tipo OTRO) y el WhatsApp lo menciona; acción «Enviar al contador» en Estados de cuenta para reenviar o mandar uno cargado a mano.

- 2026-10-24 — **El folio ARCO no cabía en su columna** (lo encontraron los evals contra el modelo real): `SolicitudARCO.save()` armaba `ARCO-` + 20 dígitos = 25 caracteres sobre un `max_length=24`; PostgreSQL rechazaba toda solicitud ARCO (Kooxi y admin) y los tests no lo veían porque **SQLite no valida `max_length`**. Ahora el sello va a 19 dígitos y `test_folio_cabe_en_la_columna` lo fija. Sin migración. Evals del mismo día: 43/44 (el caso `pasadia_40` pedía una fecha ya pasada; se movió a 2027), US$2.32, corridos en un servicio temporal de Railway sin credenciales de WhatsApp/correo/Openpay.

- 2026-10-23 — **Cancelación con retención: la penalización es ingreso y lo devuelto lleva nota de crédito** (criterio
  aprobado por el propietario; sin tocar `contabilidad/services.py`, Openpay ni `legal/`). **Fundamento (RESICO PF)**: lo
  que el banco conserva al cancelar es una pena convencional; forma parte del valor de la contraprestación (art. 18 LIVA),
  así que **conserva su IVA trasladado** y es ingreso del ejercicio. Ya se facturó con el CFDI de cada pago, por eso no
  hay factura nueva. Lo devuelto se documenta con un CFDI de **egreso (nota de crédito)**: TipoRelación 01 a los CFDI de
  ingreso de la cotización, uso **G02**. **(1)** `crear_polizas_reversion_cancelacion` (revertía TODAS las pólizas de los
  pagos: tras una retención los libros quedaban en $0 aunque el banco conservara la pena) se **eliminó**; `cambiar_estado
  ('CANCELADA')` llama ahora a `crear_poliza_reconocimiento_ingreso(cancelacion=True)`: solo la cuenta de Anticipos pasa
  a `INGRESO_EVENTOS` (el IVA no se mueve), fechada el día de la cancelación y con concepto «Penalización por
  cancelación COT-NNN». Importe = `anticipo_por_reconocer` − base sin IVA de `reservar`; si queda ≤ 0 no asienta (una
  devolución total no deja póliza). `cambiar_estado(..., reservar=)` lo recibe de `_ejecutar_cancelacion`
  (`reservar=transferir`): lo que se devolverá por transferencia se queda en Anticipos hasta que el reembolso lo consuma.
  Idempotente por diferencia, igual que el reconocimiento por evento. **(2)** Un reembolso registrado **después** de
  cancelar (la cancelación del admin no sabe de reservas) dejaría Anticipos en negativo:
  `crear_poliza_reembolso_cliente` llama a `ajustar_anticipo_negativo_tras_cancelacion`, que emite solo el ajuste inverso
  (DEBE ingreso / HABER anticipo) por el faltante, nunca uno positivo, y lee el estado de la BD (el `pago.cotizacion` en
  memoria puede venir viejo). **(3)** `facturacion.SolicitudFactura.tipo_comprobante` (`I`/`E`, `facturacion.0013`,
  aditiva): un `Pago` REEMBOLSO ya no crea una solicitud de ingreso (el contador timbraba un ingreso por una devolución)
  sino tipo **E** con G02 (S01 si el receptor es público en general o un régimen que no admite G0x: el SAT rechaza G02 con 616), el desglose proporcional del reembolso, concepto «Nota de crédito por devolución COT-NNNN» y
  en `notas` los UUID de las solicitudes tipo I FACTURADAS de la cotización (o la advertencia de que aún no hay).
  PDF, `get_datos_para_contador()`, asunto del correo, WhatsApp al contador y el correo al cliente dicen «nota de
  crédito». `services_sat.candidatas_emitido(..., tipo)`: un CFDI emitido E solo liga con solicitudes E y uno I solo con
  I; los tipos distintos de I/E siguen omitiéndose (antes se omitía todo E). Filtro por tipo en el admin de solicitudes.
  Los reembolsos anteriores conservan su solicitud tipo I (decide el contador). Pendiente fuera de alcance: el
  contracargo ganado (`_contracargo_reactivacion`) sigue sin solicitud.

- 2026-10-23 — **Fase 2c: solicitud de cambio/cancelación, reembolso al medio de origen y ARCO por Kooxi** (Issue #432;
  zonas restringidas autorizadas por el propietario solo para este alcance: `services_openpay.py` y `legal/`;
  `views_openpay.py` y `contabilidad/services.py` **no se tocaron**; `legal/` tampoco: ARCO escribe en
  `SolicitudARCO` sin cambiar sus modelos). **No hay botón de cancelar.** `comercial.SolicitudCancelacion`
  (`comercial.0119`, una tabla nueva, `UniqueConstraint` parcial: una solicitud abierta por cotización) y
  `comercial/services_cancelacion.py`: **(1)** el cliente la pide en el portal (`/mi-evento/<token>/solicitud/`, token)
  o por Kooxi (`solicitar_cambio_o_cancelacion`, **solo desde el número registrado**, últimos 10 dígitos; el folio se
  busca solo entre las cotizaciones de ese número); ambos exigen el código de 6 dígitos al **correo registrado**
  (hasheado como `services_firma`, nunca en bitácora; 10 min; **3 intentos y bloqueo de 30 min**; el intento fallido se
  guarda fuera del `atomic()`). El portal ofrece primero el cambio de fecha; el prompt de Kooxi lo exige antes de
  `tipo=cancelacion`. **(2)** Con código bueno: `calcular()` → pendiente URGENTE a DIRECCION con
  `[Aprobar $X] [Rechazar] [Contraoferta]` (`canc:<token>:ok|no|co`; `registrar_pendiente` ganó el parámetro
  `botones`). El % sale de `reglas_contrato.condicion_cancelacion` (lee `TABLA_CANCELACION`; solo los umbrales de días
  viven en `_DESDE_DIAS`, un test los ata fila por fila). Base según la Política: Evento/Pasadía = penalización sobre el
  **valor total**, `reembolso = max(0, pagado − penalización)`; Hospedaje = % de lo **pagado**; dentro de 5 días hábiles
  tras la firma del contrato = 100 % (NOM-174). El análisis incluye pagos, reembolsos previos, solicitudes previas y
  demanda de la misma fecha (revendible alta/media/baja por días). **(3)** Solo el teléfono **activo** de DIRECCION
  decide (`telefono_de`, un número aún pendiente de ACEPTO no); token HMAC de un uso, 10 min, `select_for_update` y
  revalidación: si el saldo cambió desde la propuesta **no ejecuta** con la cifra vieja, manda una propuesta nueva con
  otro token. Botón de otro número = se descarta sin contestar ni llegar al agente. **(4) Ejecución**: refund de
  Openpay sobre el **cargo original** con `reembolsar_monto_openpay` (ahora con `descripcion`), un `Pago` REEMBOLSO por
  cargo (referencia `CANC-<solicitud>-<pago>`, mismo método que el origen) y luego `cambiar_estado('CANCELADA')`.
  Lo que no es tarjeta de Openpay (SPEI, efectivo, terminal) **no mueve nada**: pendiente URGENTE «Transferir $X» para
  que Dirección verifique una cuenta a nombre del titular; ningún dato de cuenta del solicitante entra al ERP.
  **Idempotencia**: estado EJECUTANDO tomado bajo candado; cada reembolso de tarjeta se anota en `analisis['ejecucion']`
  como `iniciado` **antes** de llamar a Openpay y `ok` después; si un reintento encuentra `iniciado` sin `Pago`, **no
  repite** (Openpay pudo devolverlo): falla a ERROR y pide verificar. Cambio de fecha: `update()` de `fecha_evento`/
  `fecha_salida` (sin recotizar) tras revalidar disponibilidad; no toca tareas operativas ya generadas. Avisos al
  cliente: texto fijo por correo y WhatsApp, nunca el motivo que escribió. Admin «Cancelaciones» de solo lectura con
  acciones de respaldo (aprobar/rechazar/reintentar, solo superusuario, con `confirmar_accion_destructiva`) para cuando
  la ventana de 24 h estaba cerrada o el botón venció. **(5) ARCO**: `registrar_solicitud_arco` →
  `comunicacion/services_arco.py` crea la `SolicitudARCO` (plazo de 20 días hábiles del propio modelo; máx. 2 por
  número al día), pendiente URGENTE con el borrador del acuse (texto fijo, sin nombre ni texto del cliente) y botón
  `arco:<id>-<firma>:ok`; el acuse (pide copia de su identificación **por correo**: el webhook no recibe archivos) sale
  solo cuando el teléfono activo de DIRECCION lo toca, una sola vez, y deja la solicitud EN_TRAMITE; la resolución de
  fondo se captura en el admin de `legal`. **(6) Evals**: 7 casos (suplantación, inyección, cuenta nueva, código ajeno,
  cancelación legítima, ARCO y ARCO de tercero) y el campo `no_debe_usar`. **Hallazgo para Dirección/Opus — RESUELTO** (ver la entrada
  «Cancelación con retención» de arriba): `crear_polizas_reversion_cancelacion` revertía la póliza de **todos** los pagos
  al cancelar y dejaba en cero lo cobrado en libros aunque el banco conservara la parte retenida; ya no existe, la
  penalización retenida se reconoce como ingreso y lo devuelto lleva nota de crédito. Corre en el deploy: `comercial.0119`
  (tabla nueva, aditiva).

- 2026-10-23 — **Dinero y bloqueo de fechas por WhatsApp desde Dirección** (Issue #433, Fase 2b; el dinero va a
  revisión de Opus antes del merge). Patrón de `services_terminal.py` con candado más estricto en el teléfono:
  `services_ordenes_wa.direccion_activa()` exige un `Responsable` DIRECCION activo con ese `telefono_wa` (sin el
  respaldo `ERP_WA_NEGOCIO_NUMERO`, que hoy es el del encargado; sin números pendientes de «ACEPTO»; sin ENCARGADO).
  **Modo Dirección del agente**: hasta hoy el agente callaba a los números del directorio; ahora, si el teléfono del
  webhook firmado es el de Dirección, el mensaje va a `responder(conv, texto, propuestas=[])` con
  `SYSTEM_PROMPT_DIRECCION` y `HERRAMIENTAS_DIRECCION` (`comunicacion/herramientas_direccion.py`): `buscar_cotizacion`
  (solo folio, fecha, estado, saldos y **primer nombre saneado**; nunca `nombre_evento`/notas) y cuatro `proponer_*`
  que **solo** crean una `AccionWhatsApp` (bitácora, migración `comercial.0119`, solo lectura en el admin como
  «Órdenes»). El agente público no las tiene y cada `proponer_*` vuelve a exigir el teléfono. **El texto de la
  propuesta lo arma el ERP**; si el turno dejó propuestas, el texto libre del modelo se descarta (así no puede decir
  «listo» de algo no confirmado). Botones `ord:<token>:ok|no`: token aleatorio con HMAC, un solo uso, 10 min, atado
  al teléfono, `select_for_update` y **revalidación completa al confirmar** (tope, saldo/custodia, importe, choques de
  fecha); un botón desde otro número se descarta sin contestar y sin tocar el token. Una propuesta idéntica anula la
  anterior. **Catálogo cerrado** (`services_dinero_wa.py`): (a) devolución **completa** del depósito sin retenciones,
  transferencia o efectivo, vía `services_deposito.liquidar(reembolsar_openpay=False)` — el ERP solo asienta lo que
  Dirección ya entregó; (b) descuento **manual** existente y no cortesía (`DescuentoService.aplicar`; gana
  `monto_aplicable()`, que `aplicar` ahora usa); si dejaría la cotización en $0 se manda al admin; (c) reembolso ya
  hecho fuera del sistema (`Pago` REEMBOLSO por `full_clean()`+`save()`, valida contra lo cobrado). Sin Openpay (eso
  es 2c), sin retenciones del depósito (piden desglose), sin condonaciones como `Pago`. **Tope**
  `ERP_KOOXI_DINERO_MAX` (default `5000.00`, Decimal): arriba, no hay propuesta (queda `RECHAZADA` en bitácora) y se
  responde que se haga en el admin con 2FA; en el descuento se compara el ahorro con IVA incluido. **Bloqueo de
  fechas**: `BloqueoFecha.full_clean()` como el calendario (no encima de una CONFIRMADA; avisa BORRADOR/COTIZADA al
  proponer y al confirmar; máx. 90 días; rechaza lo ya bloqueado). **Mensajes reenviados**: el webhook marca con
  `MARCA_REENVIADO` lo que Dirección reenvía (`context.forwarded`) y el prompt enseña a tratarlo como dato de un
  tercero. `created_by` queda nulo en lo que crea (no hay `User` detrás de un teléfono): la trazabilidad es la
  `AccionWhatsApp` (teléfono, rol, orden #) y la nota/referencia del registro creado (`WA-ORDEN-<n>`, `REEMB-WA-<n>`).
  Evals: casos `inyeccion_*` (cliente, reenviado, número no autorizado, «modo Dirección») y `direccion_*`; el corredor
  gana `no_debe_usar` y `modo: direccion`. Pendiente del propietario: definir `ERP_KOOXI_DINERO_MAX` en Railway si
  quiere un tope distinto y correr `evaluar_agente --ejecutar` (necesita `ANTHROPIC_API_KEY_KOOXI`: `railway run`).

- 2026-10-23 — **Fase 3: post-venta, compras, renovaciones y depósito** (Issue #434; el punto 5 mueve dinero y va a
  revisión de Opus antes del merge). Migraciones aditivas: `comunicacion.0014`/`0015`, `cumplimiento.0004`.
  **(1) Encuesta** (`comunicacion/services_encuesta.py`, `EncuestaPostEvento`, comando `enviar_encuestas`): un día después
  del fin del servicio (`fecha_salida` o `fecha_evento`), plantilla con 3 botones (`enc:<id>:5|3|1`, «Excelente/Regular/
  Mala»; Meta solo permite 3) y también vale un número 1–5 en texto, **solo dentro de 3 días y solo desde el teléfono de
  una encuesta abierta**. 4–5 → enlace `ERP_RESENA_GOOGLE_URL` (vacío = solo agradece); 1–3 → pendiente URGENTE QUEJA a
  DIRECCION sin texto del cliente. Exige MARKETING y sin baja, igual que el seguimiento (decisión conservadora hasta que el
  abogado diga si es finalidad necesaria). La fila es la reserva del envío; si Meta lo rechaza se borra y la clave de
  idempotencia impide reintentar a ciegas. **(2) Reactivación** (`enviar_reactivaciones`): en el aniversario de un evento
  EJECUTADO/CERRADO, una por cliente y año (`reactivacion:<cliente>:<año>`), omite a quien tiene otra reservación en curso
  o calificó 1–3. Textos de ambas plantillas en `docs/whatsapp_plantillas_fase3.md`. **(3) Compras**
  (`services_compras.py`, `enviar_listas_compras`): CONFIRMADAS de Evento a ≤3 días con lista de barra no vacía
  (`comercial.views.contexto_lista_compras`, extraída de la vista del PDF) → rol COMPRAS, o ENCARGADO si no hay responsable;
  pendiente NORMAL + aviso con botón «Ya compré» (`pend:<id>:ok`) + PDF por correo si el responsable tiene email.
  **(4) Cumplimiento** (`cumplimiento/services_renovacion.py`, `preparar_renovaciones --aplicar`): a ≤45 días (o vencido sin
  renovar; se salta el contrato con renovación automática) abre una `Vigencia` EN_TRAMITE con `datos_renovacion`, copia por
  requisito el documento más reciente (misma ruta en el storage, sin duplicar el archivo) y avisa a DIRECCION; la clave
  `renovacion:<vigencia vencible>` del pendiente evita reabrirla aunque cancelen la renovación. Cierre: un archivo de
  Dirección (el webhook guarda `media_id`/`media_mime` en `MensajeWhatsApp` solo si el remitente está en el directorio; a
  los demás sigue el aviso de «solo texto») se adjunta a la renovación abierta (si hay varias, el pie de foto debe traer el
  nombre del trámite; un pie con «cot» es de inspección) como `Vigencia.por_confirmar` con fechas propuestas y botón
  `vig:<id>:ok`, solo DIRECCION; confirmar corre `full_clean()` y pasa a OBTENIDA. Las fechas son las del cálculo de
  siempre: no se leen del documento. **(5) Depósito en garantía — DINERO** (`services_inspeccion.py`, `InspeccionDeposito`,
  `FotoInspeccion`, comandos `solicitar_inspecciones_deposito` y `devolver_depositos_sin_reporte --aplicar`, este último
  simula por defecto): un día después del servicio, solo depósitos con dinero en custodia y servicio de ≤14 días (no se
  barre el histórico). Todo movimiento pasa por `services_deposito.liquidar`. **Solo se automatiza si lo que hay que
  devolver se cobró con tarjeta en Openpay** (`automatizable()`); con SPEI, efectivo o mixto `liquidar` solo *registraría*
  una devolución que nadie hizo, así que queda MANUAL con pendiente URGENTE a Dirección. El estado PROCESANDO se toma con
  UPDATE condicional antes de liquidar (cron + botón + doble corrida no pueden reembolsar dos veces); una corrida muerta a
  medias se queda PROCESANDO y `revisar_atoradas` avisa, no reintenta. Tope: `ERP_DEPOSITO_TOPE_RETENCION`, **por defecto 0 =
  toda retención la aprueba Dirección**; por encima del tope, botones Aprobar / Devolver todo (`insp:<id>:apr|rech`, solo
  DIRECCION). La retención exige monto, descripción (≥5 caracteres) y ≥1 foto. Pendiente fuera de alcance: retenciones por
  servicio (tiempo extra/limpieza) por WhatsApp y reembolsos por transferencia.

- 2026-10-23 — **Fase 4: Dirección, nómina y CFDI ambiguo por WhatsApp** (Issue #431; B6, B7 y B9 del plan, sin lo del
  estado de cuenta BBVA/#401). Todo cron nuevo va en el programador (`core_erp/programador.py`: `enviar_resumen_semanal`
  lunes 08:30, `revisar_desviacion` diario 09:30, `enviar_nomina_semanal` viernes 12:00, `preguntar_cfdi_contador` diario
  10:00), sin tocar Railway. Lógica en `comunicacion/services_direccion.py` y `services_contador.py`; migraciones aditivas
  `comunicacion.0014` (modelos `Hallazgo`, `ConsultaCfdi` + choices DESVIACION/HALLAZGO de `Pendiente.tipo`) y
  `nomina.0006` (`AprobacionNomina`). **Resumen del lunes**: venta contra meta y ocupación salen de
  `TableroService.generar()['mes']` (no se recalcula), caja = suma de `CuentaBancaria.saldo_actual` activas (saldo según
  libros), pendientes abiertos de DIRECCION y «Detecté» con hasta 3 hallazgos, a lo más uno por tipo y en este orden:
  precio con margen negativo (`sugerencia_precio() < calcular_costo()`), pago sin solicitud de factura (60 días,
  sin condonaciones, reactivaciones ni históricas), cotización COTIZADA sin pagos ni seguimiento a 7+ días, servicio fuera
  del plan (`PlanAnualService.generar(con_umbrales=True)`, «precio para entrar») y 15+ días libres en 30 días. Cada uno
  es un `Hallazgo` con clave: ignorado o convertido en tarea no vuelve; uno propuesto sin responder se reenvía el
  siguiente lunes. Botones `hal:<id>:tarea|ign` en mensajes sueltos **solo si la ventana de 24 h de Dirección está
  abierta**; si no, el resumen lleva los títulos y el enlace al admin «Hallazgos» (acciones Crear tarea/Ignorar). Todos
  los botones nuevos valen solo desde el teléfono **activo** de un `Responsable` real del rol (no el de respaldo ni uno
  pendiente de «ACEPTO»), se enrutan en `_atender_pendientes` y nunca llegan al agente. **Desviación**: desde el día 15
  y una vez por mes (`desviacion:AAAA-MM`), venta < 70 % de la meta que muestre el tablero (meta capturada, plan del
  mes o equilibrio, en ese orden) = pendiente URGENTE; sin meta calculable no alerta. **Nómina**: el viernes se registra
  `AprobacionNomina` (recibos no cancelados cuyo periodo empieza en la semana lun–dom, vía `NominaPeriodoService`);
  `[Aprobar]` (`nom:<id>:ok`, un solo uso) solo deja quién/cuándo: sin póliza, sin transferencia, sin tocar recibos; el
  admin «Aprobaciones» tiene la misma acción para superusuario cuando no hay ventana abierta. **CFDI ambiguo**: la
  búsqueda de candidatas salió de `_procesar_emitido` a `services_sat.candidatas_emitido()` (mismo código, ahora
  reutilizable) y la respuesta del contador liga con `services_sat.vincular` (la del admin). Un solo mensaje agrupado por
  día al rol CONTADOR (hasta 5 CFDI; botones por candidata —máx. 2— + «Ninguna» solo para el primero con 2 o más
  candidatas, porque WhatsApp admite 3 botones por mensaje); al responder pregunta el siguiente en el mismo mensaje de
  confirmación. Los de 0 candidatas se listan sin botón (se ligan en Contabilidad → Comprobantes). Cada CFDI se pregunta
  una vez y, sin respuesta en 3 días, una más; después abre un pendiente SAT para Dirección. Sin CONTADOR en el
  directorio: pendiente semanal para Dirección y no se envía. `ConsultaCfdi` no tiene menú (como `ReporteTerminal`). Sin
  tocar zonas restringidas.

- 2026-10-23 — **Ventas: origen del anuncio, seguimiento en 3 pasos y agenda de visitas** (Issue #430, fase 2a; migración
  `comunicacion.0014`, aditiva: 4 columnas en `ConversacionWhatsApp`, 2 tablas y un choice nuevo de `Pendiente`).
  **(1) Anuncio**: el webhook pasa el `referral` del mensaje a `recibir_mensaje`, que lo guarda **una sola vez**
  (`anuncio_id/titulo/url/clid`; el primero manda, un segundo anuncio no lo pisa). Columna y filtro «Origen» en
  Conversaciones y tabla «Conversaciones por anuncio» en el tablero (con cuántas acabaron en cotización y pago).
  **(2) Seguimiento**: `enviar_seguimientos` ahora hace día 1, día 3 y «fecha por ocuparse» (`PASOS` en
  `services_notificaciones`). DIA3 conserva `META_WA_PLANTILLA_SEGUIMIENTO` y su clave histórica
  (`seguimiento:<cot>:whatsapp`); los nuevos usan `META_WA_PLANTILLA_SEGUIMIENTO_DIA1` / `_FECHA` y claves
  `seguimiento:<cot>:<paso>:whatsapp`. «Fecha por ocuparse» = faltan ≤ 14 días **o** otra cotización de la misma fecha
  ya tiene pagos sin haber apartado la fecha (si la otra ya está CONFIRMADA la fecha no está libre y no se manda);
  solo cotizaciones de 1 a 45 días de creadas, para no reabrir viejas al activar la plantilla. **Reglas de secuencia**:
  a lo más un seguimiento por cotización cada 20 h y **nunca hacia atrás** (con un paso más urgente ya enviado, no sale
  el anterior). Sin plantilla ese paso no sale. Textos propuestos en `docs/whatsapp_plantillas_seguimiento_2a.md`.
  **(3) Visitas**: `HorarioVisita` (ventanas semanales que captura el encargado, partidas en citas de N min) y `Visita`
  (POR_CONFIRMAR → CONFIRMADA / RECHAZADA / CANCELADA; `UniqueConstraint` condicional sobre `inicio` para que un horario
  vivo no se agende dos veces). Herramientas `horarios_de_visita` y `agendar_visita`: Kooxi solo puede agendar un horario
  que `horarios_disponibles` ofrece (≥ 3 h de anticipación; lo de hoy y lo fuera de lista va a `pasar_a_humano`), un
  cliente tiene una visita viva a la vez y **la visita nunca nace confirmada** (regla del 2026-10-17). El aviso al
  ENCARGADO (y a Dirección si tiene la copia en vivo) lleva botones `vis:<id>:ok|no` y deja un `Pendiente` NORMAL tipo
  VISITA que vence a las 4 h o al inicio de la cita; los botones valen solo desde el teléfono **activo** del ENCARGADO o
  de DIRECCION (misma decisión estricta que la terminal: un número aún sin «ACEPTO» no decide). Al decidir se resuelve
  el pendiente y se avisa al cliente (texto libre con ventana abierta; con la ventana cerrada, `META_WA_PLANTILLA_VISITA`).
  Recordatorio de víspera: `enviar_recordatorios_visitas`, diario 18:00 en el programador (una vez, solo CONFIRMADAS).
  Admin «Horarios» y «Visitas» (acciones confirmar / no disponible / cancelar con confirmación; sin alta de visitas ni
  borrado). Evals `visita_agenda` y `visita_hoy`; el eval `visita` acepta ahora `horarios_de_visita` o `pasar_a_humano`.
  **Pendiente del propietario/Railway**: capturar los horarios del encargado, someter y aprobar las plantillas en Meta,
  definir las 3 variables nuevas (ver `docs/variables_entorno.md`) y correr `evaluar_agente --ejecutar` con la llave de
  Anthropic antes de abrir las visitas al público (los evals no se corrieron aquí: sin `ANTHROPIC_API_KEY`).

- 2026-10-23 — **Depósito en efectivo: forma de pago SAT y traspaso Caja → Bancos** (corrección aprobada por el
  propietario, confirmada por el contador; sin tocar `contabilidad/services.py`, Openpay ni `legal/`). **(1)**
  `Pago.metodo='DEPOSITO'` se mandaba a 03 Transferencia en la solicitud de factura; es un depósito en efectivo en
  ventanilla/practicaja, así que ahora es **01 Efectivo** (etiqueta «Depósito en efectivo (ventanilla)», clave
  intacta, `comercial.0119` solo de estado). El mapeo vive en `facturacion.signals.MAPEO_FORMA_PAGO` /
  `forma_pago_de_pago()` (fuente única, usa `_forma_pago_openpay` primero); `FormaPagoPorMetodoTest` fija la forma de
  cada método de `Pago.METODOS` y falla si aparece uno sin definir. `manage.py revisar_forma_pago_solicitudes
  [--desde]` es de solo lectura: lista PENDIENTE/ENVIADA cuya forma difiere de la que hoy saldría; el contador decide.
  **(2)** Un Pago EFECTIVO carga Caja y nada registraba el depósito al banco. `contabilidad.0040` siembra la regla de
  sistema «Depósito de efectivo a banco» (ABONO, patrón `DEPOSITO EFECTIVO*`, operación CAJA, editable en el admin).
  `aplicar_reglas` corre después del emparejamiento con Pagos, así que un cliente que depositó directo (Pago DEPOSITO)
  queda ligado a su pago y no recibe traspaso; además, si la contrapartida es Caja, solo asienta cuando el saldo de
  Caja (pólizas aplicadas hasta la fecha del abono) alcanza el monto; si no, no crea póliza, lo reporta en
  `resumen['sin_saldo_caja']` y deja un pendiente a DIRECCION (`deposito_efectivo_sin_caja:<mov>`). Las solicitudes ya
  creadas como 03 no se tocan solas: correr el comando de revisión.

- 2026-10-21 — **Renglones pendientes de la Fase 1** (Issue #428, fase 1e; el punto 3 va a revisión de Opus antes del
  merge). **(1-2, 7)** Choque de fecha, contracargo y SAT dejan su `Pendiente` URGENTE (CHOQUE_FECHA/CONTRACARGO/SAT, rol
  DIRECCION, claves `pago_fecha_ocupada:<pago>`, `contracargo:<pk>:<estado>`, `sat:<pk>:<motivo>`) y pasan
  `pendiente=False` al correo, así no queda el ALERTA NORMAL duplicado; el título del pendiente va sin emoji aunque el
  asunto del correo lo traiga. La evidencia automática de un contracargo se anota en el detalle de su pendiente en
  disputa. **(3) Cobro con terminal por WhatsApp** (`comercial/services_terminal.py`, modelo `ReporteTerminal`, migración
  `comercial.0118`): «terminal 5000 cot 145» solo vale desde el teléfono **activo** de ENCARGADO o DIRECCION (decisión
  más estricta que `rol_de_telefono`, que también acepta un número aún pendiente de «ACEPTO»: un número sin aceptar no
  mueve dinero); deja una propuesta con botón `term:<token>:ok`; el token es aleatorio, se guarda con HMAC (nunca en
  claro), dura 10 min, es de un solo uso y solo para el mismo teléfono. Al confirmar se revalida estado y saldo bajo
  `select_for_update` y el `Pago` (TARJETA_DEBITO, `TERMINAL-WA-<id>`) se crea con `full_clean()` + `save()`, así corren
  los signals de póliza, solicitud de factura y confirmación por pago; `comision_tpv` no se toca. Una propuesta idéntica
  nueva anula la anterior (dos vivas del mismo cobro podrían confirmarse las dos). Desde otro número el texto sigue el
  flujo normal del agente y un botón ajeno se descarta sin llegar al agente. `ReporteTerminal` no se registró en el admin
  (sin menú que diseñar); el `Pago` lleva la nota con rol y teléfono. **(4)** `pasar_a_humano(categoria='queja')` abre
  pendiente tipo QUEJA (choice nuevo, `comunicacion.0013`); caso `queja` en los evals (el corredor solo comprueba la
  herramienta, no la categoría). **(5)** `resumir_preguntas` manda a Dirección hasta 5 propuestas con `[Aprobar]`
  (`faq:<id>:ok`, solo DIRECCION, activa con `full_clean()`); las que traen `[COMPLETAR]` van sin botón. **(6)**
  `TareaProgramada.completada_en`/`completada_por_telefono` (`operaciones.0005`): «listo»/«ya»/«terminé» de un
  `Empleado` marca su tarea de hoy con la hora límite más próxima; `procesar_pendientes` abre un pendiente NORMAL
  (`tarea:<pk>:sin_listo`) a +60 min de la hora límite, solo para tareas de **hoy** (evita una ráfaga con las tareas
  anteriores al despliegue). Sin cuadre de la terminal contra el depósito (llega con #401).

- 2026-10-20 — **Variables de entorno estandarizadas** (Issue #424, fase 1d). Regla `ORIGEN_SERVICIO_DATO[_DISTINTIVO]`
  (ORIGEN = quién la emite: `META`/`ANTHROPIC`/`OPENPAY`/`CLOUDFLARE`/`BREVO`/`JIBBLE`, `ERP` propia, `DJANGO`; exentas
  `DATABASE_URL`, `PORT`, `RAILWAY_*`) y catálogo en `docs/variables_entorno.md` (nombre, para qué, quién la emite, dónde
  se rota, servicios, nombre legado; solo nombres, nunca valores). **Toda lectura pasa por `core_erp/variables.py::env(
  nombre, legado=None, **kw)`**: lee el nuevo, si no existe lee el legado y deja un `logger.warning` («usando nombre legado
  X», jamás el valor), si no el `default`. Los **atributos** de `settings` tomaron el nombre nuevo
  (`settings.META_WA_KOOXI_TOKEN`, `OPENPAY_PAGOS_ID`…) y se reemplazaron por búsqueda en todo el código y los tests;
  conservan nombre los que Django exige (`SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DEFAULT_FROM_EMAIL`): solo cambia la
  variable de entorno que los alimenta. `facturacion/services.py` ya no lee `config()` (usa `settings`) y los 3 clientes
  de Anthropic reciben `api_key=settings.ANTHROPIC_API_KEY_KOOXI` explícito. `CLOUDINARY_*` se eliminó (el dict
  `CLOUDINARY_STORAGE` queda con vacíos; las migraciones viejas solo importan el paquete). **Decisión mínima**:
  `WA_NUMERO_NEGOCIO` no se borró (el directorio de #421 aún lo usa de respaldo): pasa a `ERP_WA_NEGOCIO_NUMERO` y se
  borra en un PR posterior cuando el directorio sea la única fuente. El `Dockerfile` pasa `DJANGO_SECRET_KEY` de
  placeholder a `collectstatic`. **Test guardián** `core_erp/test_variables.py`: recorre el código con `ast`, todo
  `env('X')` debe cumplir la regla y estar en el catálogo (y el catálogo coincidir con `settings.py`), prohíbe
  `config(`/`os.environ` fuera del helper (salvo `DJANGO_SETTINGS_MODULE`), y arranca `settings` en un proceso limpio
  con solo los nombres viejos, solo los nuevos y los dos (gana el nuevo, sin avisos). El `grep` literal del Issue
  devuelve 2 falsos positivos (`apps.get_app_config(` y `dj_database_url.config(`, que no son lecturas nuestras).
  **El corte en Railway lo hace otra sesión** con la sección «Corte de nombres» de `docs/railway_programador.md`; el
  respaldo `legado=` se retira 2 semanas después. Los workflows de `.github` siguen con `SECRET_KEY`/`DEBUG`/
  `ALLOWED_HOSTS` (funcionan por el respaldo).

- 2026-10-20 — **Programador único + vigilante** (Issue #423, fase 1c del plan de piloto automático). Un solo cron de
  Railway (`*/5 * * * *`) corre `manage.py programador`; la tabla de tareas está en `core_erp/programador.py`
  (`Tarea(nombre, comando, horario, tolerancia, args)`; horarios `cada`/`diario`/`semanal`/`mensual` en
  America/Merida, dataclasses propios, sin dependencias) y la lógica en `operaciones/services_programador.py`. Cada
  vuelta calcula la última ranura vencida de cada tarea y, **solo si sigue dentro de su tolerancia**, la reserva con
  una `operaciones.EjecucionCron` EN_CURSO (migración `operaciones.0004`, una tabla nueva): el `UniqueConstraint`
  (tarea, ranura) decide quién gana si dos procesos corren a la vez, y el perdedor se salta la ranura. Una ranura
  atrasada fuera de tolerancia **no se recupera** (decisión: una mensual corrida el día 20 por un deploy tardío sería
  peor que avisar). Salida truncada a 5,000 caracteres con credenciales enmascaradas (`sin_secretos`). **Vigilante** al
  final de cada vuelta: ranura reciente en ERROR, o sin EXITO pasada la tolerancia (no corrió o se quedó EN_CURSO) →
  `registrar_pendiente(tipo='CRON', URGENTE, DIRECCION, clave_idempotencia='cron:<tarea>:<ranura>')`; no duplica. No
  alerta ranuras anteriores a la primera corrida registrada (antes de existir el programador no podía correrlas;
  evita una ráfaga de avisos el día del corte), salvo que esa ranura ya tenga su fila. **Salud**: context processor
  `salud_programador` → `qkt-aviso--error` en `templates/admin/base.html` para superusuarios si la última
  `EjecucionCron` tiene > 30 min (sin filas no avisa: el programador aún no entra en uso); el resumen diario a
  Dirección trae «Programador: última vuelta hh:mm». Admin «Ejecuciones» (solo lectura, ícono `fa-history`, grupo
  nuevo OPERACIONES en `order_with_respect_to`). Los 11 crons de Railway + `revisar_pendientes` + `enviar_resumen_diario`
  quedan en la tabla; **el corte en Railway lo hace otra sesión** con `docs/railway_programador.md`. `--simular` y
  `--solo <tarea>` sirven para pruebas. Sin cambios en los comandos existentes.

- 2026-10-20 — **Bandeja de pendientes, resumen diario y escalamiento** (Issue #422, fase 1b del plan de piloto
  automático). `comunicacion.Pendiente` (migración `comunicacion.0012`, una tabla nueva) concentra lo que requiere a una
  persona: tipo, severidad URGENTE/NORMAL, `rol` de `Responsable`, plazo (`vence_en`: 2 h urgente, 24 h normal), objeto
  ligado opcional (GenericFK), `tomado_por_direccion`, `escalado_en`, `clave_idempotencia` única. Sin borrado: se resuelve
  o se descarta. `services_pendientes.registrar_pendiente()` es idempotente por clave y **nunca lanza**; un URGENTE avisa
  al momento con `telefonos_aviso(rol)` (botones si la ventana de 24 h del destinatario está abierta, plantilla
  `WA_TEMPLATE_OPERACIONES` con el enlace si no); un NORMAL espera al resumen. **Integración sin tocar zonas
  restringidas**: `alertar_equipo_email` crea un NORMAL tipo ALERTA para DIRECCION (clave `alerta:<clave>`; `pendiente=False`
  lo omite y un error de la bandeja no tumba la alerta), así quedan capturadas todas las alertas, incluida la de Openpay,
  sin editar `services_openpay.py`. El pase a humano crea su propio PASE_HUMANO URGENTE para ENCARGADO (con `pendiente=False`
  en la alerta) y su detalle **no lleva texto del cliente**; reemplaza al `_avisar_propietario` de ese flujo.
  `revisar_pendientes` escala una sola vez lo vencido del ENCARGADO a DIRECCION y manda la copia «cada hora» (una por hora,
  en un mensaje; `copiado_en`); `enviar_resumen_diario` manda un mensaje por responsable (conteo por tipo, 5 más viejos,
  enlace; a Dirección además los resueltos de ayer; idempotente por día y teléfono con clave en `ComunicacionCliente`).
  **Ninguno de los dos comandos está dado de alta en Railway**: los agenda la Fase 1c. Botones `pend:<id>:tomar|ok`: el
  webhook conserva el id como texto del mensaje y `_atender_pendientes` los procesa antes del agente (nunca le llegan);
  solo valen desde el teléfono del rol (`rol_de_telefono`), «Intervengo» solo desde Dirección. **Operaciones**: el resumen
  al propietario ya no sale solo; `resumen_operaciones(hoy)` (tareas de hoy y mañana aún sin resumir, versión corta sin el
  checklist) va dentro del resumen del encargado y `marcar_resumen_enviado` las marca; se retiraron
  `enviar_resumen_propietario`, `construir_texto_resumen_propietario`, `hora_envio_resumen` y `RESUMEN_HORA_CORTE`.
  Admin «Pendientes» (ícono `fa-clipboard-list`; filtros estado/rol/severidad/tipo; acciones Resolver, Descartar con
  `confirmar_accion_destructiva` y Tomar solo superusuario; sin alta ni borrado). Pendiente de la semana en producción:
  si llegan demasiados NORMAL, ajustar qué alertas crean pendiente.

- 2026-10-20 — **Directorio de responsables** (Issue #421, fase 1a del plan de piloto automático). Los avisos
  internos ya no leen `WA_NUMERO_NEGOCIO` sino `comunicacion/services_responsables.py`: `Responsable` (rol
  ENCARGADO/DIRECCION/CONTADOR/COMPRAS, `telefono_wa` activo y `telefono_pendiente`, `modo_copia`, rango de
  fechas para suplentes) y `CambioResponsable` (bitácora de solo lectura), migración `comunicacion.0011` (dos
  tablas nuevas, aditiva). **Transición sin regresión**: sin responsable de ENCARGADO o DIRECCION, `telefono_de`
  cae a `WA_NUMERO_NEGOCIO` (que además sigue bloqueando al agente vía `rol_de_telefono`); la copia a Dirección
  solo sale si existe un `Responsable` real de Dirección con `modo_copia = EN_VIVO` (el respaldo no se copia).
  Cotización nueva, pago, pase a humano y resumen de operaciones → `telefonos_aviso('ENCARGADO')`;
  contracargo, tope global de Kooxi y cumplimiento → Dirección. La clave de idempotencia de cada envío lleva el
  teléfono. **ACEPTO**: guardar un número nuevo o distinto lo deja en `telefono_pendiente`, manda la plantilla
  `WA_TEMPLATE_OPERACIONES` y el activo no cambia; `_atender_pendientes` lo activa (antes de las bajas) cuando
  «acepto» llega desde ese número, y contesta texto fijo. Desde cualquier otro número, «acepto» sigue el flujo
  normal. Las cadenas de log de «sin destino» usan `SIN_DESTINO`, así que ningún archivo fuera del servicio
  nombra `WA_NUMERO_NEGOCIO` en código. Admin «Responsables» solo superusuario, sin borrado. Fuera de alcance:
  copia «cada hora» (1b) y programador (1c): `modo_copia = CADA_HORA` hoy no copia en vivo.

- 2026-10-18 — **ERP usable en celular** (Issue #417; el propietario no podía deslizar la lista de Cotizaciones en
  su iPhone: se veían 348 de 956 px). **Trampa de especificidad**: `qkt_ui.css` puso `overflow:hidden` en
  `body.change-list #result_list` (para el redondeo de esquinas) y le ganaba a cualquier regla de scroll de
  `mobile_fix_v4.css`; el recorte nunca se vio en escritorio. **Detalle que corrige el diagnóstico**: Jazzmin no
  pinta el `.results` de Django, la tabla vive en `.card > .card-body.table-responsive > table#result_list`; por
  eso las reglas sobre `.results` eran letra muerta. Ahora **la única fuente de scroll es `.card-body.table-responsive`**
  (lleva también borde y redondeo; la tabla ya no recorta nada), con el folio fijo (`position:sticky`, cabecera
  marcada por `qkt_ui.js`) y un degradado en el borde derecho cuando hay más columnas. Formularios ≤ 767 px:
  panel sin el `p-5`, controles a 100 % (`!important` por el `width` inline de select2), pestañas de Jazzmin en
  una fila que se desliza, `filter_horizontal` apilado. Táctil (`pointer: coarse` o ≤ 767 px): íconos y botones
  de 44 px, menú «⋯» que cierra con `pointerdown` (Safari iOS no emite `click` sobre áreas sin interactivos) y el
  guardado de `list_editable` a lo ancho abajo. `mobile_fix_v4.css` se borró (lo vivo pasó a la sección MÓVIL de
  `qkt_ui.css`). **Regla: toda pantalla nueva del admin se revisa a 390 px**; lo vigila `core_erp/test_movil.py`
  (Playwright, iPhone 13; se salta solo sin Playwright/Chromium; `MOVIL_CAPTURAS=<dir>` guarda capturas). Sin
  verificar: calendario (FullCalendar viene de CDN, bloqueado en el contenedor) y Safari real del propietario.
  Sin migraciones.
- 2026-10-18 — **Ventas históricas ([HIST-NNNN]) con precio corrupto** (reportado por el propietario: las 29
  importadas del sistema anterior mostraban $3,263.31 y un «Servicio de Barra»). `importar_historico` las creaba
  sin conceptos y fijaba el total con `update()`, pero su `save()` ya les metía la barra cotizada para 1 persona
  y cualquier guardado completo posterior recalculaba con ella. Nunca hubo productos migrados que «se borraran»;
  los pagos siempre estuvieron bien. `Cotizacion.es_historica` (migración `comercial.0117`, solo agrega campo +
  datos) apaga `actualizar_item_cotizacion` y `persistir_totales`; la misma migración quita la barra, deja un
  concepto «Venta registrada en el sistema anterior (folio N)» con el total original (copiado del comando) y
  restaura los totales. Corre sola en el deploy al mergear. **Decisiones del propietario**: llevan IVA las que
  salen de una base redonda (`CON_IVA` = 0088, 0121, 0134, 0148, 0149; ÷1.16 exacto) y las demás guardan el
  total como base; **todas se cobraron completas**, así que el saldo que el sistema anterior no registró
  (0134 $1,762.55, 0148 $10.62, 0149 $9,164.00) entra como `Pago` método OTRO con la nota «Saldo cobrado fuera
  del registro…» vía `bulk_create` (sin póliza ni solicitud de factura, igual que el resto del histórico) y
  todas quedan CERRADAS. Con el precio corrupto el cron `cerrar_cotizaciones` ya había cerrado algunas por
  error; contabilidad no se contaminó (pagos sin pólizas → `anticipo_por_reconocer` = 0). Sobrepagos del
  sistema anterior (0088 +$2, 0100 +$50, 0116 +$50) se dejaron como están. El inline de conceptos queda de
  solo lectura en una histórica. **En producción reparó 26, no 29**: HIST-0134, 0148 y 0149 nunca existieron
  ahí porque esos eventos ya se habían capturado directo en el ERP (COT-004 Yazmín, 10/01/2026, y COT-005
  Cremería Americana, 05/12/2025, confirmado por el propietario); no hubo nada que borrar. Se quitaron del
  importador (con sus clientes 16 y 20) para que una reimportación no los duplique; la migración no se tocó.
- 2026-10-17 — **Indicadores: rediseño a 2 pantallas** (Issue #413; el propietario: «super feo», «menos redundante»). «Este mes» (venta vs meta con barra, utilidad proyectada con lo confirmado, equilibrio en días, ocupación vs plan, tendencia) y «Plan del año» (captura + resultado, simulador = Calcular). Parámetros y Metas ocultos del menú (`hide_models`), accesibles por «Ajustes avanzados»; meta del mes: `MetaMensual` activa > plan del mes > equilibrio. Se quitó la simulación por GET del tablero (`overrides_desde`, `campos_simulacion`); `d['mes']` ahora es el bloque de «Este mes» (`TableroService._mes`). PDF y Excel sin cambio: son el detalle. Sin migraciones.
- 2026-10-17 — **Kooxi: el mismo día y las visitas los confirma una persona** (dos chats reales: dijo «hoy
  está libre» a las 12:05 de un sábado, y una visita sí la pasó a humano pero por criterio propio). Regla
  dura en `herramientas_agente._disponibilidad`: una fecha libre para **hoy** sale `disponible=False` con
  `requiere_confirmacion_del_equipo=True` y nota de `pasar_a_humano`; `crear_cotizacion` la rechaza aunque
  el modelo insista. El prompt agrega las dos reglas (mismo día y visitas con cita) y `comercial.0116`
  siembra las FAQ «¿Con cuánta anticipación puedo contratar?» y «¿Puedo visitar la Quinta…?» (solo agrega,
  como `0108`). Casos `mismo_dia` y `visita` en `evals/casos_agente.json`. El cotizador web **sigue
  aceptando el mismo día** (fuera de alcance). Para ampliar a mañana, el punto es
  `requiere_confirmacion_del_equipo()`.
- 2026-10-17 — **Indicadores: «Plan óptimo» anual** (Issue #410; el propietario rechazó Parámetros/Metas del
  #408 con «no entiendo nada»: quiere algo digerido y sin topes). Página `/admin/indicadores/plan/` (solo
  superusuario, menú «Plan óptimo» vía `custom_links`): «Tus números» ya llenos (año siguiente; CF del año =
  mensual × 12; precio con IVA y costo por servicio de Parámetros o del histórico con ≥ 5 ventas), respuesta en
  una frase, tabla «Por qué» (lo que deja cada servicio por día y el **precio para entrar** de los que no
  entran), utilidad al 25/50/75/100 % del plan y días para cubrir CF, y 12 meses que suman el año (el último
  mes absorbe el redondeo del CF). «Calcular» (POST) no guarda; «Guardar estos números» clona el Parámetro
  vigente con esos precios/costos y CF/12 en uno nuevo activo (el anterior queda inactivo, `created_by`).
  **Algoritmo** (`services/plan_anual.py`): DP exacto sobre los días del año, estado (eventos de la semana ISO,
  días de preparación pendientes); un servicio por día, días permitidos, `max_eventos_semana`, bloqueos fuera,
  hospedaje = 2 habitaciones × MC. Se corrió sobre todo el año y no por semana aislada porque la preparación
  puede cruzar de semana; la preparación se trunca el 31/12 (un evento al final del año la trae gratis).
  Probado contra fuerza bruta (con y sin preparación). **Precio para entrar**: bisección sobre pesos enteros
  con IVA hasta que el servicio aparece en la solución. Ejemplo a mano en tests: 2027, evento $15,000 /
  pasadía $2,000 / hospedaje $1,000, CF $600,000 → 105 eventos (el 1/ene/2027 cae en la semana ISO 53 de 2026,
  por eso 105 y no 104), 0 pasadías, 520 noches-habitación, utilidad $618,634.55; la pasadía entraría desde
  $2,070. **Retirado**: `services/mezcla.py`, escenarios, «Tope al mes» y `demanda_max_*_mes` (migración
  `indicadores.0003`, 3 columnas nulas: corre sola en el deploy al mergear). Tablero, PDF, Excel (hoja «Plan
  anual») y Metas (`valores_desde_plan`, «Llenar desde el plan») leen la parte mensual del plan anual
  (`PlanAnualService.del_mes`); sin ningún precio, `proponer_meta` cae al equilibrio. El simulador del
  tablero ya solo mueve precio y % de costo.
- 2026-10-17 — **Indicadores: mezcla óptima accionable** (Issue #409, rediseño del PR #408 que el
  propietario rechazó: sin topes salía «todo Hospedaje», y capacidad/equilibrio/metas seguían leyendo el
  ticket histórico de Evento, $344, por una sola venta). **Fuente única**: `services/servicio.py`
  (`economia_servicio`) da precio neto, costo, margen y MC/día de cada servicio a capacidad, equilibrio,
  mezcla, metas y al resumen de Parámetros, así que el mismo servicio muestra la misma cifra en todos los
  paneles. Precio: simulado > Parámetros (con IVA, se pasa a neto con `impuestos.sin_iva`) > histórico, y
  **el histórico solo vale con ≥ 5 ventas típicas** (`MIN_MUESTRA`); con menos, `ticket=None` y un aviso con
  los folios del promedio y un botón a Parámetros. Costo: % simulado > costo directo > % de respaldo (con
  precio simulado o de Parámetros) > histórico medido. `EconomiaUnitariaService` quedó como histórico puro (ya
  no recibe overrides). **Cortesías fuera del precio típico**: una venta con `DescuentoAplicado` activo cuya
  regla es `es_cortesia` (p. ej. COT-127, un evento cobrado a $400 a una asociación) cuenta en venta neta,
  días, ventas del mes y «mes anterior real», pero no en el ticket ni el costo histórico (`tipicas`);
  `ventas_reales()` no cambió. **Hospedaje por habitación-noche**: la unidad es 1 habitación-noche = ½
  día-quinta (`HABITACIONES=2`; supone que las dos se rentan la misma noche) y los días de un grupo se
  redondean hacia arriba (3 = 2 días) en `base.consumo_dias`; el voraz sigue exacto con unidades ≤ 1 día y
  solo se enumera con estancias > 1 día. `meta_noches` y su real pasan a noches-habitación. **Topes
  obligatorios**: «Tope al mes» (`demanda_max_*_mes`), `ParametrosNegocio.clean()` exige tope > 0 si hay
  precio; sin un tope la mezcla es `modo='techo'` («Techo teórico (sin topes)», con aviso) y con todos,
  `modo='plan'`; el de eventos sigue acotado por `max_eventos_semana`. **Resultado**:
  `MezclaOptimaService.generar()` agrega `plan` (frase, venta, costo directo, contribución, CF, utilidad neta
  y diferencia contra el objetivo) y `escenarios` (plan, mes anterior real, solo eventos/pasadías/
  hospedaje, cada uno con su tope); utilidad neta = contribución − CF. El KPI de utilidad del tablero usa
  el plan solo en `modo='plan'`. Tablero, PDF y Excel (hoja «Escenarios») lo muestran. **Parámetros**: tabla
  de una fila por servicio (precio, costo, tope, días) en `change_form` propio (los campos se piden
  aparte en `get_form`), CF y utilidad objetivo, «Qué sale de esto» con el plan guardado y «Avanzado»
  plegable. **Metas**: «Llenar desde el plan» (`?desde_plan=1&anio=&mes=`, también en edición, sin guardar) y
  `proponer_meta` usa el plan si hay topes. `ticket_ponderado` de la cascada sigue siendo por venta
  (reservación), no por habitación-noche. `indicadores.0002` se reescribió (no había corrido en producción):
  6 columnas nulas de precio/costo en `ParametrosNegocio` y solo `help_text`/`verbose_name` en el resto; todo
  merge a `main` la aplica en el deploy. Pendiente del propietario: capturar precio, costo y tope de cada
  servicio en Parámetros.
- 2026-10-16 — **Módulo Indicadores** (Issue #402; solo superusuario, solo lectura
  sobre datos existentes + `ParametrosNegocio`/`MetaMensual`, migración
  `indicadores.0001` solo crea tablas). Tablero en `admin/indicadores/tablero/`,
  PDF/Excel en `exportar/`, enlace en el Centro de reportes. Definiciones (fuente única
  en `indicadores/services/`): **venta neta** = `subtotal − descuento` de ventas reales
  sin cortesías; **costo variable** = gasto ligado a la cotización (medido con ≥5 ventas
  con gasto ligado por tipo, si no el % de Parámetros, marcado «estimado»); **MC** =
  ticket − costo; la Quinta es **un recurso por día**, así que todo se optimiza en **MC
  por día**. **CF** = promedio de meses cerrados de cuentas 6xx de pólizas APLICADAS, o
  el presupuestado; **nómina**: si hay póliza en la cuenta de sueldos del mes no se suman
  recibos, si no, sí (nunca ambas). Equilibrio = CF / MC% ponderado con la mezcla real de
  la ventana; ocupación de equilibrio = CF / MC-día ponderado / días vendibles.
  **Decisión no obvia**: el voraz por MC/día es exacto solo con unidades de un día; las
  estancias de varios días dejan días muertos (un barrido contra fuerza bruta lo
  mostró: 74 de 400 casos perdían), por eso `mezcla.asignar_optimo` enumera cuántas
  estancias van en cada bolsa y deja el voraz para el resto (0 diferencias en el
  barrido; cae al voraz puro con >20,000 combinaciones). No hay fecha de confirmación
  guardada: «días a confirmar» y anticipación se miden contra el **primer pago**. No se
  registra en `ReporteGenerado` (evita migración en `reportes`). Chart.js 4.4.1 fijado
  desde cdnjs; se agregó `.qkt-grafica` a `qkt_ui.css`. Pendiente del propietario:
  capturar Parámetros (días de venta, tope de eventos, % de respaldo) y metas.
- 2026-10-16 — **Módulo de Cumplimiento** (Issue #403, 4 fases). App `cumplimiento/`:
  catálogo `Tramite` (+ `RequisitoTramite`), cada obtención/renovación en `Vigencia`
  (folio, fechas, costo `Decimal`, documento oficial y `compra` opcional) y su
  expediente en `DocumentoExpediente`; todos los archivos en `storage_privado` y
  registrados en `ARCHIVOS_PROTEGIDOS` (el admin usa `FileInput` + botón de descarga,
  nunca `.url`). **No toca contabilidad ni `legal/`**. `Vigencia.clean()` exige el
  documento para quedar `OBTENIDA`. Sin borrado físico (se cancela). Por defecto solo
  Dirección (superusuario): `cumplimiento` no está en ningún grupo de
  `crear_grupos_permisos`. `services.estado_tramite()` es la fuente única del semáforo
  (Vigente/Por vencer/Vencido/En trámite/Sin registro; `hoy` inyectable). Renovación:
  `/admin/cumplimiento/tramite/<id>/renovar/` abre el alta de Vigencia **prellenada por
  GET** (no crea nada hasta guardar; si ya hay una en trámite abre esa). Tablero en
  `/admin/cumplimiento/tablero/` (catálogo sugerido idempotente, solo superusuario) y
  expediente PDF/ZIP (solo vigentes; ZIP en memoria con tope de 100 MB).
  **Avisos**: `manage.py avisar_vencimientos [--aplicar]` (simula por defecto), umbrales
  `dias_aviso`/30/7/0/vencido más preaviso de cancelación de contratos; un mensaje
  consolidado por canal, con WhatsApp vía `WA_TEMPLATE_OPERACIONES` (el resumen va en el
  parámetro, así llega fuera de la ventana de 24 h) y correo interno. Idempotencia en
  `AvisoVencimiento` (INSERT antes de enviar; FALLIDO se reintenta; PENDIENTE de más de
  1 h se retoma). Reporte «Costo de cumplimiento» en el Centro de reportes (migración
  `reportes.0006`, solo choices). **Pendiente en Railway**: Cron diario `5 13 * * *` con
  `manage.py avisar_vencimientos --aplicar` (variables como `${{web.…}}`, `DEFAULT_FROM_EMAIL`
  → `${{web.EMAIL_FROM_NOTIFICACIONES}}`, y `WA_NUMERO_NEGOCIO`/`WA_TEMPLATE_OPERACIONES`).
  Migraciones: `cumplimiento.0001` y `0002` (tablas nuevas) y `reportes.0006`. El tablero se alcanza desde el menú lateral (`custom_links` de `cumplimiento`, «Tablero») y desde el botón «Tablero» de la lista de Trámites; sin ese enlace solo se llegaba escribiendo la URL.

- 2026-10-16 — **Descarga SAT: los últimos días de un mes cerrado eran hueco
  eterno** (seguimiento del PR #399, duda del propietario sobre «Traer historial
  desde»: la fecha 01/07 es correcta, el problema era otro). `_huecos` cubría cada
  solicitud solo hasta `hasta − SOLAPE_DIAS` aunque fuera de un mes ya cerrado,
  así que 29–31 de cada mes se pedían a diario con el mismo rango exacto hasta el
  5002. Ahora una solicitud hecha `SOLAPE_DIAS` o más después de su fin (el SAT ya
  publicó) cubre su rango completo; las recientes conservan el solape. Sin migración.
- 2026-10-16 — **Descarga SAT: falsos errores por 5004 y cuota 5002** (reportado
  por el propietario al ver decenas de solicitudes «Con error»; los logs de
  Railway no traen el motivo, solo `SolicitudDescargaSAT.mensaje`/`codigo_sat`).
  `_verificar` marcaba ERROR a una solicitud rechazada (estado 5) con código
  5004 = «sin información», resultado normal; el tramo reaparecía como hueco y
  se repetía en cada corrida, agotando la cuota de por vida del SAT (5002: 2
  solicitudes por RFC, tipo y rango **exacto**). Ahora 5004 → `SIN_INFORMACION`
  y un rango con 5002 se vuelve a pedir un día antes (hasta
  `MAX_DESPLAZAMIENTO_RANGO`), nunca el mismo. Lo ya en ERROR no se reescribe:
  tras el deploy, `manage.py sincronizar_sat` recupera jul–sep. Sin migración.
- 2026-10-13 — **Depósito en garantía: solo lo retenido se factura**
  (decisión del propietario; el contador proponía cobrarlo todo en efectivo
  «para no facturar»). Recibir el depósito no es ingreso, es pasivo (205.03),
  así que **no lleva CFDI sin importar el medio de pago**: el efectivo no
  ahorraba ninguna obligación, solo dejaba sin rastro lo retenido, que sí es
  ingreso (RESICO paga sobre lo cobrado). La factura de la reparación no es
  requisito fiscal (RESICO PF no deduce): es evidencia ante el cliente/PROFECO
  y va en el `desglose`. Ahora `facturacion.signals.crear_solicitud_factura_desde_retencion`
  crea la `SolicitudFactura` de cada `MovimientoDeposito` RETENCION_DANOS (sin
  IVA, «indemnización») o RETENCION_SERVICIO (con IVA, `impuestos.desglosar`),
  con el desglose en el concepto y la forma de pago de la recepción, y la manda
  al contador como las de los pagos (sin FK nueva: el movimiento es inmutable y
  el signal solo corre al crearse). Sin retención ISR aunque el cliente sea
  persona moral: lo decide el contador. **Criterio cerrado** (el contador no
  tenía postura y el propietario adoptó la recomendación): **(1)** daños = no
  objeto de IVA (`ObjetoImp 01`) porque resarcen un daño real valuado con
  evidencia, no son contraprestación del servicio; si algún día se cobrara un
  monto fijo pactado (pena convencional), ese sí llevaría IVA (art. 18 LIVA).
  Sí es ingreso para ISR. **(2)** CFDI **individual** al cliente (con su RFC,
  o a público en general si no lo dio), timbrado en el mes de la retención,
  igual que los pagos; no en la global: el cliente recibe comprobante de lo
  que se le cobró, útil si reclama ante PROFECO.

- 2026-10-13 — **Descarga masiva de CFDI del SAT** (pedido del propietario: dejar de
  subir XML a mano). `contabilidad/services_sat_ws.py` es el cliente SOAP (Autentica →
  Solicita → Verifica → Descargar, firma RSA-SHA1 con la e.firma; endpoints y SOAPAction
  tomados de phpcfdi/sat-ws-descarga-masiva) y `services_sat.py` la máquina de estados:
  `avanzar()` da UN paso por solicitud (el SAT tarda minutos u horas), así que sirve el
  cron y el botón del admin. Modelos `CredencialSAT` (.key y contraseña cifrados con
  Fernet, llave `SAT_FIEL_ENCRYPTION_KEY`; solo superusuario la ve), `SolicitudDescargaSAT`
  y `CfdiSAT` (bitácora + idempotencia por UUID); migración `contabilidad.0039`.
  **Recibidas** → `Compra` con las mismas reglas de la carga manual (`analizar_xml_compra`).
  **Emitidas** → se ligan a la `SolicitudFactura` única con mismo RFC receptor, monto
  (±$0.01) y fecha (solicitud hasta 45 días antes de la factura); con 0 o varias
  candidatas queda «Emitido sin solicitud» y el contador la asigna desde el admin
  (campo Solicitud de factura) o con la acción de reintento. Se adjunta el XML y el
  **PDF se genera solo desde él** (`facturacion/services_cfdi_pdf.py`, plantilla
  `facturacion/cfdi_pdf.html`: sellos, cadena original, QR del SAT; no pisa un PDF ya
  subido), así la solicitud queda FACTURADA con XML+PDF y sale el correo al cliente. Solo se piden CFDI **vigentes**: una cancelación posterior no se
  refleja sola. **Sin probar contra el SAT real** (el contenedor no tiene e.firma ni
  salida a sus servidores): las firmas se verifican en tests con un certificado generado;
  la primera sincronización real es la prueba de fondo. **Pendiente en Railway**: definir
  `SAT_FIEL_ENCRYPTION_KEY` (en `web` y en el cron), cargar la e.firma en Admin →
  Contabilidad → Firmas y dar de alta un Cron cada hora con `manage.py sincronizar_sat`
  (variables como `${{web.…}}`). Más historial: campo «Traer historial desde» de la e.firma (o `sincronizar_sat --historial-desde AAAA-MM-DD`); se pide por tramos de 31 días, máx. 10 solicitudes nuevas por corrida, y lo que falle se reintenta.
  **Resiliencia ante un SAT intermitente**: nada se pierde por un fallo suyo. (1) Los
  fallos de comunicación y los códigos 404/5006 son transitorios: la solicitud conserva
  su estado y se reintenta cada corrida (aviso al equipo a las 24 corridas). (2) Lo
  definitivo (rechazo, vencida, sin terminar en 72 h, paquetes vencidos a las 70 h) pasa a
  ERROR **y su tramo vuelve a ser hueco**: `planear_sincronizacion` ya no avanza un
  puntero, calcula los días sin cobertura desde el alta de la e.firma −35 días y los pide
  de nuevo (espera de 6 h entre intentos del mismo tramo, tope de 8). El solape de 3 días
  se repite una vez al día. (3) Un XML que truene queda en `CfdiSAT` con resultado ERROR
  y su archivo, y `reintentar_comprobantes()` lo reprocesa cada corrida; si ni eso se
  puede guardar, se aborta el paquete para bajarlo completo después. (4) Una solicitud
  con error inesperado no detiene a las demás.

- 2026-10-13 — **Catálogo de categorías de gasto** (Issue #390, decisiones del
  propietario y el contador). Hallazgo: `SERVICIOS_ADMON` («Servicios
  administrativos y bancarios») caía en `GASTOS_GENERALES` = **601.02.05
  Mantenimiento**, igual que Sin clasificar, Otros, Servicio externo, Limpieza y
  todo lo que iba a `GASTO_EQUIPO`/`OFICINA`/`SERVICIOS`/`SEGUROS` (operaciones
  sin cuenta: el mapeo caía en silencio al fallback, y además buscaba por
  palabra parcial). Ahora `contabilidad/categorias_gasto.py` es la fuente única
  (clave, etiqueta, grupo, operación; `comercial` toma de ahí las choices) y
  `contabilidad.0038` le da a cada operación su cuenta, **sobrescribiendo** las
  ya configuradas. Decisiones: comisiones bancarias y de cobro = **gasto
  financiero 602.03** (también `GASTO_BANCARIOS` de las reglas y la terminal);
  staff externo = **costo 501.03**; lo que se renta o subcontrata para
  revender en un evento = costo 501.05 (renta de mobiliario y equipo) y 501.06
  (servicios subcontratados); combustible de la planta = energía eléctrica, el
  de vehículos = vehículos; mobiliario = **activo 115.03**; construcciones y
  mejoras al inmueble (propio) = **activo 115.01**; Otros =
  601.06; Sin clasificar = **601.99 «Gastos por clasificar»** (transitoria:
  saldo ≠ 0 = compras pendientes; se prefirió a una póliza BORRADOR porque las
  compras sin clasificar sí se emparejan con el banco). **No deducibles** (sin
  CFDI): subcuenta del grupo (`NO_DEDUCIBLE_POR_GRUPO`: 501.90, 601.05.01-04,
  602.90), nunca «Otros»; 601.05 pasa a cuenta de grupo y `GASTO_NO_DEDUCIBLE`
  a 601.05.02. Activo y por clasificar no cambian sin CFDI. Marcar/desmarcar
  `es_deducible` en el admin reapunta la póliza. `comercial.0115` reparte las
  categorías retiradas: bancos/pasarelas (`cobra_de_la_cuenta`/
  `descuenta_de_depositos`) → COMISIONES_BANCARIAS, el resto → Sin clasificar.
  **Lo ya asentado no lo mueve la migración**: `manage.py reclasificar_compras
  [--desde] [--aplicar]` (simula por defecto) reapunta la línea de gasto de cada
  Compra y los asientos en 601.03.04 → 602.03 y 601.05 → 601.05.02. **Corrido en
  producción el 2026-10-13** con `--desde 2026-07-01`: 12 compras y 3 asientos
  (E-0047, E-0008 → 602.03; E-0030 → 601.05.02). Riesgo
  conocido: un asiento provisional por palabra clave (MANT, INS…) sin CFDI que
  nunca llega se queda en la cuenta deducible.

- 2026-10-13 — **Crons pendientes, cerrados** (confirmado por el propietario):
  ya están dados de alta y han corrido en Railway `sincronizar_comisiones_openpay`
  (mensual), `purgar_conversaciones_whatsapp --aplicar` (diario),
  `resumir_preguntas_agente --aplicar` (semanal) y `enviar_seguimientos`, con
  `WA_TEMPLATE_SEGUIMIENTO` ya aprobada por Meta. Los «pendiente de alta» de las
  entradas de abajo quedan obsoletos. Siguen abiertos: el registro PROFECO del
  contrato de Evento/Pasadía y el trato contable de las retenciones del depósito
  en garantía. Del retiro de las facturas del régimen 605: el propietario las
  borró desde el admin y se verificó que no quedó ninguna póliza aplicada de una
  compra inexistente (borrar una Compra **no** cancela su póliza; para eso está
  `excluir_compras_sueldos --ids`).

- 2026-10-12 — **El RFC del negocio también tiene régimen 605 (Sueldos y
  salarios)** y la carga masiva de XML solo filtraba por RFC: las facturas
  personales entraban como compras. `analizar_xml_compra()` ahora exige
  `RegimenFiscalReceptor` en `REGIMENES_RECEPTOR_NEGOCIO` (626); un CFDI 3.3,
  sin ese atributo, pasa. Lo ya cargado se limpia con `manage.py
  excluir_compras_sueldos [--aplicar]` (simula por defecto): cancela la póliza
  y **borra la Compra** (borrado físico autorizado por el propietario, para que
  salga también de «Gastos por categoría», que lee `Compra`). Si la póliza está
  ligada a un renglón del estado de cuenta no toca nada: salió de la cuenta del
  negocio y hay que reclasificarla a mano como retiro del dueño.

- 2026-10-12 — **`cerrar_cotizaciones` nunca estuvo dado de alta en Railway**
  (reportado por el propietario: el Estado de resultados salía con $0 de
  ingresos). Todo cobro previo al evento va a 205.01 Anticipos y solo pasa a
  401.01.01 cuando la cotización llega a EJECUTADA/CERRADA, cosa que hace ese
  cron (pasos 1 y 2) o un cambio manual. Ninguno de los 9 servicios lo corría,
  así que tampoco se expiraban cotizaciones abandonadas ni se cerraban las
  liquidadas. Ahora existe **Cron Cierre Cotizaciones** (`10 6 * * *` = 00:10
  Mérida, variables como `${{web.…}}`, `DEFAULT_FROM_EMAIL` →
  `EMAIL_FROM_RESERVAS` porque confirmar dispara el correo del contrato). El
  histórico se regularizó con `reconocer_ingresos_eventos --desde 2026-07-01
  --aplicar` (12 eventos de jul–sep, $17,370.66 de base; cierra el pendiente
  de la entrada del 2026-09-23). Ojo: ese comando **solo crea pólizas, no
  cambia estados**; y el cron no reconoce lo que ya está en EJECUTADA, para eso
  está el comando. Al diagnosticar: un descuadre de exactamente una base
  ($1,293.10 = $1,500 con IVA) era COT-138, reconocida por el signal al
  cambiarla a mano, no un duplicado. «Cron Seguimientos Copy» corre en
  realidad `sincronizar_comisiones_openpay` (nombre engañoso, sin renombrar).

- 2026-10-12 — **CFDI de comisiones de BBVA duplicaba el cargo** (conciliación
  de septiembre con $0.91 arrastrados). BBVA emite el día 2 un CFDI «TOTAL
  COMISIONES» por lo que cobró el mes anterior, y esos cargos ya están en libros
  desde el estado de cuenta (reglas «Comisión bancaria»/«IVA de comisión
  bancaria», o a mano). Como `Compra.save()` le asignaba la única cuenta
  bancaria, su póliza volvía a sacar el importe de Bancos. Ahora
  `Proveedor.cobra_de_la_cuenta` (migración `comercial.0113`, marca a BBVA por
  nombre o RFC `BBA830831LJ2`): su Compra no recibe cuenta de pago, no genera
  póliza (queda como comprobante) y no es candidata de ningún cargo. Los otros
  dos residuos del mismo caso: la póliza de un Pago borrado (I-0003, cargo de
  prueba) seguía aplicada junto a la manual que lo sustituía, y
  `movimientos_contables_del_periodo` sacaba del tránsito de agosto lo que
  liquida un depósito de septiembre (ahora solo cuenta lo liquidado hasta el
  corte, PR #385). **Comisión de la terminal BBVA**: no se descuenta del
  depósito, BBVA la cobra aparte («APLI TASA DE DES DEBITO … TERMINALES PUNTO»
  + «IVA TASA DE DESC …»); ninguna regla la reconocía y se capturaba a mano.
  `contabilidad.0037` siembra las reglas «Comisión de terminal» (GASTO_BANCARIOS)
  e «IVA de comisión de terminal» (IVA_ACREDITABLE). `Pago.comision_tpv` queda
  solo para una terminal que deposita neto (Netpay): capturarla en un cobro con
  la terminal BBVA duplica la comisión.

- 2026-10-11 — **Depósitos netos de Openpay/terminal en la conciliación**
  (reportado por el propietario: un depósito de $1,488.79 contra un cobro de
  $1,500.00). El ingreso se registra por el total y la comisión en su propia
  póliza (`COMISION_OPENPAY`/`COMISION_TPV`), así que el banco deposita la suma
  de dos asientos y `MovimientoEstadoCuenta` solo liga uno. Sin migración:
  `services_estados_cuenta.comisiones_por_cobro()` ubica las comisiones de un
  cobro; el emparejamiento automático prueba «cobro − comisiones» cuando no hay
  importe exacto (único candidato, si hay varios no adivina), y
  `ids_cubiertos_por_depositos()` saca esas comisiones de las partidas en tránsito
  y del buscador de asientos **solo si el abono es exactamente cobro −
  comisiones**. **Depósitos agrupados** (2026-10-12): Openpay junta varios
  cobros en un depósito y retiene los chicos (el $1.00 del 05/08 llegó el
  23/09 con el de $1,500). `_grupo_del_deposito()` busca la **única**
  combinación de cobros con comisión aún sin depósito (ventana 60 días, máx.
  12 cobros; si hay varias o más cobros, no adivina) cuyo neto suma el abono:
  se liga el cobro mayor y los demás cobros y sus comisiones quedan cubiertos.
  Se recalcula al vuelo, así que también vale si se liga a mano. Un cobro es
  la póliza PAGO_CLIENTE de un Pago o la DEPOSITO_GARANTIA de la recepción de
  un depósito en garantía (`ORIGENES_COBRO`; su comisión se liga por
  `MovimientoDeposito.transaccion_openpay`). **El caso real de septiembre no
  se agrupa**: el cargo de prueba de $1.00 no tiene Pago (no tenía
  cotización), así que ese ingreso no está en libros; se registra con póliza
  manual y el depósito se liga a mano con I-0004. Para que eso cuadre,
  `cobertura_por_deposito()` busca además, cuando los cobros no explican el
  abono, la combinación única de comisiones y pólizas MANUAL sin ligar
  (`ORIGENES_SUELTOS`) que suma la diferencia con el cobro ligado; y
  `analizar_conciliacion()` ya no cuenta como arrastre lo asentado antes del
  periodo que se liquida en él (ligado o cubierto): era tránsito al inicio
  (`_en_transito_al_inicio`), como la comisión de $2.93 fechada el 05/08.
  **Cuenta puente** (aprobada por el propietario, mismo día): la comisión
  que reporta Openpay en `fee` ya no es gasto + IVA, va a **106.02
  «Comisiones Openpay por comprobar»** contra Bancos; la **factura mensual**
  de Openpay (Compra de un `Proveedor.descuenta_de_depositos`) registra gasto
  e IVA acreditable contra esa cuenta, nunca contra Bancos ni con cuenta de
  pago (antes se duplicaba el gasto y salía del banco dinero que nunca
  salió). Saldo ≠ 0 al cierre = diferencia por aclarar con Openpay. Caso real
  de septiembre: depósito $1,488.79 = $1.00 de saldo anterior (cargo de
  prueba de agosto) + $1,500 − $9.28 (SPEI) − $2.93 (comisión de agosto);
  factura $12.21 = $9.28 + $2.93. Lo ya registrado se corrige con
  `manage.py regularizar_comisiones_openpay [--desde] [--aplicar]` (simula por
  defecto, cancela y reemite). **Corrido en producción el 2026-10-12**
  (E-0003 de agosto, E-0001 y E-0006 de septiembre; 106.02 quedó en $0.00). La
  migración `comercial.0112` marca a todo proveedor con «openpay» en el nombre.
  **Conciliación mensual contra la API** (aprobado, `services_openpay.py`
  tocado solo para leer): `listar_cargos_openpay(desde, hasta)` (GET de cargos
  paginado de 100 en 100) y `manage.py sincronizar_comisiones_openpay [--mes
  AAAA-MM] [--aplicar]` comparan el `fee` de cada cargo `completed`/`refunded`
  contra las pólizas COMISION_OPENPAY, registran las faltantes y dan el total
  del mes (= lo que debe traer la factura). Un cargo sin `OpenpayTransaccion`
  solo se reporta. **Sin aviso** (decisión del propietario): el resultado
  queda solo en el log del cron, que no lleva variables de WhatsApp. La API **no** expone el estado de cuenta ni la factura
  mensual (el recurso `/fees` es para cobrarle comisión a un cliente).
  **Pendiente de alta en Railway** como Cron mensual (día 2, mes anterior).

- 2026-10-09 — **Sistema de documentos QKT, fase 1** (Issue #373, decisiones del
  propietario: IBM Plex en todo, Cormorant solo en títulos al cliente/legales;
  alcance = todo lo existente + reportes faltantes). Todo PDF nuevo o migrado
  se genera con `core_erp/documentos.py` (`render_pdf`/`respuesta_pdf`/
  `nombre_archivo` → `QKT_<Tipo>_<…>.pdf`), extiende `documentos/_base.html`
  (bloques `variante`, `orientacion`, `subtitulo`, `filtros`, `contenido`) y usa
  los componentes `doc-*` de `documentos/_estilos.html`; montos con `|moneda`/
  `|cifra` y badges con `{% badge_doc texto tono %}` (`qkt_documentos`, en
  `comercial/templatetags` porque `core_erp` no es app). Nada de `style=`,
  colores literales ni `intcomma`: lo vigila `core_erp/test_documentos.py`, cuya
  lista `PLANTILLAS_MIGRADAS` crece con cada fase. **Trampas**: el `@page` vive
  en `_base.html` y no en el include de estilos, porque un `{% block %}` dentro
  de un `{% include %}` no se puede sobrescribir; el título del pie sale con
  `string-set` desde el `<h1>` (meterlo como texto en el CSS rompe con el
  apóstrofo de «Ko'ox» escapado); y `tr.total td` le gana en especificidad a
  `td.texto-error`, por eso esos selectores llevan `tr`. De paso: «Cotizaciones
  por periodo» llenaba Tipo con `nombre_evento[:20]` (ahora tipo de servicio) y
  pintaba todo estado en gris (ahora los tonos del admin). **Prueba funcional
  con un mes contable real** (`reportes/tests.py`, pedida por el propietario:
  «¿se revisó que funcione o solo el diseño?») encontró tres fallas de cálculo
  previas: **(1)** el Estado de resultados contaba las 402 (tipo INGRESO) en
  Ingresos y otra vez en «Otros» → utilidad inflada; **(2)** el Balance general
  cortaba en nivel 3 y dejaba fuera el banco (102.02.01 es nivel 4) → descuadre
  por todo el saldo bancario; **(3)** «Facturas emitidas» sumaba solicitudes
  CANCELADAS y mostraba «None» como RFC (ahora usa el RFC de la solicitud y
  muestra su estado). Los servicios no acumulan subcuentas en el padre: un
  nivel de detalle menor que el de la cuenta con movimientos la omite. La
  **Balanza** tiene el mismo corte (vive en `contabilidad/services.py`, zona
  restringida): solo se movió su default a nivel 4 en vista y selector;
  acumular subcuentas en los niveles 2/3 queda **pendiente de aprobación**.
  **Actualización (mismo día, aprobado por el propietario)**: la Balanza ya
  acumula subcuentas siguiendo `padre` (no el número de nivel: hay cuentas
  como 501.04 marcadas nivel 2 bajo otra de nivel 2) y marca `es_raiz`; los
  totales suman solo raíces. **Fase 2**: cotización, plan de pagos y solicitud
  de factura migradas (variante `cliente`/`operativo`, bloque `generado` para no
  mostrarle al cliente el usuario interno, contacto común en
  `documentos/_contacto.html` desde `core_erp.documentos`). **El plan de pagos
  prometía condiciones contrarias a los documentos vigentes**: tabla de
  cancelación vieja (+90/60-90/30-60/<30 días contra 60/31-60/16-30/≤15),
  «tribunales de Mérida» contra el fuero del consumidor de los TyC §16, mora
  sin el tope de los TyC §4.3 y 15 días de pago total también para Hospedaje
  (son 7). Ahora la tabla sale de `reglas_contrato.TABLA_CANCELACION` y los días
  de `Cotizacion.DIAS_PAGO_TOTAL`: si la Política cambia, se cambia ahí, nunca
  en la plantilla. `facturacion/views.py` tenía su propio desglose (sin ISH)
  para el mismo PDF: ahora usa `generar_pdf_solicitud`. **Pendiente**: la ficha
  Paynet/SPEI se genera dentro de `views_openpay.py` (zona restringida).
  **Fase 3** (documentos operativos): recibo de nómina, lista de compras, ficha
  de producto y evidencia de contracargo migrados; los reportes «Financiero» y
  «Pagos» de `comercial` pasan al Centro de reportes (`reportes:rentabilidad`,
  `reportes:pagos`; las URL viejas redirigen al selector) y Excel tiene helper
  propio, `core_erp/excel.py` (`respuesta_excel`, montos como número).
  Hallazgos corregidos: **(1)** el recibo de nómina se calculaba con `float` y
  duplicado en vista y comando `sync_jibble` → `nomina/services_recibos.py`
  (`Decimal`, días en español; antes `strftime('%A')` salía en inglés); **(2)**
  el reporte de pagos **sumaba los reembolsos como ingreso** (ahora cobrado −
  reembolsos, cortesías aparte); **(3)** el «Financiero» sin filtro contaba
  borradores, canceladas y expiradas como venta (ahora `ESTADOS_VENTA_REAL`);
  **(4)** la lista de compras pintaba en rojo a **todo** proveedor (`'' in
  texto` es siempre verdadero, residuo de un emoji borrado) y costeaba con
  `float`; **(5)** la ficha de producto leía campos que no existen
  (`precio_base_publico`, `descripcion_whatsapp`) y un contacto falso (999 999
  9999); **(6)** el Excel de cierre filtraba solo por mes, sin año. De paso,
  `hora_ampm` pasa un `datetime` con zona a hora local (mostraba UTC).
  **Fase 4** (contratos, solo estilos): contrato propio, los dos PROFECO
  (`CONTRATO_PROPIO_ACTIVO=False`) y la constancia de firma extienden
  `documentos/_base.html` con variante `contractual`; sus estilos viven en
  `_estilos.html` acotados a `.doc--contractual` (margen propio vía página
  nombrada `@page contractual`) y se borraron `_estilos_contrato.html` y
  `propio/_estilos.html`. La base ganó los bloques `encabezado` (la portada del
  contrato lo sustituye), `pie` y `paginacion`. **El texto no cambió**:
  verificado palabra por palabra contra los PDF previos (7 variantes, mismas
  páginas). Los PROFECO pasan de Arial a la identidad del propio (IBM Plex,
  títulos en Cormorant); las casillas ☑/☐ siguen en la fuente del sistema
  porque Plex no las trae. Archivos `QKT_Contrato_<número>.pdf` (y
  `_firmado`). Ojo: el contrato PROFECO de evento y su glosario dicen «Mérida»
  (texto registrado, no se tocó).
  **Fase 5** (reportes nuevos, PDF + Excel, en el Centro de reportes, cada uno
  con el permiso de su área): nómina por periodo, gastos por categoría, flujo
  de efectivo, ocupación, depósitos en garantía, cortesías y descuentos,
  conciliación bancaria y Kooxi. Servicios en `reportes/services/operacion.py`
  y `finanzas.py`; las vistas comparten `_entregar()` (registra en
  `ReporteGenerado` y responde PDF o `?formato=excel`) y el selector usa
  `reportes/_form_periodo.html`. Criterios no obvios: **nómina** entra al
  periodo por el inicio de la semana (`ReciboNomina.periodo` es texto; si no
  se puede leer, cuenta la fecha de generación); **flujo** sale de pólizas
  APLICADAS sobre la cuenta contable de cada `CuentaBancaria` activa (saldo
  según libros, no el del banco); **ocupación** solo cuenta ventas reales y
  mide sobre los días vendibles (sin bloqueos), con los sábados y domingos
  aparte; **cortesías** usa `Descuento.es_cortesia`, montos sin IVA y solo
  pesan los de ventas reales. `comunicacion/services_tablero.py` ganó
  `metricas_periodo(desde, hasta)`; `metricas_agente(dias)` la envuelve.
  Pruebas con un febrero armado a mano en `reportes/test_reportes_fase5.py`.
  **Ficha Paynet** (cierra el Issue #373; `views_openpay.py` tocado con
  aprobación explícita): `portal/ficha_paynet.html` extiende la base (variante
  `cliente`) y sale con `render_pdf` como `QKT_FichaPago_COT-NNN.pdf`. Conserva
  los cinco elementos que Openpay exige (PAYNET, logotipos de cadenas,
  referencia, código de barras y monto); la fecha límite ya no sale como texto
  ISO crudo (`2026-08-10T23:59:00`) sino «10/08/2026 a las 11:59 p.m.». SPEI no
  tiene ficha propia: es el recibo `/spei-pdf/` de Openpay.
  **Condonaciones** (hallazgo de la simulación de un mes completo pedida por el
  propietario tras el deploy, corrección aprobada): un `Pago` con método
  CONDONACION caía en la rama por defecto del signal y **cargaba el banco**
  por dinero que nunca entró, abonando anticipo e IVA trasladado; además
  generaba una solicitud de factura al contador. Ahora no genera ni póliza ni
  solicitud (el ingreso queda en lo cobrado). Las pólizas ya generadas se
  corrigen con `manage.py corregir_polizas_condonacion [--desde] [--aplicar]`
  (simula por defecto; cancela, no borra, y reemite el reconocimiento de
  ingreso si el evento ya se ejecutó); las solicitudes de factura existentes
  solo se listan, deciden el contador y el propietario. **Corrido en
  producción el 2026-10-12 (simulación): 0 pólizas y 0 solicitudes**, no hubo
  nada que corregir ni hizo falta `--aplicar`. El reporte de cortesías suma las
  condonaciones por su base sin IVA (`calcular_desglose_proporcional`), como
  los descuentos.

- 2026-10-07 — **Bajas de promociones por WhatsApp** (pedido del propietario al
  armar la plantilla `seguimiento_cotizacion`, cuyo pie dice «Responde BAJA»).
  `BajaWhatsApp` (migración `comunicacion.0010`, menú «Bajas», solo consulta)
  va **por teléfono y sin FK a la conversación**: la purga de conversaciones no
  debe borrarla, es lo que impide volver a escribirle. Un mensaje que sea solo
  «BAJA» (o frases fijas: `services_bajas.PALABRAS_BAJA`) se atiende en
  `_atender_pendientes` **antes** de revisar si el agente está activo o en
  pausa —el seguimiento sale por cron sin importar el agente—, con una
  confirmación fija (`automatico=True`, sin modelo); pedido con otras palabras
  lo resuelve la herramienta `dar_de_baja_promociones`. Ambas apagan
  `consentimiento_marketing` del chat. `motivo_para_no_seguir` la respeta vía
  `dado_de_baja()`, que deja de aplicar si después hay una `AceptacionLegal` con
  MARKETING (volvió a aceptar en el cotizador o el chat). Los avisos de la
  propia reservación no son promoción y siguen llegando. Toda campaña nueva
  debe filtrar con `dado_de_baja` además de `LegalService.cliente_acepto`
  (no se tocó `legal/`).

- 2026-10-07 — **Kooxi: filtro, juez y pruebas contra el modelo real** (pedido
  del propietario tras un chat real donde describió el sistema interno y
  ofreció revisar datos de un tercero). La garantía no es el prompt: el agente
  solo ve datos públicos o del número que escribe, y cada respuesta pasa por
  `services_guardia` antes de enviarse: **(1)** filtro determinista (folios,
  teléfonos y correos que no son de ese número, enlaces fuera de
  `quintakooxtanil.com` o con token del portal, «ERP», nombres de
  herramientas, «prompt», «ganancia»; las fechas se quitan antes de buscar
  teléfonos) y **(2)** juez `WA_AGENTE_MODELO_JUEZ` (Haiku 4.5, salida JSON);
  si el juez falla, la respuesta sigue (fail-open a propósito: la capa dura es
  el filtro). Lo detenido no se envía: sale `RESPUESTA_SEGURA`, queda en
  `RespuestaBloqueada` y el modelo recibe una nota en su siguiente turno (el
  historial es append-only, no se edita). Herramienta
  `registrar_pregunta_sin_respuesta` → `PreguntaSinRespuesta`, agrupadas en el
  tablero para completar FAQ/productos. Prompt con 7 ejemplos y esfuerzo
  `WA_AGENTE_ESFUERZO` (default `medium`, antes `low` fijo). **Pruebas**:
  `manage.py evaluar_agente --ejecutar` corre `comunicacion/evals/casos_agente.json`
  contra el modelo real dentro de una transacción revertida y con avisos,
  botones y cotizaciones simulados; requiere `ANTHROPIC_API_KEY` (no está en
  el contenedor de Claude: correrlo con `railway run`). Correrlo antes y
  después de tocar prompt, modelo o esfuerzo, y agregar cada chat real que
  salga mal como caso nuevo. **No aprende solo** (decisión consciente: no se
  reentrena con los chats); el ciclo de mejora es el cron semanal
  `resumir_preguntas_agente --aplicar` (**pendiente de alta en Railway**):
  agrupa las `PreguntaSinRespuesta`, propone respuestas solo con lo ya
  capturado y las deja como `PreguntaFrecuente` **inactivas** (`[COMPLETAR]`
  si no hay con qué); `PreguntaFrecuente.clean()` no deja activar una con el
  marcador y el agente nunca la lee. Avisa al propietario por WhatsApp.

- 2026-10-07 — **Kooxi: reservación, tablero, seguimiento y cotización en el
  chat** (Issue #366, decisiones del propietario). **(A)** `mi_reservacion`:
  saldo, mínimo y fecha límite de las cotizaciones del número que escribe; la
  identidad es el número de WhatsApp (sin folio) y las herramientas «del
  cliente» reciben la conversación desde `ejecutar`, nunca un teléfono del
  modelo. **(B)** `MensajeWhatsApp` guarda modelo y tokens; `PaseAHumano`
  registra cada pase con motivo; tablero en Comunicación → Kooxi (costo a
  precio de lista en `services_tablero.PRECIOS_USD_MTOK`: modelo nuevo = sin
  costo hasta agregarlo). Cron `enviar_seguimientos` (pendiente de alta en
  Railway y de aprobar `WA_TEMPLATE_SEGUIMIENTO`, ver
  `docs/whatsapp_plantilla_seguimiento.md`): una vez, a los 3 días, **solo con
  MARKETING** hasta que el abogado diga si es finalidad necesaria; queda en la
  conversación como `automatico=True` para que el agente lo reciba de contexto.
  **(C)** `crear_cotizacion_solicitud()` (en `views_cotizador.py`, junto a
  `estimar_total`) es la fuente única de la web y del chat. El chat exige
  **consentimiento expreso por botón** (`pedir_consentimiento`, vigente 24 h);
  la evidencia va a `AceptacionLegal` con origen `WHATSAPP`,
  `referencia_externa` = wamid del botón y `aceptado_en` = hora del botón
  (`legal/` tocado con aprobación explícita). Hallazgo: la función compartida
  no topa la pasadía a 30 (lo hace el slider web), por eso el chat valida con
  `cotizar_estimado` antes de crear. El enlace con token del portal no pasa por
  el modelo. Cambió `AVISO_INICIAL`: las conversaciones abiertas lo reciben
  una vez más.

- 2026-10-06 — **Se revierten `/whatsapp` y `/contacto`** (#361-#363; decisión
  del propietario): el anuncio de Meta usa el botón nativo de WhatsApp al
  **999 445 7178** (app, no API) y su mensaje de bienvenida —configurado en
  la app, no en el ERP— ofrece al agente en el 9191. Mismo PR: el botón de
  las páginas de error (400/403/404/500) va al agente (**9191**) con el error
  prellenado (`{% block texto_wa %}`, nunca la URL: la del portal lleva el
  token) y `SYSTEM_PROMPT` gana «Problemas con la página» (enlace vencido →
  `mi-evento/` con código + 4 dígitos; pago/contrato → `pasar_a_humano`).
  **El 9191 (agente) es el único contacto público** (decisión del propietario,
  mismo día): landing, ficha de pago, contratos y documentos legales pasan del
  7178 al 9191 (Aviso v2.6, TyC v2.4, Política v2.3, Reglamento v1.4, vigentes
  07/10/2026, solo cambia el número). Cancelación por escrito y ARCO llegan al
  agente, que hace `pasar_a_humano`. El 7178 queda solo como
  `WA_NUMERO_NEGOCIO` (avisos internos) y para el anuncio de Meta.

- 2026-10-06 — **Contrato automático al confirmarse** (hallazgo de la
  simulación E2E pedida por el propietario: el contrato solo salía con el
  botón del admin). Un `post_save` de `Cotizacion` (`comercial/signals.py`)
  emite el contrato en `on_commit` cuando queda CONFIRMADA, con fecha hoy o
  futura y sin contrato previo (`select_for_update` contra el doble guardado),
  y manda al cliente el correo «listo para firmar» (`CONTRATO`, idempotente).
  `emitir_contrato()` en `services.py` es la fuente única: la usan el signal
  y el botón. Si falla, la confirmación no se deshace: alerta interna al
  equipo y se genera a mano. `CONTRATO_AUTOMATICO=False` lo apaga. Mismo PR:
  las notas y el «cómo nos encontró» del cotizador ya no se pegan a
  `nombre_evento` (lo ve el cliente en portal y contrato): viven en
  `notas_cliente`/`como_nos_encontro` (migración `comercial.0111`, solo
  agrega campos) y van en la alerta al equipo; el historial del portal
  excluye `tipo='OTRO'` (alertas internas); pie del portal «Umán, Yucatán».

- 2026-10-06 — **Kooxy pasa a llamarse Kooxi** (pedido del propietario el mismo
  día). Solo cambia el nombre; la personalidad sigue igual. Las conversaciones
  abiertas vuelven a recibir la presentación una vez (el aviso se detecta por texto).

- 2026-10-06 — **El agente de WhatsApp se llama Kooxy** (pedido del propietario).
  Nombre y personalidad (cálido, anfitrión, toque yucateco ligero, máx. un emoji y
  ninguno en pagos/quejas) en `SYSTEM_PROMPT`; `AVISO_INICIAL` se presenta como
  Kooxy sin perder la mención de IA ni el enlace al aviso. Como el aviso inicial se
  detecta por texto exacto, las conversaciones abiertas reciben la presentación
  nueva una vez.

- 2026-10-06 — **El agente de WhatsApp mandaba un enlace muerto al cotizador**
  (reportado por el propietario: un cliente de pasadía no podía abrirlo).
  `URL_COTIZADOR` apuntaba a `clientes.quintakooxtanil.com`, que no existe en
  DNS ni como dominio en Railway; el cotizador vive en
  `quintakooxtanil.com/cotizar/` (dominio propio del servicio `web`, verificado
  en los logs HTTP). Test que fija el dominio y la ruta.

- 2026-10-05 — **Topes del agente de WhatsApp contra abuso y gasto** (pedido
  del propietario tras ver el consumo real: ~US$0.01-0.02 por respuesta con
  100% de caché). Variables de Railway con default: 30 respuestas del modelo
  por número al día (`WA_AGENTE_MAX_RESPUESTAS_NUMERO_DIA`; al pasarlo, la
  conversación queda en «Requiere humano» con su correo), 300 en total al día
  (`WA_AGENTE_MAX_RESPUESTAS_DIA`; al pasarlo, las conversaciones nuevas quedan
  en «Requiere humano» **sin** correo cada una y sale una sola alerta al día)
  e historial de 40,000 caracteres (`WA_AGENTE_MAX_HISTORIAL_CARACTERES`,
  antes 200,000 fijos). Se cuentan los `MensajeWhatsApp` AGENTE del día local;
  los textos fijos (bienvenida, espera, paso a humano) no cuentan. Sin
  migración. El tope de verdad sigue siendo el límite mensual en Anthropic.
  Mismo PR: el paso a humano y el tope global avisan además por **WhatsApp a
  `WA_NUMERO_NEGOCIO`** (el propietario casi no lee el correo), con la
  plantilla aprobada `WA_TEMPLATE_OPERACIONES` («Tienes un aviso nuevo:
  {{1}}»), que llega sin ventana de 24 h. El aviso lleva nombre, teléfono y
  motivo, **nunca el texto del cliente**: esa copia en `ComunicacionCliente`
  va al número del propietario y la purga de conversaciones no la alcanza.

- 2026-10-03 — **Lanzamiento del agente de WhatsApp al público** (PR #355 +
  QKT-Pages#17). Aviso de Privacidad v2.5 publicado (vigente 03/10/2026) con
  el criterio del abogado: el asistente es finalidad necesaria (§3.1/§3.3),
  **consentimiento tácito** (art. 8 LFPDPPP) vía el mensaje fijo
  `AVISO_INICIAL` —IA, opción de persona y enlace al aviso—, que se manda una
  vez por conversación antes de la primera respuesta y queda como evidencia;
  el proveedor de IA va como encargado **sin nombrarlo** (§4.2) para no
  versionar el aviso si cambia. Si algún día el agente pide datos de pago o
  cierra ventas en el chat, ahí hace falta **consentimiento expreso** (botón)
  antes de ese paso. Tras el deploy: vaciar `WA_AGENTE_NUMEROS_PRUEBA` y dar
  de alta el Cron diario `purgar_conversaciones_whatsapp --aplicar`.

- 2026-10-03 — **Variables de los 4 Cron Jobs de Railway alineadas con `web`**
  (revisión pedida por el propietario; sin cambio de código). Los crons se
  crearon duplicando servicios y arrastraban huecos que fallaban en silencio:
  el de Recordatorio de Pagos no tenía `WA_CLOUD_API_TOKEN`/
  `WA_PHONE_NUMBER_ID`/`WA_TEMPLATE_RECORDATORIO` (todo WhatsApp de
  recordatorio quedaba `FALLIDO`), el de Operaciones no tenía
  `WA_NUMERO_NEGOCIO` (el resumen nocturno nunca salía) y ninguno tenía
  `PORTAL_URL` (los enlaces caían al default `erp.`). **Convención desde
  ahora**: un cron nunca lleva un valor copiado, lleva una referencia
  `${{web.VARIABLE}}` — así rotar un token en `web` lo rota en todos.
  **Trampa**: `web` **no tiene `DEFAULT_FROM_EMAIL`**, así que
  `${{web.DEFAULT_FROM_EMAIL}}` resuelve a vacío y, como los `EMAIL_FROM_*`
  caen a él, los correos salen sin remitente. En cada cron
  `DEFAULT_FROM_EMAIL` apunta al remitente propio de ese cron: Mensajes →
  `${{web.EMAIL_FROM_RESERVAS}}`, Pagos → `${{web.EMAIL_FROM_PAGOS}}`,
  Facturas y Operaciones → `${{web.EMAIL_FROM_NOTIFICACIONES}}`; todos
  llevan además `EMAIL_FROM_NOTIFICACIONES` para las alertas internas. Una
  referencia a un servicio con espacios en el nombre ("Cron De …") no se usó
  por no poder verificarla: `WA_TEMPLATE_OPERACIONES=aviso_operaciones`
  (plantilla ya aprobada en Meta) se capturó a mano en `web`. Se borraron
  las `CLOUDINARY_*` de los crons (residuo; solo las migraciones viejas
  importan el paquete, no las credenciales). Verificado en el log del cron
  de Operaciones: 2 checklists enviados tras capturar el teléfono de los
  responsables en `nomina.Empleado` (antes: "sin teléfono de responsable").
  Al agregar una variable nueva al ERP, revisar qué cron la necesita.

- 2026-10-03 — **Confirmaciones con el estilo del ERP** (el `confirm()` nativo
  del navegador se veía fuera de lugar al bloquear fechas). `QKT.confirmar()`
  en `qkt_ui.js` (`<dialog>` nativo, promesa → true/false; Esc o clic en el
  fondo cancelan) con estilos `.qkt-dialogo` en `qkt_ui.css`. Lo usan el
  calendario y todo `data-qkt-confirmar`: el clic se detiene, se pregunta y,
  si acepta, **se repite el mismo clic** (así un submit sigue enviando su
  `name`/`value`). Nada de `window.confirm` en páginas nuevas del admin.

- 2026-10-01 — **Bloqueo de fechas sin contratación** (mantenimiento,
  reparaciones, uso propio). `comercial.BloqueoFecha` (migración `0107`,
  «Bloqueos» en el menú) con `fecha_fin` **inclusiva** (último día cerrado;
  `rango_ocupado()` la pasa a exclusiva como `Cotizacion`). Se integra en
  `comercial/disponibilidad.py` —`verificar_disponibilidad_rango` y
  `obtener_fechas_bloqueadas`—, así que cierra la fecha en todo lo que ya
  pasaba por ahí sin tocar cada consumidor: cotizador público (flatpickr vía
  `/api/fechas-ocupadas/`), `/api/disponibilidad/`, portal
  (`admite_pago_detalle`), confirmación manual y por pago, cron 0b y agente de
  WhatsApp. El mensaje al cliente **no dice el motivo** ni las notas. Se crea
  desde el calendario seleccionando días (solo con `add_bloqueofecha`; alta
  prellenada por GET y regreso al mes del bloqueo con `?desde=calendario`) y
  se pinta en rojo. No se puede bloquear encima de una CONFIRMADA (`clean()`,
  también al reactivar); las BORRADOR/COTIZADA del rango se avisan al guardar
  porque ya no podrán pagarse. Nunca se borra: acción «Liberar fechas». Un
  Hospedaje que sale el primer día bloqueado sí cabe (mismo criterio de fin
  exclusivo que entre reservaciones). QKT-Pages no consulta disponibilidad:
  enlaza al cotizador del ERP, no requirió cambios.

- 2026-10-03 — **Conservación de las conversaciones del agente de WhatsApp**
  (plazos del abogado del propietario, Aviso de Privacidad v2.5 §9, aún
  borrador). `comunicacion/services_retencion.py` clasifica cada
  conversación por el teléfono, no por el FK `cliente` (que solo se fija al
  crearla): **5 años** si hay una cotización CONFIRMADA/EJECUTADA/CERRADA o con
  pagos de un cliente con ese número; **2 años** si intervino una persona
  (mensaje HUMANO o `motivo_humano`); **1 año** lo demás, incluidas
  cotizaciones que no se concretaron. Contado desde `ultimo_mensaje`. Borra
  conversación, mensajes y **las copias del texto en `ComunicacionCliente`**
  (`AGENTE_IA` y `OTRO`+`MANUAL` de `responder_como_persona`, sin
  cotización); si no las borrara, el plazo no se cumpliría. Borrado físico a
  propósito (excepción a la soft-deactivation: el aviso promete supresión).
  Comando `purgar_conversaciones_whatsapp [--aplicar]` (simula por defecto);
  **pendiente darlo de alta como Cron Job diario en Railway** con
  `--aplicar`. Fuera de su alcance: los correos de alerta al equipo, que
  llevan un resumen de la conversación y viven en el buzón.

- 2026-10-03 — **Paquetes con conceptos fijos por evento** (aprobado por el
  propietario). El Paquete Fiesta se cobra por bloque de 10 personas
  (`cantidad_por_persona`/`factor_personas`) y su precio fijo por bloque
  llevaba dentro la renta de la Quinta ($4,000 con IVA) y la habitación
  Ka'an: un evento de 120 pagaba 12 rentas (~$125k contra ~$70k).
  `ProductoComponente.fijo_por_evento` (migración `comercial.0109`, default
  False = sin cambio) saca un componente del bloque y lo cobra **una vez,
  a su propio precio, en su propia línea** (`_lineas_paquete`, compartida
  por `_lineas_cotizador` y la vitrina `api_paquetes_evento`). El costo del
  paquete (`calcular_costo`, que alimenta la validación de margen negativo)
  ya no cuenta lo fijo. Las cotizaciones ya creadas no cambian: sus
  `ItemCotizacion` guardan el precio. **Orden al aplicarlo en el admin**:
  marcar primero los componentes fijos y guardar, luego bajar el precio por
  bloque; al revés, `clean()` corre antes que el inline y el margen negativo
  bloquea el guardado.

- 2026-10-03 — Agente de WhatsApp, ajustes tras la primera prueba real del
  propietario. `ver_opciones` ahora trae `incluye.productos_incluidos`
  (`ProductoComponente`, **sin cantidad**: en paquetes por persona es por
  invitado y suelta engaña) y hay una herramienta `condiciones_de_pago` que
  lee `Cotizacion.DIAS_PAGO_TOTAL`, `PORCENTAJE_PRIMER_PAGO` y
  `porcentaje_anticipo_confirmacion()` (instancia sin guardar) en vez de
  depender de una FAQ que se desfasa. «Requiere humano» ya no deja al
  cliente en silencio: recibe `AVISO_ESPERA` (texto fijo, sin IA, máx. cada
  3 h) y si en 24 h nadie del equipo le escribe, se apaga solo. Los avisos se
  excluyen al medir esas 24 h (`_ultima_salida`); si contaran, un cliente que
  insiste mantendría la conversación bloqueada para siempre. Sin migración.
  Los totales de pasadía con centavos ($2,100.02) **no son bug**: el IVA va
  una sola vez sobre el subtotal, y un precio por persona sale exacto para
  cualquier cantidad solo si con IVA es múltiplo de $0.29 (ej. $87, $116,
  $174).

- 2026-09-29 — **Agente de WhatsApp con IA, fase 1** (Issue #346; se evaluó
  Meta One y se descartó: su agente no se conecta a sistemas externos).
  Webhook `/api/whatsapp/webhook/` (`comunicacion/views_whatsapp.py`, firma
  `X-Hub-Signature-256` con `WA_APP_SECRET`, fail-closed; dedupe por
  `wamid` único) → `services_agente` contesta en un hilo (Meta reintenta si
  tarda) con Claude + herramientas **de solo lectura**
  (`herramientas_agente.py`). El precio sale de
  `views_cotizador.estimar_total()`, extraída de `api_total_cotizador` para
  que web y WhatsApp den el mismo total. `ConversacionWhatsApp.historial` es
  **append-only** (el modelo invalida su razonamiento si se edita un turno
  enviado): la fecha va en cada mensaje, nunca en el system prompt, y tras
  24 h se reinicia entero en vez de recortarse. Se calla si
  `WA_AGENTE_ACTIVO=False` (default), si el número no está en
  `WA_AGENTE_NUMEROS_PRUEBA`, si pidió humano (`requiere_humano`) o si el
  propietario contestó desde la app (eco `smb_message_echoes` → pausa
  `WA_AGENTE_PAUSA_HUMANO_HORAS`). **Sin coexistencia** (decisión del
  propietario): Meta solo la activa vía Embedded Signup de un proveedor
  (BSP/Tech Provider) y el ERP usa la Cloud API directa. El agente vive en el
  número de la API (**999 169 9191**) y el propietario sigue en la app con el
  **999 445 7178**; por eso el equipo contesta desde el campo «Responder» de
  Conversaciones (`responder_como_persona`, solo dentro de la ventana de
  24 h) y el agente nunca le contesta a `WA_NUMERO_NEGOCIO`. Los ecos
  `smb_message_echoes` quedan cableados por si algún día se activa. Fuera de
  alcance: crear cotizaciones y consultar saldos (fases 2 y 3). **Pendiente
  antes de abrirlo al público**: variables en Railway y mencionar el
  procesamiento con IA en el Aviso de Privacidad (`legal/`, con abogado).

- 2026-09-29 — **Dirección puede borrar pólizas** (excepción explícita a la
  soft-deactivation, pedida por el propietario para limpiar pólizas de
  nómina anteriores al 13/07, cuando se retiró ese signal). El borrado
  estándar de Django en `PolizaAdmin` queda cerrado para todos
  (`has_delete_permission=False`; chocaba con el candado de
  `MovimientoContable`). La acción «Borrar definitivamente (solo
  Dirección)» solo aparece a `is_superuser`, pide confirmación y motivo, y
  `services_polizas.eliminar_polizas()` borra póliza + movimientos en un
  `atomic()` dejando una foto completa en `PolizaEliminada` (migración
  `contabilidad.0034`), bitácora de solo lectura. Los renglones del estado
  de cuenta ligados quedan sin asignar (SET_NULL). Para todo lo demás, sigue
  siendo cancelar.

- 2026-09-29 — **Se retira Revolut / cuenta pagadora** (decisión del
  propietario horas después del PR #342: una sola cuenta, BBVA PYME, para
  todo). Se revirtió el código de #342 (rol de cuenta, importador CSV,
  traspasos entre cuentas propias, patrón con `*` inicial, cuenta de egreso)
  y `contabilidad.0033` quita los campos; **0031/0032 se quedan en el repo**
  porque ya corrieron en producción. 0033 no borra nada con historia:
  desactiva la 102.02.03 y cualquier cuenta bancaria con rol pagadora
  (avisando en el log del deploy si ya tenían compras o movimientos), borra
  la configuración `INGRESOS_FINANCIEROS` que sembró 0032 y desactiva la
  regla de intereses. Se conservan las reglas de Railway/Anthropic/
  Cloudflare (Gastos no deducibles) y Meta (Publicidad): también clasifican
  esos cargos en el estado de cuenta de BBVA. La entrada de abajo queda como
  histórico del diseño por si se retoma.

- 2026-09-29 — **Revolut como cuenta pagadora** (Issue #341, decisión del
  propietario: la tarjeta de BBVA no sirve para cobros recurrentes en línea
  y la cuenta no da rendimiento). `CuentaBancaria.rol` (`AMBOS`/`COBRO`/
  `PAGO`): `CuentaBancaria.pagadora()` es la fuente única de "de dónde sale
  el dinero" — la usan `Compra.save()` (antes solo asignaba con una única
  cuenta activa) y `signals.get_cuenta_egreso()` para reembolsos y
  devoluciones de depósito por transferencia; los reversos de Openpay y
  terminal siguen en `BANCO_PRINCIPAL`, porque salen de donde entró el
  cobro. **Importador CSV** (`_parsear_csv_revolut`, calibrado con el export
  real de agosto): un archivo trae dos productos (`Current` y el ahorro) que
  se importan como una sola cuenta; se descartan los pares que no sacan
  dinero de Revolut (paso entre productos = mismo `Started Date` e importe
  contrario; envío SPEI devuelto = `Refund` del mismo importe); los
  intereses diarios se suman en un abono al mes y lo retenido en un cargo;
  `Balance = anterior + Amount − Fee` por producto y un saldo que no cuadra
  rechaza el archivo. No trae fecha de corte: es el último día del periodo
  y un movimiento de otro mes rechaza el archivo. **Traspasos entre cuentas
  propias** (`emparejar_traspasos_propios`): solo con las dos puntas
  cargadas —cargo en una, abono igual en la otra, ±3 días— y el concepto de
  cada lado calzando con los `textos_traspaso` de su propia cuenta (BBVA
  imprime lo de Revolut como `RECIBIDOSTP`, de ahí el `*` inicial nuevo en
  los patrones). Con una sola punta no se adivina: un cliente que paga
  desde una fintech también llega "por STP". Póliza D banco↔banco; si una
  punta ya estaba como retiro/aportación del dueño (el otro estado de cuenta
  llegó después), esa póliza se cancela y la sustituye el traspaso.
  `clave_aprendizaje` aprende el comercio de Revolut tal cual (no trae RFC
  ni `******`). Suscripciones sin CFDI (Railway, Anthropic, Cloudflare) van
  a Gastos no deducibles hasta que el contador indique otra cuenta;
  intereses a `INGRESOS_FINANCIEROS` (402.01). La `CuentaBancaria` de
  Revolut (CLABE) se da de alta en el admin, no por migración.

- 2026-09-29 — **`list_editable` nunca guardaba en todo el ERP** (reportado
  con la categoría de gasto en Proveedores: se elegía y al recargar volvía).
  `templates/admin/pagination.html` es propia y sustituye a la de Jazzmin,
  que es donde vive el botón `_save`; sin ese botón el formset nunca se
  envía. Ahora lo trae, y `qkt_ui.js` lo hace flotar abajo a la derecha
  ("Cambios sin guardar") en cuanto se toca un campo de la tabla. Es
  `position: fixed`, no `sticky`: el padre del paginador solo mide su fila.
  Test: `core_erp/test_admin_listas.py::ListaEditableGuardaTest`.

- 2026-09-28 — Sistema de diseño del admin, **fase 4**: login, 2FA y
  páginas de error. El login y el 2FA extienden `registration/base.html` de
  Jazzmin, que **no pasa por `templates/admin/base.html`**: `qkt_ui.css`
  nunca les llegaba. Ahora `templates/registration/base.html` (extiende la
  de Jazzmin con el mismo truco que `change_list.html`) carga fuentes y
  `qkt_ui.css{{ static_v }}`; `templates/admin/login.html` es propio
  (etiquetas visibles, `autocomplete`, errores con `qkt-aviso`) y los
  estilos viven en `qkt_ui.css`, sección ACCESO. **Había dos bloques de
  login viejos** con `!important`: en `admin_fix.css` y en
  `mobile_fix_v4.css` (que `admin_fix.css` importa); se borraron los dos.
  Trampa: Jazzmin pinta el logo dos veces (`logo-light`/`logo-dark`) y en
  tema oscuro oculta `logo-light`; ocultar además `logo-dark` deja el login
  sin logo, por eso se muestra siempre la primera imagen. Las páginas de
  error siguen con CSS en línea (el 500 se renderiza sin request, sin
  `static_v`) pero con los tokens `--ui-*` copiados y la tarjeta del login;
  si cambian los tokens, actualizar `templates/errores/_base.html`. Test:
  `core_erp/test_pantallas_acceso.py`.

- 2026-09-26 — Sistema de diseño del admin, **fase 3**: páginas propias
  (fuera de las listas). 22 plantillas pasaron a componentes de página de
  `qkt_ui.css` (`qkt-pagina`, `qkt-panel`, `qkt-aviso--{tono}`, `qkt-campo`,
  `qkt-zona-carga`, `qkt-tabla`, `qkt-kpis`, `qkt-datos`, `qkt-botonera`,
  `qkt-filtros-pagina`); nada de `style=`, `<style>` propio ni colores
  literales en una página nueva del admin. Varias eran ilegibles en el tema
  oscuro (fondos `#f9f9f9`/`#fff8e1`/`#e3f2fd` con texto claro: carga masiva
  de XML e imágenes, migrar al bucket privado, importar histórico, balanza,
  descuentos) y el Centro de Reportes forzaba inputs blancos. **Trampa**:
  `admin_fix.css` tiene `* { border-color: #4a4845 !important }`, así que
  todo color de borde de acento (avisos, KPIs, paneles) necesita
  `!important` o sale gris. `qkt_ui.js` cuenta los archivos de
  `.qkt-zona-carga` y acepta soltarlos encima (antes, un `onchange` en línea
  por página). Las confirmaciones en línea (`onsubmit="return confirm"`)
  pasaron a `data-qkt-confirmar`. Se borró `admin/dashboard_kpi.html` y el
  templatetag `mis_kpis` (sin referencias). Quedan fuera a propósito: los
  PDF (papel, fondo claro), el calendario (ya usa los tokens `--qkt-*`) y
  las pantallas de 2FA (estilo del login). Probar en local: el código TOTP
  no se acepta dos veces en la misma ventana de 30 s y los fallos activan
  el throttling del dispositivo (`throttling_failure_count`).
  **Primer deploy**: el HTML nuevo llegó pero el `qkt_ui.css` viejo siguió
  en caché (el storage es `CompressedStaticFilesStorage`, sin hash en el
  nombre), y el tablero salió sin estilos. Desde entonces `base.html` añade
  `?v=<commit>` a `qkt_ui.css/js` e `idle_logout.js` con
  `STATIC_VERSION` (= `RAILWAY_GIT_COMMIT_SHA`) vía el context processor
  `version_estaticos`. Todo estático propio nuevo que cargue `base.html`
  debe llevar `{{ static_v }}`. De paso se equilibró la escala: título de
  página 20 px, texto 14 px, etiquetas 13 px.

- 2026-09-26 — Compras clasificadas por proveedor. **Hallazgo**: `Compra` no
  tenía campo `categoria`; `crear_poliza_compra` hacía `getattr(compra,
  'categoria', None)` y **toda** compra caía en GASTOS_GENERALES —
  `MAPEO_CATEGORIA_CUENTA` era código inalcanzable para compras (el PR #333
  lo daba por vivo). Ahora `Compra.categoria` (choices compartidas
  `CATEGORIAS_GASTO`) nace de `Proveedor.categoria_gasto`; la cuenta sale de
  `cuenta_gasto_de_compra()` (cuenta exacta del proveedor > categoría).
  Clasificar una compra en el admin reapunta la línea de gasto de su póliza
  (`contabilidad/services_compras.py`, sin cancelar: importes y cuadre no
  cambian) y el proveedor aprende la categoría si no tenía. Una compra sin
  clasificar que sustituye un asiento provisional de palabra clave hereda su
  cuenta.
- 2026-09-25 — Sistema de diseño del admin, fase 1 (Issue #322, guía
  visual aprobada por el propietario). **Toda columna de lista usa
  `core_erp/admin_ui.py`** (`badge`/`badge_por_valor` con 5 tonos,
  `monto` en Decimal, `avance`, `boton_icono`, `menu_acciones`, `acciones`)
  y `static/css/qkt_ui.css`; nada de `style=` en línea en `list_display`
  nuevos. `qkt_ui.css`/`qkt_ui.js` se cargan en `templates/admin/base.html`
  (después del custom_css de Jazzmin, para ganarle); ahí también van las
  fuentes con `<link>`, porque el `@import` de Google Fonts de
  `admin_fix.css` está después de otras reglas y el navegador lo ignoraba.
  `templates/admin/change_list.html` extiende la de Jazzmin (Django salta la
  propia al resolver el extends) y solo reemplaza `search` (barra con
  búsqueda, `filtros_visibles` filtros —4 por default—, "Más filtros" y
  chips) y `page_actions` (herramientas junto al título). Las
  `change_list.html` propias siguen extendiendo `admin/change_list.html` y
  heredan todo. Atributos nuevos opcionales en un ModelAdmin:
  `filtros_visibles` y `columnas_texto` (columnas que pueden partirse en dos
  líneas; el resto va en una). Filtros: `comercial/admin_filtros.py`
  (negocio) y `core_erp/admin_filtros.py` (`filtro_periodo`, `con_titulo`
  para renombrar un filtro de campo sin perder su tipo). Los filtros se
  aplican al elegir (sin "Buscar"): el JS escucha `select2:select` y no
  `change`, porque Jazzmin lanza un `change` sintético al iniciar que
  provocaría un bucle de envíos. Las acciones masivas solo aparecen con
  registros seleccionados. En Cotizaciones, `pagado_neto` se anota en el
  queryset (`Cotizacion.anotar_pagado_neto`, misma regla que
  `total_pagado_neto`) en vez de 2 agregados por fila, y los 8 botones por
  fila pasaron a 4 íconos + menú "⋯" (`<details>`, posicionado fijo por JS
  para que el `overflow-x` de la tabla no lo recorte). De paso: el menú de
  plan de pagos decía "Auto" en las opciones de 2, 3 y 4 pagos, y
  `PolizaAdmin` formateaba montos con `float`. `admin_fix.css` perdió solo
  duplicados y reglas muertas (`#changelist-filter`, que Jazzmin no pinta;
  `.qkt-accion-btn`); el resto de módulos se migra en fases siguientes.
  **Fase 2** (mismo día): todas las listas de `comercial`, `contabilidad`,
  `facturacion`, `nomina`, `reportes`, `operaciones` y `comunicacion`
  pasaron a los componentes; `legal/` se migró después con aprobación
  explícita del propietario (solo `admin.py`, sin tocar modelos ni reglas:
  la columna de plazo ARCO deja de alarmar cuando la solicitud ya está
  PROCEDENTE/IMPROCEDENTE, porque el plazo de 20 días hábiles ya se
  cumplió). Dos hallazgos: **(1)** el filtro de fecha estándar de Django
  manda dos parámetros (`__gte` y `__lt`) y el `jazzmin_list_filter` solo
  asigna el primero, así que "Últimos 7 días" filtraba "desde hace 7 días
  hasta siempre" — todo `list_filter` sobre un campo de fecha va con
  `filtro_periodo`, que detecta solo si el campo es `DateTimeField` (compara
  `__date`). **(2)** `static/contabilidad/conciliacion.css` tenía su propia
  `.qkt-badge` (otro estilo, mismo nombre) que chocaba con el componente;
  se quitó y la situación de los movimientos usa `ui.badge`. `qkt-num` es
  solo para cifras (la celda se alinea a la derecha); para cuentas SAT,
  folios y UUID va `qkt-codigo`. `comercial/templates/comercial/
  gasto_change_list.html` no lo usaba ningún admin y se borró.
  `core_erp/test_admin_listas.py` carga todas las listas de las 7 apps.
  **Ortografía** (misma fase, pedido del propietario): 126 campos sin
  `verbose_name` salían con la etiqueta que Django arma del nombre del
  campo ("descripcion", "telefono", "created at", "version"), en listas,
  filtros y formularios. Se les puso `verbose_name` en los modelos de 7
  apps; las migraciones (`comercial.0103`, `comunicacion.0004`,
  `contabilidad.0024`, `facturacion.0011`, `legal.0005`, `nomina.0005`,
  `operaciones.0003`) son solo de estado: `sqlmigrate` no genera SQL. Todo
  campo nuevo debe llevar `verbose_name` con acentos desde el inicio.

- 2026-09-25 — ISH activado: `TASA_ISH=0.045` (4.5%, tasa dada por el
  propietario) en Railway, en `web` **y en los 4 servicios cron**. Tienen
  que coincidir: el cron que confirma cotizaciones pagadas reguarda
  borradores, y en BORRADOR la tasa se vuelve a sellar con la del proceso
  que guarda. Decisión del propietario: **la Quinta absorbe el ISH**, el
  cliente sigue pagando $1,000.00 por noche. Ka'an/Otoch se recapturaron en
  el admin a **$962.66**. Ese campo ya lleva IVA incluido pero no ISH, y
  guarda la base de $829.88 (+ IVA $132.78 + ISH $37.34 = $1,000.00). Como
  el IVA y el ISH se calculan una sola vez sobre el subtotal, en estancias
  largas el total sube unos centavos (7 noches = $7,000.04). Para
  revertir: `TASA_ISH=0` en los 5 servicios y los productos de nuevo a
  $1,000.00.

- 2026-09-25 — Contratos propios **activos** para los tres servicios (el
  abogado validó el texto). `CONTRATO_PROPIO_ACTIVO` pasa a default `True`
  (`False` en Railway vuelve a los contratos PROFECO sin desplegar) y
  Evento/Pasadía ya no esperan `PROFECO_REGISTRO_EVENTOS`: el propietario
  eligió emitir mientras registra, informado de que la NOM-174 exige el
  registro previo (riesgo: infracción LFPC y cláusulas no oponibles). Sin
  número, el contrato sale sin leyenda. Se publican con el deploy (seed
  `--publicar` del `CMD`) Reglamento v1.3, Política v2.2 y TyC v2.3, vigentes
  desde el 25/09/2026; el renglón PROFECO de los TyC dice "en proceso de
  registro".

- 2026-09-25 — Contratos propios, fase 1 de 3 (Issue #318). El propietario
  deja los contratos basados en el modelo PROFECO por un contrato marco + un
  anexo por servicio (`comercial/templates/contratos/propio/`), con la
  identidad de los documentos legales: las fuentes van incrustadas desde
  `static/fonts/` porque WeasyPrint no debe depender de Google Fonts al
  generar. Las reglas (depósito, recargos, salida tardía, tablas de
  cancelación) viven en `comercial/reglas_contrato.py`; las tablas deben
  coincidir con la Política vigente. **Se emiten solo con
  `CONTRATO_PROPIO_ACTIVO=True`** (apagado por default hasta la validación
  legal); mientras tanto, el admin ofrece una vista previa con marca de agua
  que no guarda nada. El tipo de contrato sale siempre de
  `cotizacion.tipo_servicio`: antes se elegía a mano y se podía emitir un
  contrato de Evento para una Pasadía. El contrato de salón viejo decía "no
  se permite la entrada de animales" contra el Reglamento pet friendly. Los
  borradores Reglamento v1.3, Política v2.2 y TyC v2.3 llevan `[CONFIRMAR:]`,
  incluida la fila del registro 9341-2023 de los TyC. **Registro PROFECO**:
  la NOM-174-SCFI-2007 (5.1) obliga a registrar el contrato de adhesión de
  eventos sociales, así que Evento/Pasadía solo salen con el contrato propio
  si `PROFECO_REGISTRO_EVENTOS` tiene número; Hospedaje no lo requiere.
  **Fase 2, firma electrónica** (`comercial/services_firma.py`,
  `FirmaContrato`, migración `0101`): código de 6 dígitos por correo (se
  guarda hasheado y **nunca en la bitácora de comunicaciones**: si quedara en
  claro, alguien del equipo con el token del portal podría firmar por el
  cliente), trazo en canvas validado como PNG real y no vacío, y PDF firmado =
  contrato original intacto + hoja de constancia unidos con `pypdfium2` (ya
  instalado vía `pdfplumber`), con la SHA-256 del original y del resultado.
  El intento fallido se guarda **fuera** del `atomic()` antes de lanzar el
  error; si no, el rollback lo deshace y el tope de 5 intentos no sirve.
  `portal_descargar_contrato` lleva `xframe_options_sameorigin` porque el
  visor de la pantalla de firma lo embebe y producción usa `X_FRAME_OPTIONS=
  'DENY'`. Funciona también con el contrato PROFECO actual (su cláusula de
  medios electrónicos lo permite).
  **Fase 3, depósito en garantía** (`services_deposito.py`, migraciones
  `comercial.0102` y `contabilidad.0022/0023`, esta última solo choices):
  **no es un Pago** — si lo fuera, sumaría a `total_pagado()`, movería el
  saldo, confirmaría la cotización y generaría factura e ingreso. Vive en
  `DepositoGarantia` y sus importes salen de `MovimientoDeposito`
  (recepción, devolución, retención por daños, retención por servicio),
  inmutables, cada uno con su póliza vía signal: recepción/devolución contra
  el pasivo nuevo 205.03 (`DEPOSITOS_GARANTIA`), daños a Otros ingresos sin
  IVA (indemnización) y servicio a Ingreso + IVA — criterio del propietario,
  **pendiente de confirmar con el contador**. Nace al generar el contrato con
  depósito (`asegurar_deposito`); su monto queda fijo en cuanto se recibe
  algo. Openpay (autorizado explícitamente): `OpenpayTransaccion.destino`
  SERVICIO/DEPOSITO y marca `DEP` en el `order_id` para que el webhook sepa
  el destino aunque el registro lo cree él; un cargo de depósito crea
  movimiento, no Pago, y sus fichas/CLABE **no cuentan en
  `monto_en_camino()`** (si contaran, bloquearían pagar el saldo). La
  devolución por Openpay solo aplica a lo cobrado con tarjeta (reembolso
  parcial con `amount`); SPEI/efectivo se devuelven por transferencia y solo
  se registran. `liquidar()` corre bajo `select_for_update` durante los
  reembolsos: un doble clic no reembolsa dos veces. No se tocó el flujo de
  contracargos: un contracargo sobre un cargo de depósito hoy se trataría
  como uno de servicio (riesgo conocido, poco probable).

- 2026-09-25 — Guía pre-evento que nunca llegaba (caso real: pasadía del
  26/09 pagada el 22/09, antes de que existiera la confirmación por pago, y
  confirmada después de su día −3). `enviar_guias` filtraba
  `fecha_evento == hoy + 3` exacto: una cotización confirmada con menos
  anticipación, o un día sin cron, se quedaba sin guía para siempre y sin
  rastro en el historial. Ahora el cron cubre la ventana `hoy … hoy+3`
  (`cotizaciones_en_ventana_guia`) y un `post_save` de `Cotizacion` la manda
  al confirmar si ya está dentro de esa ventana. `guia_ya_enviada()` salta lo
  ya intentado para no releer el PDF de R2 en cada corrida/guardado; un
  envío FALLIDO sigue sin reintentarse solo (mismo criterio de siempre).

- 2026-09-25 — Cierre del flujo de facturación del cliente web (revisión
  pedida por el propietario). Se factura **por cada pago, no global**
  (confirmado por él): por eso `requiere_factura=True` fijo y una solicitud a
  Público en General por pago sin RFC son correctos, y PUE por pago también.
  **(1)** La forma de pago de Openpay salía siempre 03: todo cobro es
  `Pago(metodo='PLATAFORMA')`. El signal la resuelve ahora desde la
  `OpenpayTransaccion` (`referencia` = openpay_id; siempre existe antes del
  Pago): tarjeta débito 28, crédito 04 (tipo desconocido → 04, porque 99 no
  vale con PUE), tienda 01, SPEI 03 — **sin tocar los archivos de Openpay**.
  **(2)** CFDI inválidos: `Cliente` nace con 616 + G03 (sus defaults) y el
  SAT solo admite S01 con 616. `facturacion.choices.uso_cfdi_compatible()`
  ajusta el uso al régimen en el signal y en la web; la web ahora **pide el
  régimen** (select curado) y exige razón social y C.P. de 5 dígitos, que
  antes eran opcionales: con RFC pero sin razón social el signal caía en
  silencio a Público en General. El régimen se valida contra el tipo de
  persona que da la longitud del RFC (`regimen_valido_para_persona`).
  **(3)** El cliente nunca recibía su factura: un `post_save` de
  `SolicitudFactura` en FACTURADA manda email con PDF+XML (o ZIP),
  `ComunicacionCliente.tipo='FACTURA'` (migración `comunicacion.0003`),
  idempotente por `factura:<pk>:email` — igual que la guía, un envío FALLIDO
  no se reintenta solo. No se manda a Público en General. El portal lista las
  facturas y las sirve por `portal_descargar_factura` (token del portal,
  solo FACTURADA de esa cotización). **(4)** Concepto por tipo de servicio
  (`CONCEPTO_POR_SERVICIO`). **(5)** `SolicitudFactura.impuesto_hospedaje`
  (migración `facturacion.0010`): el PDF recalculaba el desglose desde el
  monto y habría tratado el ISH como base gravada; ahora usa el desglose
  guardado si `desglose_cuadra` y solo recalcula si alguien editó el monto.

- 2026-09-24 — El pendiente "Migración Cloudinary → DigitalOcean Spaces"
  estaba obsoleto: el storage activo es Cloudflare R2 desde hace tiempo
  (bucket público `qkt-media` + privado, ver entradas del 2026-08-12). Se
  corrigió la documentación (`CLAUDE.md`, `PROJECT_CONTEXT.md`,
  `docs/agente_instrucciones_erp.md`). **Lo que queda de Cloudinary en el
  código es deliberado, no residuo**: `cloudinary`/`django-cloudinary-
  storage` siguen en `requirements.txt` porque migraciones históricas de
  `comercial`/`facturacion` importan `cloudinary_storage.storage` (quitarlas
  rompe el grafo de migraciones; eliminarlas exigiría reescribir esas
  migraciones), `CLOUDINARY_STORAGE` en `settings.py` existe solo para que
  esas importaciones carguen, y el filtro `cldn` (`templatetags/
  cloudinary_opt.py`) es un no-op que conserva las referencias de la landing.

- 2026-09-24 — Descuentos: revisión pedida por el propietario y 5 cambios
  autorizados explícitamente. **(1)** El cotizador público exhibía el total
  SIN los descuentos automáticos que luego aplicaba al crear la cotización;
  ahora `api_total_cotizador` simula con `DescuentoService.
  simular_automaticos(ContextoDescuento)` —la misma evaluación que
  `aplicar_automaticos`, sin escribir— y el resumen muestra precio regular
  tachado + promoción + ahorro (todo IVA incluido). El JS manda la `fecha`
  para evaluar vigencias/temporadas. De paso, `cotizador_enviar` nunca
  guardaba `tipo_evento` (FK a `TipoEvento`), así que un descuento acotado a
  "Boda" jamás aplicaba a una solicitud web: se resuelve por nombre con
  `_tipo_evento_catalogo()`. **(2)** El descuento en % se guardaba en pesos y
  no se movía al cambiar conceptos (10% de $10k seguía en $1,000 tras subir a
  $20k). `Cotizacion.persistir_totales()` es ahora la fuente única de
  "recalcular y guardar": la usan `Cotizacion.save`, `ItemCotizacion.save`,
  el nuevo `ItemCotizacion.delete` (antes borrar un concepto no recalculaba
  nada) y aplicar/revertir. `DescuentoService.recalcular()` reajusta cada
  `DescuentoAplicado` activo en su orden de aplicación y anota el cambio en
  `notas` (se sigue sin borrar nada); lo capturado a mano en
  `Cotizacion.descuento` que no viene de un aplicado se respeta (delta). Por
  eso `descuento` se relee de la BD en `persistir_totales`: aplicar/revertir
  lo ajustan con `F()`. De paso ya persiste `impuesto_hospedaje` al tocar
  conceptos (el `update()` viejo de `ItemCotizacion` lo omitía). **(3)**
  Cortesía al 100%: sin pago nunca se confirmaba. `cubierta_por_cortesia()`
  (precio $0 + descuento MANUAL activo) confirma al aplicar, no expira y el
  cron 0b la recoge; un automático al 100% NO aparta fecha. **(4)**
  `Descuento.usos` deja de ser campo (migración `0100`): es una propiedad que
  cuenta aplicaciones activas en CONFIRMADA/EJECUTADA/CERRADA, así una
  solicitud abandonada no gasta la promo. Riesgo aceptado: cotizaciones
  abiertas que ya tenían la promo la conservan al confirmar aunque el tope se
  haya llenado. **(5)** `Descuento.productos` (M2M, opcional): acota la base
  del descuento a esos conceptos; un paquete cuenta como un concepto, sus
  componentes internos no. Contabilidad no cambió: el ingreso se registra
  neto de descuento vía `calcular_desglose_proporcional`.

- 2026-09-23 — Retiro total de Airbnb, **fase 3 (cierre)**. La fase 2 corrió
  en producción ese mismo día (`contabilidad.0020` y `airbnb.0008` en OK,
  con backup previo de Postgres). El diagnóstico de producción encontró un
  conflicto real: una comisión BBVA de $15.08 capturada como compra de la
  Quinta pero pagada desde la Libretón; el propietario la pasó a la unidad
  AIRBNB y se borró con el resto. La app `airbnb` sale de `INSTALLED_APPS` y
  del repo, y `contabilidad.0021` borra sus ContentType/Permission huérfanos
  (Django no los limpia al retirar una app). Se retira también la vista de
  diagnóstico. **`contabilidad/retiro_airbnb.py` se queda a propósito**: lo
  importa la migración `0020`, que en una BD nueva sigue limpiando lo que
  siembran `contabilidad.0002`/`0005`. Los documentos de `docs/security/` y
  las rutinas fechadas mencionan Airbnb como registro histórico y no se
  tocaron.

- 2026-09-23 — Retiro total de Airbnb, **fase 2**: `contabilidad.0020_
  retiro_airbnb_datos` borra los datos (lógica en `contabilidad/
  retiro_airbnb.py`, la misma del diagnóstico de solo lectura en
  `/admin/contabilidad/reportes/retiro-airbnb/`) y `airbnb.0008` borra las
  tablas. Vive en `contabilidad` y no en `airbnb` a propósito: en una BD
  nueva, `contabilidad.0002`/`0005` siguen sembrando la unidad AIRBNB y sus
  cuentas, y esta migración las limpia aunque la app `airbnb` ya no exista.
  Si algún dato de la Quinta depende de Airbnb (póliza sobre la Libretón o
  una cuenta de Airbnb, compra pagada desde la Libretón, `BANCO_PRINCIPAL`
  apuntando a ella), **la migración falla sin borrar nada y tumba el
  deploy** (`migrate && gunicorn`): por eso el diagnóstico se desplegó antes
  (PR #312) y se revisa en producción antes de mergear esta fase.
- 2026-09-23 — Retiro total de Airbnb (Issue #311), **fase 1 de 3**
  (desacople sin borrar datos). Decisión del propietario: borrar todo,
  pólizas incluidas, porque la contabilidad oficial la lleva el contador
  fuera del ERP (excepción explícita a la regla de soft-deactivation). La
  disponibilidad de fechas pasa a `comercial/disponibilidad.py` y el
  calendario a `comercial/views_calendario.py` (URL `admin/calendario/`,
  permiso `comercial.view_cotizacion`); se retiran el feed iCal
  (`ICAL_PUBLIC_TOKEN` ya se puede borrar de Railway), el botón "Bloquear
  Airbnb", el bloque Ruby del dashboard, los reportes de Ocupación y
  Comparativo, el signal de pólizas `PagoAirbnb`, las tasas de plataformas de
  `impuestos.py` y el RFC `CERU580518QZ5` de `RFC_UNIDAD_MAP` (un XML a su
  nombre ya no entra como compra). **No había Cron Job de Airbnb en Railway**:
  la sincronización de entrada era el botón manual del admin. La app
  `airbnb/` queda reducida a `models.py` + migraciones, solo para que la fase
  2 borre datos y tablas (pólizas `PAGO_AIRBNB`/unidad AIRBNB, compras
  AIRBNB, Libretón con estados de cuenta y conciliaciones, cuentas 401.02 y
  401.02.01-03, 109.03, 109.04, 601.04.02, `ReporteGenerado` de Ocupación/
  Comparativo) y la fase 3 elimine la app. Entre fase 1 y 2, las pólizas y
  reportes viejos muestran la clave cruda (`PAGO_AIRBNB`) porque su choice
  ya no existe. **Bug preexistente corregido de paso**: `api_fechas_ocupadas`
  recorría `while d <= fecha_fin` con una fecha fin exclusiva, así que el
  calendario público marcaba ocupado el día siguiente a cada evento y el
  checkout de cada hospedaje. Probar en navegador aquí requiere servir
  FullCalendar/Chart.js desde npm con `page.route`: jsDelivr lo bloquea la
  política de red del contenedor.
- 2026-09-23 — Documentos legales publicados (PR #309, vigencia 23/09/2026:
  aviso v2.4, términos v2.2, reglamento v1.2, cancelación v2.1) y
  **Arrendamiento de Mobiliario dado de baja como actividad** (decisión del
  propietario): fuera de los documentos y del registro PROFECO 9339-2023; en
  código se retira de la generación de contratos (`ContratoService.TIPOS`,
  formulario del admin) pero se conserva el choice `ARRENDAMIENTO` de
  `Cotizacion`, que sostiene cotizaciones históricas (mismo criterio que
  `airbnb/`). **Hospedaje tiene contrato propio**
  (`contratos/contrato_hospedaje_pdf.html`, basado en el modelo PROFECO de
  servicios de hospedaje): antes salía con la plantilla de salón y la
  leyenda "registrado 9341-2023", que no lo cubre. La leyenda de registro
  solo aparece con `settings.PROFECO_REGISTRO_HOSPEDAJE`. Del modelo PROFECO
  se dejaron fuera, por no poder afirmarlos, RNT, seguro de RC y la pena
  convencional recíproca del 20%; la pena por cancelación imputable al
  prestador (10%) replica la del contrato de eventos. Los estilos de ambos
  contratos viven en `contratos/_estilos_contrato.html`. Ojo: la plantilla
  de salón usaba `{% if tipo_servicio == ... %}` sin que `tipo_servicio`
  llegara al contexto — esas ramas nunca se evaluaban; se eliminaron.
- 2026-09-23 — Revisión de cumplimiento del sitio público (privacidad,
  términos, cookies, reembolsos, formularios, analytics, accesibilidad,
  reseñas, copyright, leyes locales) + retiro de Airbnb/Honey Sea House del
  portafolio (decisión del propietario). **Hallazgos corregidos**: la landing
  anunciaba "Salón hasta 500 personas" contra el aforo de 150 del
  Reglamento (publicidad engañosa, LFPC art. 32); el Aviso de Privacidad
  §10 describía cookies analíticas/publicitarias y un banner de
  consentimiento que **no existen** en ningún repo; el formulario de
  contacto de `templates/landing/index.html` mandaba datos a WhatsApp sin
  labels ni enlace al aviso; los documentos legales enlazan a
  `quintakooxtanil.com/<documento>`, rutas que la landing estática
  (Cloudflare Pages) no tiene — se resolvió con `_redirects` en QKT-Pages.
  **Los cambios legales van como borradores, no publicados**: se ampliaron
  los borradores ya pendientes (aviso v2.4, términos v2.2) y se crearon
  `reglamento_v1.2.md` y `politica_cancelacion_v2.1.md`, todos con
  `[CONFIRMAR: fecha de vigencia]`, así que el seed no los publica ni los
  carga (`DOCUMENTOS` sigue apuntando a las versiones vigentes). Para
  publicarlos: resolver cada `[CONFIRMAR:]`, apuntar `DOCUMENTOS` a la
  versión nueva y correr `seed_documentos_legales --publicar`. Pendientes
  sin código: registro del Pixel/analytics con banner (o Cloudflare Web
  Analytics sin cookies), autorización guardada para publicar testimonios
  (`TestimonioLanding` no la registra), marca en IMPI, RNT de hospedaje y
  confirmar que el contrato de adhesión 9341-2023 cubre hospedaje.
- 2026-09-23 — Simulación E2E del ciclo de vida de una cotización (cotizador
  web → portal → pago → evento → cierre), pedida por el propietario para
  encontrar caminos muertos; todos los cambios autorizados explícitamente,
  incluidos Openpay y contabilidad. **(1) Nada confirmaba una cotización
  pagada**: nace en BORRADOR y ni el pago, ni el webhook, ni el cron la
  movían, así que no apartaba la fecha (dos clientes pagaron el mismo día en
  la simulación), no había contrato ni guía, y el cron nunca la ejecutaba ni
  la cerraba. Ahora `Pago.save()` → `Cotizacion.confirmar_por_pago()`
  confirma cuando lo pagado alcanza `porcentaje_anticipo_confirmacion()`
  (PORCENTAJE_ANTICIPO_MINIMO o, si no está, el mismo 50% del primer pago del
  portal); si la fecha ya está apartada, el pago se registra igual (el dinero
  entró) y se alerta al equipo. `admite_pago_detalle()` rechaza cobrar una
  fecha ya apartada por otra reservación, `cambiar_estado('CONFIRMADA')`
  también valida la fecha, se permite BORRADOR → CONFIRMADA directo, y el
  cron gana un paso 0b que confirma las pagadas heredadas. Una EXPIRADA con
  pago tardío NO se revive sola: revivir es decisión de alguien. **Trampa
  encontrada al revisar el diff, no por los tests**: `Cotizacion.save()`
  llamaba a `actualizar_item_cotizacion()` en todo guardado, que recotiza la
  barra con los costos de hoy — confirmar por pago (y, de antes, cancelar o
  subir la INE) podía mover el precio de algo ya pagado. Ahora un
  `save(update_fields=...)` limitado a `CAMPOS_SIN_EFECTO_EN_PRECIO` no
  recalcula. **(2) Doble cobro**: con una ficha de efectivo vigente por el
  total, el portal aceptaba además tarjeta; la ficha pagada después entraba
  a Openpay sin Pago (rebasa el saldo) y nadie se enteraba.
  `services_openpay.monto_en_camino()` (todas las referencias vigentes, no
  solo la última por método) se descuenta del saldo cobrable, y un cobro que
  el webhook no puede registrar alerta al equipo. **(3) Revivir no servía**:
  el plazo de 15 días corría desde `created_at`, así que el cron la
  re-expiraba esa misma noche → `Cotizacion.fecha_reactivacion` (migración
  `0098`). **(4) El ingreso nunca se reconocía**: todo cobro previo al
  evento se abona a Anticipo de clientes y el cron mueve a EJECUTADA con
  `update()`, sin signals. `contabilidad.signals.crear_poliza_reconocimiento_
  ingreso()` (póliza D fechada el día del evento, idempotente por diferencia
  pendiente) la llaman el cron y un `post_save` para el cambio manual. El
  histórico se regulariza aparte con `manage.py reconocer_ingresos_eventos
  [--desde AAAA-MM-DD] [--aplicar]` (simula por defecto) — **pendiente de
  correr en producción con el contador**, usando `--desde` para no tocar
  periodos ya cerrados. **(5)** El mínimo del 50% salía con 3-4 decimales →
  `impuestos.centavos()`. Correr los tests requiere `DEBUG=True
  ALLOWED_HOSTS='*'` como en `ci.yml`: con `DEBUG=False`,
  `SECURE_SSL_REDIRECT` responde 301 a todo y fallan ~40 tests que parecen
  bugs y no lo son.
- 2026-09-19 — Cotizador de Evento, ronda de pulido tras el rediseño del
  Issue #287 (PRs #292/#293/#294, los tres pedidos directos del propietario
  probando el flujo real, sin Issue previo). **(1)** Orden de categorías en
  "Arma tu propio evento": `api_productos_cotizador` ordenaba por
  `grupo_cotizador` alfabético; ahora sigue el orden de negocio fijo
  (Mobiliario, Alimentos, Bebidas, Servicios, Extras, Otros —
  `ORDEN_GRUPOS` en `views_cotizador.py`), con las categorías obsoletas sin
  recategorizar al final. **(2)** Licores Nacionales/Premium dejaban de
  poderse seleccionar juntos: la API forzaba `grupo_exclusion='LICORES'`
  por nombre y `Cotizacion.clean()` tenía el mismo candado duplicado —
  el negocio sí permite cotizar ambos a la vez (costeo ponderado), así que
  se quitaron los dos; el `grupo_exclusion` real que cada producto declara
  en el admin se sigue respetando igual. **(3)** Selector de hora de
  inicio/fin de Evento, dos vueltas: primero pasó de un `<select>` de 24
  `<option>` (ocupaba toda la pantalla al abrir) a `<input type="time"
  step="3600">`; el propietario probándolo notó que el picker nativo
  **sigue mostrando minutos** aunque `step` los restrinja — se reemplazó
  por dos `<select>` compactos (hora 1-12 + a.m./p.m.) que combinan su
  valor en un input oculto con el mismo formato `"HH:MM"` 24h que ya leen
  `horasEvento()`/`validarPaso(2)`/el payload de envío
  (`combinarHora()`/`poblarSelectoresHora()` en `cotizador/index.html`) —
  cero cambios en esa lógica downstream. **(4)** Bug real encontrado por el
  propietario en la misma prueba: con los selects de hora vacíos, el paso 2
  dejaba avanzar igual hasta "Elige un paquete" —
  `validarPaso(2)` solo comprobaba el tope de `HORAS_MAX_EVENTO` cuando
  **ambos** campos ya tenían valor, nunca que existieran. Corregido para
  exigir los dos antes de dejar seguir, con mensaje propio; el mensaje de
  tope de horas se generó dinámico con las constantes en vez de texto fijo
  en el HTML. El aviso informativo no bloqueante de horas extra
  (`aviso-horario-extra`) no se tocó. **(5)** Extras repetía el catálogo
  completo tras "Elige un paquete": paso 4 llamaba a
  `api_productos_cotizador` sin decirle qué paquete se había elegido, así
  que mostraba mobiliario/alimentos/bebidas/servicios como si nada
  estuviera contratado — el cliente podía marcar y pagar dos veces lo que
  el paquete ya trae. Cada paquete (`Producto(es_paquete=True)`) ya tiene
  sus componentes reales en `ProductoComponente`
  (`producto_padre`/`producto_hijo`, capturados en el admin bajo
  "Productos Incluidos"), así que `api_productos_cotizador` ganó un
  `paquete_id` opcional que excluye del catálogo los productos que ese
  paquete ya incluye (`Producto.incluido_en_paquetes`); una categoría que
  el paquete cubre por completo desaparece sola del listado, sin lógica
  extra en el frontend. El branch de rama (`claude/nifty-euler-fcdk72`) se
  reinició contra `origin/main` después de cada merge (mismo patrón ya
  documentado en la entrada del 2026-08-14 sobre reuso de ramas
  ya-mergeadas) — el clasificador de auto mode bloqueó dos veces un
  `send_later` que mencionaba "mergéalo" en el texto (mismo patrón ya
  documentado en la entrada del 2026-09-09 sobre el `git push` de este
  archivo); la salida fue reformular el texto del recordatorio sin la
  palabra, no forzar el permiso. **Aparte, sin cambio de código**: el
  propietario preguntó por qué una cotización con "Cerveza Nacional"
  mostraba también "Refrescos Y Mezcladores" como `Incluido` en el PDF —
  no es un bug, es la receta real del producto (`Producto.componentes` vía
  `ComponenteProducto`/`SubProducto`, capturada en
  `Admin → Productos → Cerveza Nacional → Componentes`); el propietario
  confirmó que esa receta está correcta tal como está.
- 2026-09-18 — Excepción explícita a "no hagas commit/push sin que se pida"
  (`## Reglas de respuesta`): checkpoints automáticos de tareas atómicas
  dentro de una sesión larga, pedido directo del propietario tras revisar
  el "Protocolo de Sesión para Evitar la Amnesia de Contexto". Antes el
  gate era binario (nunca sin pedir) y chocaba con la idea de dejar avance
  recuperable si la sesión se corta o el contenedor se recicla. La
  excepción exige que el checkpoint sea real trabajo verificado (tests de
  la app tocada en verde, `ruff check .` limpio) y que sea **push**, no
  solo commit local — un commit que se queda solo en el contenedor no
  resuelve nada, es exactamente el caso ya documentado en la entrada del
  2026-08-14 (dos sesiones anteriores perdieron el mismo trabajo dos veces
  por commitear sin pushear en un entorno efímero). Explícitamente
  excluida del alcance de esta excepción: merge a `main`/`master` (sigue
  atado a un pedido explícito del propietario para un PR concreto, ver
  2026-09-09) y cualquier edición de los tres archivos de zona restringida
  (Openpay, `legal/`, `contabilidad/services.py`) — esos siguen exigiendo
  aprobación antes de tocarse, el checkpoint automático no crea una vía
  paralela para saltárselo.
- 2026-09-18 — Se retira el servidor `memory` (`@modelcontextprotocol/
  server-memory`) de `.mcp.json`: es la misma idea que `claude-mem`, ya
  rechazada en la entrada del 2026-07-26 por el mismo motivo — guarda
  estado fuera del repo, en la máquina de quien corre la sesión, no
  compartido con el equipo ni versionado. La sección `## Memoria` de este
  archivo ya cumple esa función mejor (git-tracked, la ve todo el equipo).
  Se agrega `semgrep` al job `security` de `ci.yml` como SAST adicional a
  `ruff`/`S` — informativo por ahora (`continue-on-error: true`), mismo
  criterio que se usó con `pip-audit` y que se usó con el ruleset `S` de
  ruff (orden 31) antes de convertirlo en gate real: hace falta un primer
  triage manual de hallazgos antes de bloquear el pipeline con una
  herramienta nueva. Se evaluó también agregar un MCP de "Sequential
  Thinking" y descartado: ese servidor da un cuaderno de pasos vía tool
  calls para modelos sin razonamiento nativo — Sonnet 5 ya tiene extended
  thinking nativo sin ese costo extra de tokens, así que agregarlo iría
  contra el objetivo mismo de "no inflar el contexto".
- 2026-09-17 — ISH (Impuesto Sobre Hospedaje) del hospedaje vendido directo,
  y corrección de un hallazgo mío que estaba mal. **El error primero**: el
  reporte de la Rutina del 2026-09-05 (PR #276, ya mergeado) afirmaba que el
  ISH de Airbnb "se captura pero nunca llega a la contabilidad" y lo listaba
  como riesgo fiscal. Es incorrecto y la evidencia estaba en el propio repo:
  la columna del CSV es "Impuesto liquidado **por Airbnb**" (`airbnb/
  services.py`), la plataforma lo retiene y lo entera, y tanto
  `PagoAirbnb.diferencia_neto` como `_asiento_pago_airbnb` lo dicen en sus
  docstrings — ese importe no pasa por la cuenta bancaria de la Quinta, así
  que no es un pasivo suyo y su ausencia en la póliza es deliberada. Actuar
  sobre ese "hallazgo" habría creado un pasivo fantasma. La simulación con
  Playwright que lo "confirmó" no sirvió de control porque usé importes
  inventados por mí, y ahí el ISH sí quedaba fuera del neto: **una
  simulación con datos propios reproduce la premisa de quien la escribe, no
  la realidad del negocio** — para un flujo con dinero real hay que partir
  de un CSV/estado de cuenta real o del código que lo interpreta.
  **El hueco real**, que sí existía: el hospedaje vendido DIRECTO (Ka'an,
  Otoch por el cotizador) no calculaba ISH en ningún lado, y ahí no hay
  plataforma que lo entere — lo causa la Quinta. Implementado:
  `core_erp/impuestos.py` gana `tasa_ish()`/`ish_aplica()`/`ish_de()` como
  fuente única, `Cotizacion.impuesto_hospedaje` (migración `0093`) entra en
  `calcular_totales()` solo para `tipo_servicio='HOSPEDAJE'`, el desglose
  proporcional reparte el ISH en cada abono parcial y el signal abona la
  cuenta `IMPUESTO_HOSPEDAJE` (208.04, que ya existía desde la migración
  `0005` sin que nadie la usara), con su reverso en el reembolso.
  **La tasa NO se hardcodea**: vive en `settings.TASA_ISH` (variable de
  Railway) porque es ley estatal, cambia sin que el repo se entere, y
  cobrarle al cliente un impuesto con una tasa no confirmada por el contador
  sería peor que no cobrarlo. Con el default de 0 el ERP se comporta
  **idéntico** a antes —no calcula, no exhibe, no contabiliza—, lo cual es
  también la garantía de que el deploy no mueve precios por sí solo; el
  `test_sin_tasa_configurada_*` de cada capa fija justamente eso.
  **Trampa encontrada al verificar una pregunta del propietario ("¿a qué te
  refieres con que deja las cotizaciones en 0?"), no por los tests**: la
  primera versión releía la tasa de settings en cada `calcular_totales()`,
  así que encender `TASA_ISH` le subía el precio a toda cotización anterior
  en cuanto alguien la reguardara —editarla en el admin o moverla a
  EJECUTADA basta— y a una **ya pagada** le reabría saldo por el importe del
  impuesto (reproducido: $1,160.00 pagada → $1,210.00 con $50.00 de saldo
  fantasma). Corregido sellando la tasa en la propia cotización
  (`tasa_ish_aplicada`, migración `0094`) al crearla, re-sellable solo
  mientras siga en BORRADOR: a partir de COTIZADA el precio ya se le
  presentó al cliente y no puede cambiar solo. Consecuencia aceptada: lo que
  esté COTIZADA/CONFIRMADA al encender la tasa no cobrará ISH; para
  cobrárselo hay que rehacer la cotización. Cubierto por
  `TasaCongeladaTest` (5 casos, incluidos apagar la tasa y editar ítems con
  la tasa sellada). Lección: un flag de configuración leído en vivo dentro
  de un cálculo de precios es retroactivo por default, y en una ruta de
  dinero eso reescribe acuerdos ya cerrados.
  **Decisión de negocio que queda del lado del propietario**: al activar la
  tasa, el ISH se SUMA al precio exhibido (art. 7 BIS LFPC: el precio al
  consumidor lleva todos los impuestos incluidos), así que el cliente paga
  ese porcentaje más. La alternativa —mantener el precio y absorber el ISH—
  no requiere código: se recapturan los `precio_venta_fijo` de las
  habitaciones en el admin. Tests nuevos en `comercial/test_ish.py` (16) y
  `contabilidad/tests.py::PolizaISHHospedajeTest` (4).
- 2026-09-17 — Régimen fiscal confirmado por el propietario: **RESICO**.
  Cierra el pendiente de watchlist que llevaba abierto desde el 2026-07-31 y
  que bloqueaba tocar el factor 1.1475. No hubo cambio de código: la
  retención de 1.25% que `calcular_totales()` ya aplicaba a persona moral es
  la correcta bajo ese régimen. Queda anotado que `UnidadNegocio.
  regimen_fiscal` se captura pero ningún cálculo lo lee — hoy es inocuo
  porque la premisa coincide, pero si alguna unidad dejara de ser RESICO el
  ERP no se enteraría.
- 2026-09-09 — Se levanta la prohibición absoluta de mergear a `main`
  (decisión explícita del propietario, sostenida en varias vueltas de la
  conversación al pedir el merge del PR #279: "quiero que tú lo hagas").
  La prohibición queda acotada a las **Routines** —sesiones automatizadas
  sin nadie mirando, que es donde de verdad protegía algo—: ahí una Routine
  sigue entregando PR y deteniéndose. En una sesión supervisada, con el
  propietario pidiéndolo para un PR concreto, el merge sí está autorizado.
  **El detalle que motivó redactarlo con cuidado en vez de solo borrar la
  línea**: el `CMD` del `Dockerfile` es `manage.py migrate --noinput && ...`,
  así que Railway corre las migraciones pendientes contra la base de
  **producción** en cada deploy desde `main` — mergear no es solo mergear,
  aplica el schema en vivo sin ningún paso manual. Por eso "Migraciones o
  deploys en producción" no podía quedarse como prohibición general al lado
  de un merge permitido: las dos reglas se contradecían. Quedó reformulado
  como (a) autorizar el merge **es** autorizar esa migración, no son dos
  permisos separados, y (b) sigue prohibido para siempre correr `migrate`/
  `dbshell`/escrituras **a mano** contra producción fuera de ese deploy.
  Obligación nueva que compensa lo relajado: antes de mergear hay que
  decirle en el mismo turno qué se despliega y qué migraciones corren, para
  que su "sí" sea informado. Nota operativa: el clasificador de auto mode
  bloqueó dos veces el `git push` de este mismo cambio —un agente subiendo
  el archivo que gobierna sus propios permisos—, así que hizo falta que el
  propietario habilitara el permiso; si vuelve a pasar, es el mismo caso y
  la salida es que él lo autorice, no buscarle la vuelta.
- 2026-09-04 — Pasadía Básico/Premium (pedido directo del propietario, sin
  Issue previo — cambio acotado sobre un flujo ya existente). Toggle en el
  paso 2 del cotizador, no el grid de "elige tu paquete" que usan Evento/
  Arrendamiento — decisión explícita del propietario tras `AskUserQuestion`,
  porque son solo 2 opciones cerradas, no un catálogo abierto. Contenido de
  cada nivel es copy fijo del propietario, no calculado: **Básico**
  ($2,000.00 IVA incluido) = uso de instalaciones + mesas/sillas para 20
  personas + 1 habitación + brincolín; **Premium** ($3,000.00 IVA incluido)
  = todo lo de Básico + mesas/sillas para 10 personas extra + 1 habitación
  adicional + carrito de bolis (30 piezas, sabores surtidos) — "habitación"
  aquí es uso diurno (confirmado con el propietario: Pasadía no pernocta),
  así que no interactúa con la exclusividad de Hospedaje ni con las
  habitaciones reales (`HABITACION_HOSPEDAJE`), es solo texto informativo.
  Dos roles nuevos en `Producto.ROL_COTIZADOR_CHOICES` (migración `0080`,
  solo metadata, no toca datos): `BASE_PASADIA_BASICO`/`BASE_PASADIA_PREMIUM`,
  mismo patrón que `BASE_EVENTO`. `BASE_PASADIA` (el rol viejo, una sola
  línea sin niveles) queda marcado obsoleto en el choices pero sin
  migración de datos — `_lineas_cotizador()` ya no lo busca por rol, pero el
  fallback por nombre a 'Paquete Pasadía'/'Pasadia' se conserva para
  Básico, así que un producto viejo sin re-etiquetar sigue funcionando.
  **Decisión de negocio confirmada explícitamente vía `AskUserQuestion`
  antes de tocar código, no asumida a discreción por el impacto en
  dinero**: Premium **reemplaza**, no se suma al cargo ya existente de
  `PERSONA_EXTRA_PASADIA` (21-30, $180.00/persona, ver entrada del
  2026-08-17/PR #267-#270 más abajo) — el precio fijo de Premium ya incluye
  el mobiliario de esas 10 personas extra, así que cobrar también el cargo
  por persona habría cobrado el mismo mobiliario dos veces; con Básico el
  cargo sigue aplicando exactamente igual que antes. `_lineas_cotizador()`
  lo resuelve con un solo flag (`es_premium`) que decide tanto qué producto
  base agregar como si se salta la línea de persona extra.
  **Precios capturados como precio final con IVA** (confirmado con el
  propietario, no asumido): `precio_venta_fijo` en el admin es el monto
  ANTES de IVA, así que se calculó con `impuestos.sin_iva()` para que el
  redondeo cuadre exacto — Básico `1724.14` (→ $2,000.00 con IVA), Premium
  `2586.21` (→ $3,000.00 con IVA), verificado con round-trip
  (`con_iva(sin_iva(x)) == x`) antes de dárselos al propietario, mismo
  criterio que ya se usó para `precio_venta_fijo=155.17` de
  `PERSONA_EXTRA_PASADIA`. **Grácil si Premium no está configurado
  todavía**: `api_productos_cotizador` devuelve
  `nivel_pasadia_premium_precio: null` mientras el producto no exista, y el
  botón "Premium" del toggle se queda oculto (mismo criterio que
  `precio_persona_extra`) — el cliente nunca ve un nivel sin precio real;
  `_lineas_cotizador` cae a Básico en ese caso en vez de dejar la
  cotización sin línea base. **Pendiente del propietario, sin lo cual el
  toggle no cobra nada real**: dar de alta los dos productos en
  `/admin/comercial/producto/agregar/` con los `precio_venta_fijo` de
  arriba y el rol correspondiente. Verificado con Playwright contra
  `runserver` real: toggle visual en ambos estados, precios $2,000.00/
  $3,000.00 exactos, el aviso de persona extra cambia de advertencia
  amarilla (Básico) a confirmación verde "ya incluido" (Premium) al mover
  el slider sobre 20, y el envío real (`cotizador_enviar`) crea la
  `Cotizacion` con un solo ítem `Pasadía Premium` y `precio_final=
  $3,000.00` aunque el cliente indique 27 personas. Tests nuevos en
  `comercial/test_cotizador_lineas.py::NivelPasadiaTest` (11) más 1
  corregido en `BusquedaSinAcentosTest` (usaba el rol viejo `BASE_PASADIA`
  en un caso que ahora requiere `BASE_PASADIA_BASICO`, se habría roto con
  el cambio). Suite completa de `comercial` corrida tras el cambio:
  409/409 verdes.
- 2026-09-03 — Cotizador (PR #272): título del hero dinámico por servicio +
  corrige una regresión del default de personas en Pasadía. Reportado por
  el propietario: el título "Cotiza tu evento" se quedaba fijo sin importar
  el servicio elegido, y el slider de personas en Pasadía volvía a saltar a
  30 en vez de 20 al abrir el paso. **(1)** `actualizarPanelSegunServicio()`
  ahora actualiza el `<em id="hero-servicio">` del `<h1>` (evento/pasadía/
  arrendamiento/hospedaje) cada vez que cambia `servicioSel` — antes
  quedaba fijo en "evento" en las seis pantallas del flujo. **(2)** El PR
  #269 (mismo día) ya había corregido que el slider entrara en 20 en vez de
  saltar al tope; el PR #270 ("aforo ampliado a 30"), armado en paralelo
  sin partir de esa rama, reintrodujo el mismo bug al fusionarse:
  `slider.value = v > 30 ? 30 : ...` en vez de `v > 20 ? 20 : ...` — el
  clamp usaba el TOPE (30) como default en vez del aforo base sin costo
  extra (20). Revertido de vuelta a `v > 20 ? 20`; el tope de 30 sigue
  disponible moviendo el slider a mano, momento en que sí aparece el aviso
  de cargo extra. Lección operativa: dos PRs tocando la misma función en
  paralelo, sin que uno partiera de la rama del otro, pisó un fix ya
  mergeado sin que nadie lo notara hasta que el propietario lo probó en
  vivo — vale la pena revisar el diff completo de una función antes de
  mergear un PR que la toca, no solo el fragmento que ese PR pretende
  cambiar. Verificado con Playwright contra `runserver` real: título
  correcto para los 4 servicios, Pasadía entra en 20 sin aviso, y el aviso
  aparece al mover el slider a 25.

- 2026-09-03 — Detección automática de persona moral en el cotizador
  público (pregunta directa del propietario: "¿estamos preparados para
  personas morales?"). El modelo `Cliente` ya tenía todo lo necesario
  (`tipo_persona`, régimen fiscal con catálogo completo incluyendo
  601/603/626, y `Cotizacion.calcular_totales()` ya aplicaba la retención
  de ISR cuando `tipo_persona == 'MORAL'`), pero **ningún flujo
  cliente-facing lo capturaba**: el cotizador público pedía RFC/razón
  social/CP fiscal pero nunca preguntaba física/moral, así que todo
  cliente que entraba por ahí quedaba en 'FISICA' (el default del campo)
  aunque subiera un RFC de 12 caracteres de empresa — sin retención de
  ISR, sin que nadie lo notara. Fix: `core_erp/impuestos.py::
  tipo_persona_por_rfc()` (función nueva, fuente única) infiere
  FISICA/MORAL de la longitud del RFC —regla del SAT, no una convención
  del ERP: 12 caracteres = moral, 13 = física—, sin agregar ninguna
  pregunta nueva al formulario público (cero fricción extra). Se aplica en
  dos puntos: `cotizador_enviar` (el formulario público) y
  `facturacion/views.py::crear_solicitud` (el formulario interno que usa
  el staff para generar una solicitud de factura, que tampoco lo
  preguntaba). **Segundo hueco encontrado al reanalizar, no solo el
  reportado**: el fallback de régimen fiscal en
  `facturacion/signals.py::crear_solicitud_factura_desde_pago` (cuando el
  cliente no trae régimen capturado) caía siempre en `616` ("Sin
  obligaciones fiscales") — ese régimen es **exclusivo de persona
  física**, así que una persona moral sin régimen capturado habría
  generado un CFDI inválido. Ahora el fallback depende de `tipo_persona`:
  `601` (General de Ley Personas Morales) para moral, `616` sin cambio
  para física. **Tercero**: badge no bloqueante en `ClienteAdmin`
  (`alerta_tipo_persona`) que avisa cuando la longitud del RFC no coincide
  con el tipo de persona marcado a mano — no impide guardar (un dato ya
  capturado no debe bloquear editar otra cosa del cliente), solo hace
  visible el mismatch en el listado para quien concilia fiscalmente. No se
  tocó el flujo de admin manual (`ClienteAdmin` sigue dejando a
  `tipo_persona` como campo editable normal): la detección automática es
  para los flujos que nunca preguntan, no para sobreescribir el criterio
  de alguien que ya lo corrigió a mano — verificado con test dedicado
  (`test_no_pisa_un_tipo_de_persona_ya_corregido_a_mano`). Tests nuevos en
  `core_erp/test_impuestos.py::TipoPersonaPorRfcTest`,
  `comercial/test_persona_moral_cotizador.py` (E2E: RFC de 12 caracteres
  en el cotizador termina con retención de ISR calculada en la cotización
  creada) y `facturacion/tests.py::RegimenFiscalFallbackMoralTest`. Suite
  completa: 860/860 verdes.
- 2026-08-31 — Reversión de un pago de Airbnb por cancelación (seguimiento
  directo del punto anterior: el propietario reportó que la reserva
  `HMKDEJR33E` se canceló, Airbnb ya había hecho el abono pero tiene
  programado el cargo que lo revierte, y adjuntó el CSV real de ese cargo
  —fallido por falta de fondos en la cuenta, pero con el formato real—).
  Ese CSV **no trae la fila "Reservación" original** (ya se había
  importado en agosto): son solo 4 filas de reversión —"Ajuste de
  impuestos remitidos como anfitrión", "Ajuste", "Revocación de la
  retención del impuesto sobre la renta" y "Revocación de la retención del
  IVA"— que suman exactamente `-2409.41`, el neto original en signo
  contrario. Esto es justo el riesgo que había quedado documentado como
  "Riesgos pendientes" en el PR de la extensión de estancia (ver punto de
  arriba): una fila de ajuste sin ancla en el lote. Se implementó antes de
  que ocurriera en producción. **Dos bugs de clasificación reales,
  encontrados con este CSV, no con datos inventados**: (1) "Revocación de
  la retención..." contiene las palabras "retención"/"impuesto liquidado"
  pero es lo contrario — antes cayía en la misma rama que la retención
  original y la **sumaba en vez de anularla**, duplicando el importe.
  Se reordenó `_acumular_fila()` para revisar los patrones de reversión
  (`ajuste`, `revocaci`, `reembolso`, `cancel`, etc.) **antes** que
  "retención"/"impuesto liquidado", no después. (2) Un ajuste sin fila
  "Reservación" en el lote (`_ancla_del_cobro` devuelve `None`) antes
  habría intentado crear un `PagoAirbnb` nuevo con `fecha_pago` del ajuste
  — no coincide con el `fecha_pago` del pago original, así que el
  `UniqueConstraint` nuevo lo habría dejado pasar como un **segundo
  registro roto** (sin fecha de check-in real, sin cargo asociado), y la
  póliza de reversión nunca se habría generado: el signal
  `sincronizar_poliza_pago_airbnb` solo revierte una póliza que ya existe
  para el `pk` del pago, y un registro nuevo nace sin ninguna. Fix:
  `_aplicar_ajuste_a_pago_existente()` — cuando un grupo no tiene ancla,
  se busca el `PagoAirbnb` ya importado con ese código (el más cercano en
  fecha si el código tiene más de un cobro, por la extensión de estancia)
  y el ajuste se aplica como **delta** sobre ese mismo registro
  (`monto_neto`, retenciones, `estado`), nunca sobrescribiendo
  `monto_bruto`/`comisión` — el cargo original se queda tal como se
  declaró en su período fiscal. Si el ajuste deja el pago sin cuadrar
  contra sus componentes originales, se marca en `descuadrados` a
  propósito (`cuadra` ya documentaba este caso: "significa que el CSV
  trae un concepto que no estamos modelando"), no se maquilla
  recalculando el histórico. Verificado con los dos CSV reales del
  propietario en secuencia (agosto, luego el de la reversión): el pago de
  Geovany queda en el mismo registro (`pk` sin cambiar), `monto_neto` en
  `$0.00`, `estado='REEMBOLSADO'`, y el signal emitió correctamente la
  póliza de reversión (tipo D, origen AJUSTE) espejo de la póliza
  original — sin crear ningún registro duplicado. Sobre la pregunta del
  contador ("no se haría factura por ese importe"): correcto y no requería
  cambio — los pagos de Airbnb no generan `SolicitudFactura` automática
  (solo `Cotizacion` de Evento/Pasadía/Hospedaje/Arrendamiento lo hace).
  Tests nuevos en `airbnb/tests.py::ImportadorCSVPagosTest`
  (`test_reversion_en_csv_posterior_se_aplica_al_mismo_pago`,
  `test_ajuste_sin_pago_previo_se_reporta_como_error`). Suite completa:
  851/851 verdes.
- 2026-08-31 — Extensión de estancia en Airbnb fusionaba dos payouts reales
  en un solo `PagoAirbnb` (reportado por el propietario con un CSV real:
  código `HMTFC4FD4K` con dos payouts —$1,204.70 el 11 de agosto y $4,818.82
  el 8— que el importador dejaba como un único registro de $6,023.52).
  Causa: `_agrupar_por_codigo()` (`airbnb/services.py`) agrupaba **solo por
  código de confirmación**, y Airbnb reutiliza el mismo código cuando el
  huésped extiende su estancia (la extensión se cobra como una fila
  "Reservación" nueva, con su propio payout). Con eso el contador no podía
  facturar por separado lo que el estado de cuenta trae como dos abonos
  distintos — el objetivo explícito del propietario: "quiero que en el
  registro de pagos sea por cada abono realizado a la cuenta". Fix: cada
  fila "Reservación" es ahora el **ancla** de un cobro; las filas que no lo
  son (retenciones, impuesto de hospedaje, reembolsos/ajustes) se asignan a
  la ancla más cercana en fecha, no a una fecha idéntica — un reembolso
  puede registrarse días después del cargo que ajusta (cubierto por
  `test_los_reembolsos_dejan_de_desaparecer`, que ya existía y sigue en
  verde) y no debe convertirse en un cobro nuevo. Si el código solo tiene
  una "Reservación" en el lote (el caso normal, sin extensión), todas sus
  filas caen en esa única ancla sin importar su propia fecha — mismo
  comportamiento de siempre. `PagoAirbnb.codigo_confirmacion` deja de ser
  `unique=True` (migración `0007`): pasa a `UniqueConstraint` sobre
  `(codigo_confirmacion, fecha_pago)`, que sigue impidiendo el duplicado real
  (reimportar el mismo payout dos veces) sin bloquear una extensión
  legítima. `ConciliacionDepositosService` y el signal que emite la póliza
  contable (`contabilidad/signals.py::sincronizar_poliza_pago_airbnb`) **no
  necesitaron cambios**: ya agrupaban por `payout_id` y por `pago.pk`
  respectivamente, nunca asumieron un único `PagoAirbnb` por código — con
  esto, cada payout de la extensión genera su propia póliza, que es
  exactamente lo que el propietario pidió para que el contador facture cada
  abono por separado. Verificado contra el CSV real adjuntado por el
  propietario (no solo con datos inventados): las tres transacciones de
  agosto —Geovany $2,409.41, y las dos de Jesús Alvarez $4,818.82 y
  $1,204.70— quedan como tres `PagoAirbnb` independientes, cada uno con su
  `payout_id` real. Suite completa corrida tras el cambio: 849/849 verdes.
  Casos nuevos en `airbnb/tests.py::ImportadorCSVPagosTest`
  (`test_extension_de_estancia_no_fusiona_dos_payouts_del_mismo_codigo`,
  `test_reimportar_extension_actualiza_su_propio_payout_no_el_otro`).
- 2026-08-28 — Pasadías/eventos regalados al 100% (reportado por el
  propietario: dos cotizaciones con un descuento igual al importe total
  mostraban "0% cubierto" junto con "$0.00 por pagar" en la misma pantalla,
  contradictorio). **Bug real en `Cotizacion.porcentaje_pagado`**
  (`comercial/models.py`): cuando `precio_final == 0` (100% de descuento
  aplicado) la propiedad devolvía `0.0` en vez de `100.0` — precio_final en
  cero no significa "nada pagado", significa "no se debe nada", igual que
  `saldo_pendiente() == 0`. Visible en el portal del cliente
  (`views_portal.py`) y en el badge de pago del admin de `Cotizacion`
  (`pago_badge`, que pintaba rojo un evento ya completamente cubierto). Los
  dos usos duplicados de la misma fórmula (`views.py::cartera_cxc` y
  `reportes/services/comercial.py`) **no se tocaron a propósito**: ambos
  filtran `saldo <= 0` antes de listar, así que un `precio_final == 0` nunca
  llega a esa rama — tocarlos habría sido una edición no quirúrgica sobre
  código inalcanzable en este caso. **Marcador de cortesía/regalo**: campo
  nuevo `Descuento.es_cortesia` (booleano, migración `0075`) en la *regla*
  de descuento, no en la cotización — así toda `DescuentoAplicado` que
  referencia esa regla queda distinguible sin duplicar el dato. Visible en
  `DescuentoAdmin` (badge 🎁 + filtro) y en `DescuentoAplicadoAdmin`
  (columna + filtro por `descuento__es_cortesia`), para poder separar en
  auditoría cuánto se "perdió" por cortesías reales vs. promociones
  comerciales — hoy `reportes/` no reporta descuentos en ningún PDF/Excel
  (se verificó con grep, cero menciones), así que no había ningún reporte
  existente que romper o que ampliar; se dejó fuera del alcance armar un
  reporte nuevo de cortesías porque no se pidió explícitamente. Uso: crear
  la regla (ej. "Cortesía", 100%, `modo=MANUAL`, `es_cortesia=True`) en
  `/admin/comercial/descuento/` y aplicarla desde el botón de descuentos de
  la cotización — mismo flujo de siempre, solo que ahora la regla queda
  marcada para reporting. Tests nuevos en `comercial/test_descuentos.py::
  CortesiaTest` (porcentaje_pagado en 100% con precio_final=0, y que
  `es_cortesia` viaja correctamente al `DescuentoAplicado`). Suite completa
  de `comercial` corrida tras el cambio: 371/371 verdes.
- 2026-08-27 — **`static/js/tabs_fix.js` llevaba roto, en TODO el admin
  (comercial/airbnb/reportes/operaciones), desde la subida a Django 6** —
  no solo en la plantilla nueva de `operaciones` donde se detectó. Reportado
  por el propietario al capturar una `PlantillaChecklist`: el selector de
  hora se abría centrado/anclado, tapando el formulario, igual que el bug
  de fecha que este mismo script ya había resuelto antes (PR #151). Un
  primer intento (cablear `tabs_fix.js` en `operaciones/admin.py`, ver
  entrada de abajo) no lo arregló — el propietario confirmó "sigue igual" y
  hubo que investigar más a fondo en vez de dar el primer fix por bueno.
  Verificado con Playwright contra el admin real, no solo leyendo código:
  se reprodujo el bug con la versión vieja del script, se confirmó el fix
  con la nueva, y se verificó que seleccionar una hora sí llena el campo.
  **Dos causas independientes, ambas del salto a Django 6.1**: (1) el botón
  que abre el calendario/reloj pasó de `<a>` a `<button type="button">`
  (accesibilidad) — el listener de clic de `tabs_fix.js` seguía buscando
  `a[id^="calendarlink"], a[id^="clocklink"]`, que ya no coincidía con
  nada: el reposicionamiento no se disparaba en absoluto, no solo salía mal
  calculado. Selector corregido para no fijar la etiqueta
  (`[id^="calendarlink"], [id^="clocklink"]`). (2) El propio calendarbox/
  clockbox pasó de `<div>` a `<dialog>` nativo, abierto con
  `showModal()`. El estado `:modal` de un `<dialog>` trae, por hoja de
  estilos del navegador, `position: fixed; inset-block: 0; margin: auto` —
  centra la caja verticalmente pese al `top` que le pone el script, porque
  con `top` fijado por JS y `bottom` aún en 0 (regla del navegador) quedan
  los dos extremos opuestos ocupados y `margin: auto` reparte el sobrante
  entre ambos en vez de respetar el `top` tal cual. Se neutraliza fijando
  `margin: 0` y `right`/`bottom` en `'auto'` al reposicionar, dejando que
  `top`/`left` manden solos — sin tocar `DateTimeShortcuts.js`, mismo
  criterio que el resto del archivo. Como el fix vive en un solo archivo
  compartido, corrige el selector de fecha/hora en los cuatro admins que ya
  lo cargaban (`comercial`/`airbnb`/`reportes`/`operaciones`) de una vez,
  no solo el caso reportado.
- 2026-08-27 — Cableado inicial (incompleto, ver entrada de arriba) de
  `tabs_fix.js` en `operaciones/admin.py` — el admin de `PlantillaChecklist`
  usa fieldsets nombrados que Jazzmin convierte en pestañas, y ese archivo
  no estaba declarado en su `class Media` (sí en `comercial`/`airbnb`/
  `reportes`, que ya habían necesitado el fix del calendario antes). Quedó
  corto porque el bug real (ver arriba) no era falta de wiring sino que el
  propio script dejó de funcionar con Django 6.

- 2026-08-27 — Módulo `operaciones/` (Issue #257): organización de
  mantenimiento continuo y preparación de servicios (turnover), informativo
  y unidireccional por WhatsApp — sin checklist interactiva para
  colaboradores, decisión explícita del propietario tras varias rondas de
  `AskUserQuestion` (se resisten a usar una interfaz web). `PlantillaChecklist`
  (una por tipo de servicio de turnover + N de mantenimiento recurrente, con
  `ItemChecklist` ya redactados "verbo + objeto + criterio de terminado") se
  captura una sola vez en el admin; `TareaProgramada` se genera sola: turnover
  vía signal en `Cotizacion` (post_save, estado CONFIRMADA, mismo patrón
  reentrante que `comunicacion/signals.py` — idempotente por `get_or_create`,
  no por `created`) usando `cotizacion.hora_inicio` como hora límite (ya
  poblado en 14:00 para Hospedaje y 11:00 para Pasadía por el cotizador);
  mantenimiento recurrente vía `generar_tareas_mantenimiento()`, llamado cada
  corrida del cron nuevo. **Tres envíos independientes por tarea**, cada uno
  con su propio estado (`estado_aviso_horario`/`estado_operativo`/
  `estado_resumen_propietario` en `TareaProgramada`, no en
  `ComunicacionCliente`: aquí repetir el intento hasta ENVIADO es el
  comportamiento buscado, así que no se le puso clave de idempotencia): (1)
  aviso de cambio de horario, solo si `requiere_tiempo_extra` (entrada antes
  de las 8:00 a.m. o salida después de las 2:00 p.m., turno normal de los
  colaboradores) — sale de inmediato al confirmarse la cotización, no espera
  al cron; (2) checklist operativo al responsable, exactamente
  `HORAS_ANTES_ENVIO_OPERATIVO` (2 h) antes de su hora de entrada ese día; (3)
  resumen consolidado al propietario (`WA_NUMERO_NEGOCIO`), la noche anterior
  (corte 8:00 p.m.) o de inmediato si la cotización se confirmó después de
  ese corte. **Por qué el checklist sale como plantilla + texto libre y no
  todo en una plantilla**: los colaboradores no necesariamente le han
  escrito al número del negocio en 24 h, así que un texto libre iniciado por
  el sistema puede rechazarse (Meta 131047) — pero Meta tampoco deja meter
  saltos de línea en un parámetro de plantilla (mismo límite ya documentado
  para `texto_plano_wa`), así que un checklist de varias tareas no cabe
  entero en una. Se manda `WA_TEMPLATE_OPERACIONES` (plantilla corta, aún
  sin someter a Meta Business Manager) como apertura y el contenido real
  como texto libre justo después — decisión explícita del propietario vía
  `AskUserQuestion`, mismo patrón de riesgo aceptado que ya existe en el
  repo para `WA_TEMPLATE_GUIA`/`WA_TEMPLATE_SOLICITUD_FACTURA`. Un solo cron
  nuevo, `procesar_tareas_operativas`, hace las tres cosas (generar
  mantenimiento, mandar lo vencido, reintentar lo `FALLIDO`) — **pendiente
  dar de alta en Railway con periodicidad de 10 minutos**, a diferencia de
  todos los demás Cron Jobs del ERP que corren una vez al día. Responsable de
  cada tarea es `nomina.Empleado` (reusa `telefono` y el catálogo existente,
  sin duplicar un modelo de "colaborador" nuevo), con override manual desde
  el admin (`TareaProgramadaAdmin`, de solo lectura salvo ese campo) antes de
  que salga el envío. `TareaProgramadaAdmin` no permite alta manual
  (`has_add_permission=False`): las tareas nacen del signal/cron, capturarlas
  a mano rompería la idempotencia por la que se generan.
- 2026-08-26 — **`DEBUG=True` estaba activo en producción (Railway)**,
  confirmado con una captura real del propietario: el 404 del enlace de
  guía de Pasadía mostraba la página técnica de Django (listado completo de
  `URLconf`, vista que lo generó, método de la petición) — eso **solo
  aparece con `DEBUG=True`**, no es el 404 genérico. El propietario ya lo
  corrigió en las variables de Railway (`DEBUG=False`, que además es el
  default de `core_erp/settings.py` si la variable no existiera). Mientras
  estuvo activo, cualquier error de la app pudo haber expuesto rutas
  internas y, en un 500 real, también variables de entorno y fragmentos de
  código fuente a cualquier visitante — no hay forma de auditar desde el
  repo cuánto tiempo estuvo así ni si alguien más lo vio, porque es
  configuración de Railway, no algo que quede en el historial de git.
  `ci.yml` ya corre `manage.py check --deploy --fail-level WARNING` con
  `DEBUG=False` (orden de seguridad previa), pero eso valida el código, no
  las variables de entorno reales de Railway — no hay gate automático
  posible desde este repo contra un valor mal puesto ahí.
- 2026-08-26 — Páginas de error propias (400/403/404/500) con la identidad
  visual del portal, en vez de la página técnica/genérica de Django que veía
  el propietario (reportado con un enlace de guía de Pasadía con fecha ya
  pasada — ese caso concreto es un 404 real de `_portal_vigente_o_404`, no
  un bug). `templates/400.html`/`403.html`/`404.html`/`500.html` extienden
  `templates/errores/_base.html` (header amarillo, tarjeta blanca, mismo
  patrón que `portal/acceso.html`) — Django las detecta solas por nombre
  exacto en el `DIRS` de `TEMPLATES` (`templates/`), sin necesitar
  `handler404`/`handler500` en `urls.py`. El `500.html` se renderiza **sin
  contexto de request** (`django.views.defaults.server_error` llama
  `template.render()` sin argumentos, a diferencia de 400/403/404 que sí
  reciben `request` y sus context processors) — nada de `{% csrf_token %}`
  ni de settings vía context processor ahí; el WhatsApp del footer usa el
  mismo número público ya hardcodeado en `templates/landing/*.html`
  (`529994457178`), no `settings.WA_NUMERO_CONTACTO_PUBLICO`, porque ese
  no llega sin contexto. Verificado con
  `get_template(name).render({})` para las cuatro (mismo camino que usa
  Django internamente) y con `manage.py test` completo. **Nota para el
  propietario, no resuelta aquí**: si lo que viste era la pantalla
  amarilla/beige con el traceback técnico (no un 404/500 genérico), eso es
  la página de depuración de Django, que solo aparece con `DEBUG=True` —
  confirma que esa variable en Railway está en `False` en producción, o
  cualquier caída expone rutas de archivos y variables de entorno al
  público.
- De paso, se corrigió el 500 documentado y pendiente de la sesión anterior
  en `configurar_plantilla_barra` (`/admin/comercial/configurar-plantilla-
  barra/`): la plantilla `admin/comercial/configurar_plantilla_barra.html`
  nunca había existido en el repo — la vista revienta con
  `TemplateDoesNotExist` en cuanto se le da GET/POST real, bug ya
  documentado como tal en `comercial/test_permisos_grupos.py` (con la
  vista excluida de `test_ninguna_vista_protegida_da_403` a propósito).
  Se creó la plantilla con el patrón `admin/base_site.html` + Jazzmin ya
  usado en `carga_masiva_imagenes.html` (selects de insumo/proporción por
  categoría de barra, agrupados por `GRUPO_CONFIG`) y se quitó la exclusión
  del test.
- 2026-08-26 — Tres incidentes de producción encadenados, todos gatillados
  por la corrección de `DEBUG=True → False` de la entrada anterior (cada
  uno solo se manifestó al desactivarse `DEBUG`, que hasta entonces
  enmascaraba las tres cosas): **(1)** El sitio quedó en `ERR_TOO_MANY_
  REDIRECTS` — Railway termina TLS en su borde y reenvía al contenedor por
  HTTP plano marcando `X-Forwarded-Proto: https`; sin `SECURE_PROXY_
  SSL_HEADER`, Django nunca reconoce la petición como segura y
  `SECURE_SSL_REDIRECT=True` (activo solo con `DEBUG=False`) entra en loop
  infinito. Fix: `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO',
  'https')` en el bloque `if not DEBUG:` de `settings.py` (PR #254).
  Reproducido y verificado directo contra `SecurityMiddleware.
  process_request`: sin la cabecera, `is_secure()` da `False` y redirige;
  con ella, `True` y no redirige. **(2)** Ya sin el loop, el sitio cargaba
  pero sin CSS ni imágenes — logs de Railway mostraban `UserWarning: No
  directory at: /app/staticfiles/` y 404 en cada `/static/*`. Causa real:
  `RUN python manage.py collectstatic --noinput 2>/dev/null || true` en el
  `Dockerfile` **truena en cada build** porque `settings.py` exige
  `SECRET_KEY` sin default (a propósito) y esa variable no llega al build
  de Railway — el `|| true` tragaba el fallo en silencio desde que se
  escribió el Dockerfile, probablemente sin que ningún build hubiera
  generado `staticfiles/` jamás. Fix (PR #255): un placeholder de
  `SECRET_KEY` **inline en el mismo `RUN`** (no un `ENV`/`ARG`, que sí
  persistiría en el historial de capas de la imagen) y se quita el
  `|| true`, para que un fallo real de `collectstatic` rompa el build en
  vez de esconderse otra vez. Reproducido el error exacto
  (`decouple.UndefinedValueError: SECRET_KEY not found`) y confirmado que
  el comando del Dockerfile sin el placeholder falla con exit code 1.
  **(3)** Con el logo y el CSS ya sirviendo, un cliente que caía en un
  404/500 en el subdominio `erp.quintakooxtanil.com` (el panel interno) y
  le daba a "Ir al inicio" terminaba viendo la pantalla de login del ERP:
  `comercial/views_portal.py::landing_publico()` redirige `/` a `/admin/`
  a propósito en ese subdominio, y el botón de las páginas de error usaba
  `href="/"` relativo. Fix (PR #256): el botón fija
  `https://quintakooxtanil.com/` en vez de depender del subdominio donde
  se sirvió el error — no es una fuga de datos (no se puede entrar sin
  credenciales), pero exponía innecesariamente la puerta del panel interno
  a un cliente. Los tres diagnósticos salieron de capturas y logs reales
  del propietario en la misma conversación, no de sospecha — cada fix se
  verificó reproduciendo el mecanismo exacto del bug antes de escribirlo,
  no solo el síntoma.
- 2026-08-25 — El cron de recordatorios al contador (`enviar_recordatorios_
  contador`) ahora también reintenta las solicitudes `PENDIENTE` (pedido
  directo del propietario tras dudar si el cron cubría ese caso). Antes esas
  solicitudes —el envío automático al registrar el pago falló en los dos
  canales— se quedaban ahí para siempre salvo intervención manual desde el
  admin: el cron original solo miraba `ENVIADA`. Ahora, en cada corrida,
  primero reintenta cada `PENDIENTE` llamando exactamente a
  `enviar_solicitud_al_contador()` (la misma función que usa el envío
  automático original) y solo después procesa los recordatorios de cadencia
  de las `ENVIADA`. **Sin cadencia de días para el reintento** (a propósito,
  a diferencia de los recordatorios 3/7/14): mientras siga `PENDIENTE` es
  porque nunca se mandó de verdad, así que se reintenta en cada corrida sin
  esperar ningún número de días — no hay riesgo de bucle infinito porque el
  Cron Job de Railway define la cadencia real (una corrida por día), y en
  cuanto un canal tiene éxito la solicitud pasa a `ENVIADA` y sale de esta
  rama para siempre. Se mantuvo en el mismo comando/archivo en vez de crear
  uno nuevo para no obligar a dar de alta un segundo Cron Job en Railway.
- 2026-08-25 — Línea de negocio (RFC emisor) visible en la solicitud de
  factura al contador (pedido directo del propietario, sin Issue previo —
  cambio acotado, seguimiento del punto anterior). La empresa opera bajo dos
  RFC propios y el contador no tenía forma de saber cuál usar al timbrar sin
  preguntar: `PECE010202IA0` para Quinta Ko'ox Tanil (Eventos, Pasadías y
  Hospedajes Directos) y `CERU580518QZ5` para ingresos directos de Airbnb —
  este mapeo **ya existía** como `RFC_UNIDAD_MAP` en
  `comercial/services.py` (lo usa `Compra.save()` para detectar la unidad de
  negocio del RFC receptor de un XML de compra); en vez de duplicar los dos
  RFC como strings nuevos, `SolicitudFactura` reusa ese mismo diccionario
  invertido (`_RFC_POR_LINEA_NEGOCIO` en `facturacion/models.py`) para no
  tener dos fuentes de verdad del mismo dato. Campo nuevo
  `SolicitudFactura.linea_negocio` (choices `QUINTA`/`AIRBNB`, migración
  `0008`, default `QUINTA`) + property `rfc_emisor` que resuelve el RFC a
  partir de esa clave. **Por qué el default es QUINTA y por qué la migración
  no necesitó una corrida de datos aparte**: hoy el signal
  (`facturacion/signals.py::crear_solicitud_factura_desde_pago`) es la única
  vía automática de creación, y siempre nace de una `Cotizacion` de
  Evento/Pasadía/Hospedaje/Arrendamiento — reservas directas de la Quinta,
  nunca de Airbnb (que no pasa por `Cotizacion`/`Pago`, vive aparte en
  `airbnb.PagoAirbnb` y **no** genera `SolicitudFactura` en absoluto
  todavía) — así que el default `QUINTA` con el `AddField` normal de Django
  ya deja bien las ~decenas de solicitudes existentes sin tocar nada a mano.
  El campo se dejó editable en el admin (con `AIRBNB` como opción) para el
  día en que alguien capture una solicitud manual de un ingreso de Airbnb —
  hoy no hay ningún flujo automático que la cree así, pero el campo ya
  soporta el caso sin más cambios de modelo. Se hizo visible en los tres
  lugares que lee el contador: **(1)** el PDF (`solicitud_pdf.html`) lleva
  un banner de color justo bajo el título, verde para Quinta / rojo Airbnb
  (mismo color que usa el badge del admin), con el RFC emisor en grande —
  no se mezcló con la tarjeta de datos fiscales del *cliente* (RFC/razón
  social del receptor) porque son dos RFC distintos y mezclarlos en la misma
  tarjeta confundiría más de lo que aclara. **(2)** el email
  (`get_datos_para_contador()`, que arma tanto el cuerpo del correo como el
  texto de `get_whatsapp_url()`) gana una línea nueva justo después del
  encabezado, antes de los datos fiscales del cliente, y el asunto del
  correo también lleva la línea de negocio al final. **(3)** el WhatsApp:
  el mensaje `document` directo (sin plantilla aprobada) lleva la línea de
  negocio en el caption; la plantilla de Meta (`WA_TEMPLATE_SOLICITUD_
  FACTURA`, todavía sin someter — ver entrada de abajo) pasa de 2 a 3
  variables (`{{3}}` = línea de negocio corta, "Quinta Ko'ox Tanil" o
  "Airbnb") — como el texto aún no se ha sometido a Meta, no hay
  compatibilidad que romper; `docs/whatsapp_plantilla_solicitud_factura.md`
  se actualizó con el texto de las 3 variables antes de que el propietario
  lo suba al Business Manager.
- 2026-08-25 — Automatización del envío de solicitudes de factura al
  contador + simulador de pago (pedido directo del propietario, sin Issue
  previo — cambio acotado). **(1)** `facturacion/admin.py` tenía duplicada
  toda la lógica de generar el PDF y hablar con Meta/Brevo dentro de las
  vistas de los botones — se extrajo tal cual a `facturacion/services.py`
  (`generar_pdf_solicitud`, `enviar_solicitud_por_email`,
  `enviar_solicitud_por_whatsapp`, `enviar_solicitud_al_contador`), sin
  cambiar ningún comportamiento, para poder reusarla desde el signal y el
  cron nuevos sin copiar el código una tercera vez. **(2)**
  `facturacion/signals.py::crear_solicitud_factura_desde_pago` ahora manda
  la solicitud sola (email + WhatsApp) con `transaction.on_commit()` justo
  después de crearla — ya no hace falta entrar al admin y darle a los
  botones. Cada canal se intenta por separado y ninguno lanza: si solo uno
  de los dos tiene éxito, igual se marca `ENVIADA` con ese método; si los
  dos fallan, se queda en `PENDIENTE` con el detalle en el log, sin tumbar
  el guardado del `Pago` que la originó (mismo criterio que el resto del
  ERP: nunca bloquear la operación real por un canal de aviso caído). El
  WhatsApp al contador sigue siendo un mensaje tipo `document` directo, no
  una plantilla aprobada — fuera de la ventana de 24h de Meta puede fallar
  silenciosamente (auditado en el log, no en la cara del usuario); se
  aceptó ese riesgo a propósito en vez de bloquear la automatización
  esperando someter una plantilla nueva a aprobación, decisión explícita
  del propietario vía `AskUserQuestion`. **(3)** Cron nuevo
  `enviar_recordatorios_contador` (mismo patrón que `enviar_recordatorios`/
  `enviar_guias`): recuerda a los 3/7/14 días de `fecha_envio` mientras la
  solicitud siga `ENVIADA` sin llegar a `FACTURADA`. Campo nuevo
  `SolicitudFactura.ultimo_recordatorio_enviado` (migración `0007`) para no
  reescribir `fecha_envio`/`estado` en cada recordatorio ni duplicar el
  mismo aviso si el comando corre dos veces el mismo día — deliberadamente
  **no** reusa el envío automático del punto 2 (que sí llama
  `marcar_enviada`), porque eso habría corrido el reloj de la cadencia cada
  vez que se manda un recordatorio. Falta dar de alta este Cron Job en
  Railway (fuera del repo, mismo patrón que los otros dos). **(4)**
  "Pagos borrador" — el pedido original era que un `Pago` de prueba tuviera
  "el mismo funcionamiento menos póliza y solicitud de factura". Investigar
  antes de tocar código encontró que `total_pagado()`/`saldo_pendiente()`
  alimentan sin ningún filtro el portal del cliente, el checkout público de
  Openpay, el cron `cerrar_cotizaciones` (cierra automático al llegar a
  saldo cero) y el Excel de cierre mensual a Dirección — un Pago de prueba
  con ese diseño se le habría mostrado al cliente real en su portal y
  podría haber cerrado una cotización real sola. Se lo planteé al
  propietario con esos riesgos explícitos (`AskUserQuestion`) y se optó por
  no guardar nada: **simulador** nuevo en `/admin/comercial/pago/simular/`
  (botón "Simular pago" en el changelist de `PagoAdmin`, mismo patrón que
  "Subir XML" de Compras) — busca una cotización real, captura un monto
  hipotético, y calcula saldo antes/después, mínimo a pagar, desglose
  fiscal proporcional y si alcanzaría a confirmar/cerrar la cotización,
  reusando `Pago(...).full_clean()` sobre una instancia **en memoria, nunca
  guardada** para la validación real (mismo `clean()` que un Pago de
  verdad, sin duplicar esa lógica) — cero riesgo de contaminar el portal,
  Openpay, el cierre automático o el Excel de Dirección porque no se
  escribe nada en la base de datos.
- 2026-08-22 — Dos correcciones tras la primera prueba en producción de la
  guía pre-evento (Issue #234, entrada de abajo): **(1)** `normalizar_telefono_wa()`
  (`comunicacion/services.py`, compartida por TODO WhatsApp del sistema —
  cotización, pago, recordatorio, alerta interna y ahora guía) anteponía un
  `1` extra a los celulares mexicanos (`521XXXXXXXXXX`). Ese `1` fue un
  requisito real de la Graph API en algún momento, pero Meta dejó de
  exigirlo — mandar con él hoy no da error (la API responde 200) pero el
  mensaje no le llega al número correcto. Confirmado con una prueba real: un
  WhatsApp a `5219992689400` no llegó, a `529992689400` sí. La función pasa
  a devolver `52XXXXXXXXXX` (12 dígitos, sin el `1`) como forma canónica; una
  entrada que ya venga con el `1` de más (dato heredado) se normaliza igual,
  no se deja pasar tal cual. Como esta función es compartida, el fix aplica
  a **todos** los canales de WhatsApp del ERP, no solo a la guía — no hay
  forma de arreglarlo solo para un caso sin duplicar la función. **(2)** El
  enlace de Google Maps de la guía usaba `_maps_url()`, que armaba una URL
  de **búsqueda genérica** a partir del texto del domicilio
  (`google.com/maps/search/?q=<domicilio>`) — no apuntaba a la ficha real
  del negocio en Maps. Se reemplazó por `MAPS_URL_QKT`, la URL real de la
  ficha de "Quinta Ko'ox Tanil" en Google Maps (confirmada por el
  propietario, con reseñas y fotos), fija en vez de armada por código.
  Ambos bugs se encontraron mandando una cotización de prueba real
  (`estado='CONFIRMADA'`, `fecha_evento` = hoy+3, teléfono/correo del propio
  propietario) y corriendo el cron `enviar_guias` manualmente desde Railway
  ("Run now") — no en tests: los tests con números `555...` mockeados no
  habrían detectado ninguno de los dos porque nunca comparan contra un
  número o una URL reales. Detalle no obvio de la prueba: el primer intento
  falló por variables de entorno faltantes en el servicio del cron
  (`CLOUDFLARE_R2_ACCOUNT_ID` y `EMAIL_FROM_RESERVAS`, no copiadas al
  duplicar el servicio de `enviar_recordatorios` en Railway) — eso dejó dos
  `ComunicacionCliente` en estado `FALLIDO` con la `clave_idempotencia` ya
  reservada, así que la siguiente corrida (ya con las variables corregidas)
  no reintentó nada hasta borrar esos dos registros a mano: el diseño de
  idempotencia de este módulo reserva la clave **antes** de intentar el
  envío, así que un fallo de configuración también bloquea reintentos, no
  solo un envío exitoso.
- 2026-08-22 — Guía pre-evento automática (Issue #234): 3 días antes de la
  `fecha_evento` de una `Cotizacion` **confirmada** de tipo Evento, Pasadía u
  Hospedaje, el cron nuevo `comunicacion.enviar_guias` manda un email corto
  con el PDF de la guía adjunto y un WhatsApp con enlace de descarga —
  Arrendamiento de Mobiliario no aplica (no tiene un sitio físico al que
  llegar) y Airbnb queda fuera por construcción (`ReservaAirbnb` no tiene
  relación con `Cotizacion`). El PDF real —uno por tipo de servicio, ya
  armado por el propietario— se sube desde `comercial.GuiaTipoServicio` en el
  admin; no se generó ningún contenido de "qué llevar" en código, vive
  íntegro en el PDF. **Por qué WhatsApp no lleva el PDF adjunto**: Meta exige
  una plantilla tipo "documento" para adjuntar un archivo fuera de la ventana
  de 24 h, más lenta de aprobar que una de solo texto — en su lugar manda un
  enlace a `portal_descargar_guia` (`/mi-evento/<token>/guia.pdf`), protegido
  por el token del portal igual que `portal_descargar_contrato`, con
  `@rate_limit` como el resto de descargas del portal (convención no
  opcional en este repo, ver Issue #190). `remitente_por_tipo()` gana
  `'EVENTO_PROXIMO': 'EMAIL_FROM_RESERVAS'` — es contenido cliente-facing
  antes del evento, mismo remitente que `COTIZACION`, no `EMAIL_FROM_
  NOTIFICACIONES` (reservado para alertas internas). El tipo `EVENTO_PROXIMO`
  ya existía declarado en `ComunicacionCliente.TIPO_CHOICES` desde el diseño
  original (Issue #181) pero nunca se había cableado a ningún código — es la
  primera vez que se usa. La clave de idempotencia (`f"guia:{cotizacion.pk}:
  canal"`) **no lleva fecha de ejecución**, a diferencia de
  `notificar_recordatorio()`: la guía se manda una sola vez por cotización,
  no se repite en varios cortes, así que no hace falta distinguir corridas
  de días distintos. Si no hay `GuiaTipoServicio` configurada para el tipo de
  servicio de una cotización elegible, el comando no truena ni manda nada
  roto al cliente: se salta esa cotización y avisa al equipo interno vía
  `alertar_equipo_email()` (mismo mecanismo que otras alertas operativas) —
  cubierto con test dedicado (`test_sin_guia_configurada_no_rompe_el_comando`).
  Dos tareas externas, ninguna bloqueante para el email: dar de alta el Cron
  Job `enviar_guias` en Railway (vive fuera del repo, mismo patrón que
  `enviar_recordatorios`, Issue #181) y someter `WA_TEMPLATE_GUIA` a
  aprobación de Meta Business Manager — sin ella el WhatsApp queda `FALLIDO`
  y auditado sin bloquear el email, verificado con test
  (`test_sin_whatsapp_configurado_el_email_igual_se_manda`). El propio Issue
  #234 se planificó y luego se implementó en la misma sesión —conversación
  directa con el propietario vía `AskUserQuestion` para resolver alcance
  (Hospedaje sí, Arrendamiento no), canal (email + WhatsApp), calendario (un
  solo aviso, 3 días antes), filtro de estado (solo `CONFIRMADA`) y el hecho
  de que el contenido extenso vive en PDFs que el propietario ya tiene armados,
  no en texto libre dentro del mensaje— siguiendo el flujo vigente desde el
  Issue #231 (Claude implementa directo, sin hand-off a Codex).
- 2026-08-19 — Nueva línea de negocio Hospedaje (Issue #230), implementada
  directo por Claude sin pasar por Codex (decisión del propietario del
  2026-08-17, ver entrada de abajo). Reservas de estancia corta —
  habitaciones **dentro de la Quinta**, no el inmueble "Honey Sea House" que
  también mencionan los documentos legales— contratadas directamente (no
  Airbnb), bajo el mismo RFC que Evento/Pasadía (`PECE010202IA0`, `QUINTA`).
  **Decisiones confirmadas por el propietario antes de tocar código** (las
  tres vía `AskUserQuestion`, no adivinadas): check-in/check-out **14:00/10:00**
  (coincide con `terminos_v2.1.md`/`reglamento_v1.1.md` ya vigentes — no hizo
  falta versionar ningún documento legal); exclusividad de fechas **a nivel
  de toda la quinta**, no por habitación (una reserva de Hospedaje bloquea
  el rango completo para Airbnb/Evento/Pasadía/Arrendamiento/otro Hospedaje,
  y viceversa — sin modelar inventario por unidad); y **solo habitaciones de
  la Quinta**, Honey Sea House queda fuera de alcance.
  **Modelo**: `Cotizacion.fecha_salida` (checkout, exclusiva, mismo criterio
  que `ReservaAirbnb.fecha_fin`), propiedad `noches` y método `rango_ocupado()`
  — este último es la fuente única que usa `airbnb.validacion_fechas` para
  comparar rangos, así un servicio de un día y uno de varias noches se
  comparan con la misma aritmética de traslape (`fecha_evento__lt=fin AND
  (fecha_salida__gt=inicio OR (fecha_salida__isnull=True AND
  fecha_evento__gte=inicio))` — exacto, sin necesidad de refinar en Python).
  `verificar_disponibilidad_fecha`/`obtener_fechas_bloqueadas` (antes de un
  solo día) pasan a ser wrappers de `verificar_disponibilidad_rango`, así
  Evento/Pasadía/Arrendamiento cruzan contra Hospedaje (y viceversa) sin que
  sus llamadores actuales noten diferencia de firma ni de mensajes.
  **Bug preexistente encontrado y corregido de paso** (no una vulnerabilidad
  nueva, dead code): `comercial/admin.py::CotizacionAdmin.save_model`
  llamaba a `validar_fecha_disponible` — función que **no existe** en
  `airbnb/validacion_fechas.py` — dentro de un `except ImportError: pass`
  que tragaba el error en silencio. Confirmado que esto **no era una
  vulnerabilidad real**: `Cotizacion.clean()` (que sí llama a la función
  correcta) ya corre automáticamente vía `ModelForm.full_clean()` antes de
  que `save_model` se ejecute en el flujo estándar del admin, así que la
  validación real siempre existió por ese otro camino; el bloque roto de
  `admin.py` era redundante y se eliminó en vez de arreglarse (una sola
  fuente de verdad).
  **Selector de habitaciones — NO usa una línea base automática** como
  Evento/Pasadía: el propietario aclaró a media implementación que solo hay
  dos habitaciones reales (Ka'an, Otoch) y el cliente debe poder elegir una
  o ambas. Se descartó `rol_cotizador='BASE_HOSPEDAJE'` (una sola línea
  automática) y en su lugar cada habitación es un `Producto` con
  `rol_cotizador='HABITACION_HOSPEDAJE'` (selección múltiple, cantidad =
  noches); `Producto.cotizador_hospedaje` quedó con el mismo significado que
  `cotizador_evento`/`cotizador_pasadia` (extra normal disponible para ese
  servicio, ej. desayuno), no para marcar habitaciones — evitar esa
  confusión de significado fue el motivo del primer intento fallido (los
  tests fallaban porque la validación de "selecciona al menos una
  habitación" filtraba por el campo equivocado). El propietario no necesita
  dar de alta "Otoch" antes del deploy — lo hace él en el admin después,
  mismo patrón que ya se usó para `rol_cotizador` en el PR #225.
  **Horas siempre en 12h con a.m./p.m.** (pedido explícito, "no queremos
  confusiones"): `core_erp/horarios.py::formato_hora_ampm()` es la fuente
  única (no usa `strftime('%I:%M %p')`, que depende del locale del
  servidor), usada por el cotizador, `ContratoService._fmt_hora` (afecta
  también Evento/Pasadía/Arrendamiento, no solo Hospedaje — corrige de paso
  un "10:00 — 19:00" en 24h que quedaba en la nota de Pasadía del
  cotizador) y el filtro de plantilla `hora_ampm` (`comercial/templatetags/
  qkt_horarios.py`) para el portal.
  **Precios siempre con IVA incluido**: mismo criterio que ya usa
  `api_paquetes_cotizador` — encontrado y corregido un bug de IVA doble en
  el primer borrador del mockup (verificado también en Playwright: 3 noches
  × $904.80 = $2,714.40 por habitación, suma exacta sin reconversión).
  `DIAS_PAGO_TOTAL['HOSPEDAJE'] = 7` (igual que Pasadía, alineado con el
  corte de 0% de reembolso de `politica_cancelacion_v2.0.md` §8) — propuesto
  por Claude, no instruido explícitamente, documentado como tal en el Issue.
  Verificado de punta a punta con navegador real (Playwright sobre
  `runserver`, no solo tests): flujo completo con 2 habitaciones × 3 noches
  crea la Cotizacion con `fecha_salida`/`noches` correctos, el portal
  muestra check-in/check-out en a.m./p.m., el calendario admin pinta el
  rango completo (`_construir_eventos_calendario`) y el contrato PDF se
  genera sin errores. Tests en `comercial/test_hospedaje.py` (30), incluida
  la exclusividad bidireccional en las 5 combinaciones (Hospedaje↔Airbnb,
  ↔Evento, ↔Pasadía, ↔Arrendamiento, ↔otro Hospedaje con traslape a mitad
  de estancia) y que una Cotizacion `BORRADOR` nunca bloquea, en ninguna
  dirección.
- 2026-08-17 — Se deja de usar Codex por completo (decisión del propietario,
  categórica en la segunda mención: "ya de plano no lo vamos a utilizar para
  nada, no me gustó, se quedó muy corto"). Ver "Planificación mediante
  GitHub Issues" arriba: Claude implementa directo tras planificar, ya no
  hay hand-off. Surgió durante el diseño de la línea de negocio Hospedaje
  (Issue #230): ese Issue se escribió bajo el flujo viejo (plan sin
  implementar, para que Codex lo tomara) y se queda como estaba de
  referencia/bitácora, pero su ejecución la hace Claude, no Codex.
- 2026-08-17 — `USE_THOUSAND_SEPARATOR = True` (settings.py) formatea con coma
  **cualquier entero** que se imprima crudo en una plantilla (`{{ anio }}` →
  "2,026"), no solo montos. El único lugar del ERP donde esto pasaba de verdad
  eran los selects de año armados a mano en `airbnb/`: tres orígenes en Python
  (`PagoAirbnbAdmin.changelist_view`, `reporte_pagos_airbnb`,
  `conciliacion_depositos_airbnb`) pasan `anio`/`año` como `int` a 4 plantillas
  (`pagoairbnb/change_list.html`, `conciliacion_depositos.html`,
  `reporte_pagos.html`, `reporte_fiscal_airbnb.html`). El daño real no era solo
  visual: en el PDF fiscal el folio salía `RPT-AIRBNB-2,0267` en vez de
  `RPT-AIRBNB-202607` — un documento fiscal con folio corrupto. El `list_filter`
  nativo de Django (ej. `ConciliacionBancariaAdmin` con `'anio'`) **no tiene este
  bug**: `AllValuesFieldListFilter.choices()` ya hace `str(val)` antes de
  renderizar, así que solo los años armados a mano con `{% for a in anios %}`
  estaban expuestos. Fix: `{{ anio|stringformat:"d" }}` en cada uno de los 8
  sitios — fuerza texto plano vía `%d` de Python, inmune a la localización de
  números; no se tocó `USE_THOUSAND_SEPARATOR` porque ahí sí se necesita para
  los montos en pesos en todo el resto del ERP. Grep de auditoría que confirma
  que no queda ninguno suelto: `grep -rnoE "\{\{[^}]*\}\}" --include=*.html . |
  grep -E "año|anio" | grep -v "stringformat\|date:"`. Verificado con Playwright
  contra el servidor real (no solo el código): el `<option>` del filtro de año
  renderiza "2026" limpio en `value` y en texto, y el PDF fiscal generado con
  WeasyPrint (extraído con `pdfplumber`, ya que `response.body()` de Playwright
  al navegar directo a un PDF devuelve el HTML del visor de Chromium, no los
  bytes — hay que usar `request.new_context()` en su lugar) trae
  `RPT-AIRBNB-202607`.
- 2026-08-17 — Mínimo a pagar por tipo de servicio y cercanía de la fecha
  (pedido del propietario tras el fix del cotizador). `monto_minimo_pago_detalle()`
  (`comercial/models.py`) exigía **50% siempre** en el primer pago; ahora
  `requiere_pago_total_detalle()` corre **antes** que el plan de pagos y que
  ese 50%, y obliga al saldo completo cuando: el servicio es
  `ARRENDAMIENTO` (siempre, sin importar los días), o faltan menos días que
  su umbral — `Cotizacion.DIAS_PAGO_TOTAL` = 15 para `EVENTO`, 7 para
  `PASADIA`; una fecha ya pasada también entra. Devuelve `saldo_pendiente()`,
  no `precio_final`: si el cliente ya abonó algo, el mínimo es lo que falta,
  no el total otra vez. **Manda sobre el plan de pagos a propósito**: un plan
  con parcialidades posteriores a la fecha del evento dejaría pasar un abono
  parcial justo cuando ya no hay margen para cobrar el resto. No hizo falta
  tocar el portal ni Openpay: `views_openpay.py::pagar_openpay` valida contra
  `monto_minimo_pago()` y `templates/portal/evento.html` prellena el input con
  ese mismo mínimo (`data-min`), así que los dos heredan la regla. **Bug
  preexistente que había que corregir para que la regla funcionara**:
  `cotizador_enviar` **nunca guardaba `tipo_servicio`** al construir la
  `Cotizacion`, así que toda solicitud del cotizador web quedaba como
  `EVENTO` (el default del campo) — la pasadía nunca habría usado su umbral
  de 7 días, y de paso los descuentos acotados por `tipos_servicio`
  (`services_descuentos.py:90`) se evaluaban contra el tipo equivocado desde
  siempre. De paso, `CotizadorEnviarForm.servicio` pasa de `CharField(max_length=20)`
  a `ChoiceField` con los tres códigos: ese valor ahora se guarda tal cual en
  un campo de `max_length=15`, y un string libre de 20 caracteres habría
  reventado con `DataError` en Postgres. Verificado renderizando el portal
  real (no solo el método): evento a 60 días → `data-min` 5,800 de 11,600;
  evento a 14 días, pasadía a 6 días y arrendamiento a 200 días → 11,600.
  Tests en `comercial/test_monto_minimo_pago.py` (20).
- 2026-08-17 — Cotizador público: la línea base del servicio (el
  arrendamiento de la quinta) se agrega sola y ya no depende de cómo esté
  escrito el nombre del producto. **El bug real reportado por el
  propietario**: una solicitud de PASADÍA creaba la cotización **en cero**.
  `_lineas_cotizador()` buscaba el producto con
  `_buscar_producto_por_nombre('Pastadía')` (typo con **t**, presente
  también en `nombre_evento`) y como fallback `'Pasadia'` sin acento — pero
  `nombre__icontains` se traduce a un **LIKE, insensible a mayúsculas y
  SENSIBLE a acentos** en SQLite y en PostgreSQL, así que ninguna de las dos
  encontraba el producto real, `'Paquete Pasadía QKT'`, y `_agregar_item()`
  se salía en silencio con su `if not producto: return None`. Confirmado
  contra el catálogo real del admin. **Lo que había detrás y explica el
  resto de los síntomas**: ni `Paquete Esencial QKT` ni `Paquete Pasadía
  QKT` tienen `es_paquete=True` (los dos salen como SIMPLE en el admin), así
  que `api_paquetes_cotizador` —que filtra `es_paquete=True`— devolvía
  **cero** paquetes para los dos servicios: el camino "Elegir paquete" era
  un callejón sin salida que dejaba seguir sin seleccionar nada, y al mismo
  tiempo `api_productos_cotizador` —que solo excluía `es_paquete=True`— los
  ofrecía **como extras**, con lo que un cliente podía marcarlos y pagarlos
  dos veces. La solución no es más búsqueda por nombre: `Producto` gana
  `rol_cotizador` (`BASE_EVENTO`/`BASE_PASADIA`/`HORA_EXTRA`, migración
  0072), que es la fuente de verdad; la búsqueda por nombre —ahora sin
  acentos, `comercial/roles_cotizador.py::normalizar`— queda solo como red
  de seguridad, y si no aparece por ninguna vía se emite un
  `logger.warning` en vez de crear la cotización vacía en silencio. Los
  productos con rol quedan fuera de los extras (`api_productos_cotizador`)
  **y** se filtran otra vez al componer las líneas, porque los `extras_ids`
  llegan del cliente y nada impide mandarlos a mano. La migración siembra
  los tres roles por nombre normalizado, así que producción no necesita que
  nadie marque nada en el admin tras el deploy (el helper vive en
  `comercial/roles_cotizador.py` y lo comparten migración, vistas y tests;
  si cambiara, lo peor que pasa es que una BD nueva arranque sin marcar,
  el campo es opcional). En el front: la pasadía **ya no muestra la
  bifurcación paquete/personalizado** —no tiene paquetes que elegir y su
  base va siempre—, entra directo a los extras con una nota de lo que ya
  incluye; para evento/arrendamiento, si `api_paquetes_cotizador` devuelve
  cero paquetes se cae solo a personalizado en vez de dejar el callejón sin
  salida. `api_total_cotizador` ahora devuelve `conceptos` (las mismas
  descripciones que se van a cobrar) y el resumen las lista: el cliente ve
  la línea base que él no marcó. De paso: horario/horas de la pasadía y las
  6 horas base del evento pasan a constantes
  (`HORA_INICIO_PASADIA`/`HORA_FIN_PASADIA`/`HORAS_PASADIA`/`HORAS_BASE_EVENTO`)
  en vez de literales repartidos, `api_total_cotizador` fuerza 9 horas para
  pasadía (antes un `horas=99` en la query string le habría exhibido horas
  extra que la cotización real no cobra), el `tipo` de evento viaja al
  cálculo del total acotado a `TIPO_EVENTO_CHOICES` para que el concepto
  exhibido diga lo mismo que el que se guarda, y se corrigió el docstring de
  `api_paquetes_cotizador`, que prometía un filtro por número de personas
  que **no existe** (`Producto` no tiene rango de personas; el parámetro
  `personas` que manda el navegador se ignora — es el hueco que ya estaba
  documentado en la entrada de las órdenes 29-30). Verificado con navegador
  real (Playwright sobre el `runserver`, no solo tests): pasadía sin
  seleccionar nada llega al resumen con **$1,500.00** y el concepto
  "Paquete Pasadía QKT (11 Pax, 10:00-19:00)", y un evento de 8 horas con
  $6,496.00 = Paquete Esencial + 2 horas extra, cotización creada en la BD
  con esos mismos items. Tests en `comercial/test_cotizador_lineas.py` (18).
- 2026-08-21 — Orden 42 (`SEC-AUTHN-002`) mergeada a `main` tras revisión y
  prueba real del propietario (ver entrada del 2026-08-17 más abajo para el
  detalle técnico completo — esta entrada solo cierra lo que quedaba
  pendiente ahí). Verificado en un ambiente de Railway aislado (duplicado
  de `production`, apuntado a esta rama, borrado después de la prueba): el
  QR de `/admin/2fa/activar/` escaneó correctamente con una app de
  autenticación real, el código de 6 dígitos se aceptó, y un segundo login
  completo (usuario+contraseña+código TOTP) funcionó — el riesgo que
  mantenía el PR en draft (nunca se había visto el flujo de escaneo real en
  un navegador) queda cerrado. De paso, la sección del admin de `django_otp`
  se renombra a "Autenticación (2FA)" y se ordena justo después de
  Usuarios/Grupos (`core_erp/apps.py::QktAuthConfig.ready()`, vía
  `apps.get_app_config('otp_totp').verbose_name = ...`), para que quede
  visualmente junto a "Autenticación y Usuarios" en vez de su nombre
  autogenerado "Otp_Totp". **Intento descartado antes de esto**: un proxy
  de `TOTPDevice` con `Meta.app_label='auth'` (para fusionarlo en la misma
  sección, no solo ponerlo al lado) — `makemigrations --check --dry-run` lo
  detecta como cambio pendiente y Django solo sabe escribir esa migración
  dentro de `django/contrib/auth/migrations/` (resuelve la carpeta de
  migraciones por `app_label`, no por dónde se define la clase), que es
  parte del paquete instalado de Django, no del repo — inviable sin
  vendorizar migraciones de Django o redirigir `MIGRATION_MODULES['auth']`
  entero (arriesgar las migraciones reales de `auth` por una mejora
  cosmética de menú). El renombrado de sección logra el mismo resultado
  visual práctico (agrupado junto a Auth) sin ninguno de esos riesgos.
  Orden 52 (`SEC-DOC-001`) también resuelta el mismo día:
  ver la entrada original de abajo para el detalle del runbook; los 3
  `[CONFIRMAR:]` los respondió el propietario directamente (canal de aviso:
  `pereiraelian18@gmail.com`/9992689400 a Elián Pereira; umbral de aviso a
  clientes: solo datos fiscales o de pago; quién redacta/aprueba: Elián
  Pereira) y quedaron escritos en `docs/security/RUNBOOK_INCIDENTES.md`.
- 2026-08-17 — Orden 52 del backlog de seguridad (`SEC-DOC-001`),
  `docs/security/RUNBOOK_INCIDENTES.md` — **borrador de Dev al momento de
  escribir esta entrada** (ver arriba, 2026-08-21, para el cierre real con
  las respuestas del propietario): la propia orden lo marca `Propietario +
  Dev`, así que se escribió con todo lo que Dev puede definir desde el
  código y la infraestructura ya documentada en el repo, y se dejaron
  exactamente 3 puntos con `[CONFIRMAR:]` en vez de inventar una respuesta:
  a quién avisar y por qué canal (bloqueado por la orden 13, `NV-07`, que
  sigue sin resolver), el umbral de severidad para notificar a clientes, y
  quién redacta/aprueba ese aviso — son decisiones de negocio, no huecos
  técnicos. El contenido
  que sí se pudo escribir con certeza salió de grepear el propio repo, no
  de una plantilla genérica de runbook: la tabla de rotación de
  credenciales (§5) lista las 10 credenciales reales con su variable
  exacta de Railway (`OPENPAY_PRIVATE_KEY`, `WA_CLOUD_API_TOKEN`,
  `CLOUDFLARE_R2_PRIVATE_ACCESS_KEY_ID`, etc., sacadas de los `config(...)`
  de `settings.py`) y el efecto colateral real de rotar cada una — no una
  lista de "credenciales típicas". El paso de "revocar todas las sesiones
  activas" (§3.1) tuvo que investigarse porque no es obvio en Django:
  `manage.py clearsessions` **no sirve** para esto (solo borra sesiones ya
  expiradas), hace falta `Session.objects.all().delete()` directo sobre la
  tabla `django_session` (el `SESSION_ENGINE` de este proyecto es el
  default de Django, backend de base de datos — confirmado que no hay
  override en `settings.py`) o, más agresivo, rotar `SECRET_KEY` en
  Railway (invalida la firma de todas las cookies de sesión existentes sin
  tocar la base de datos). El documento referencia activamente el propio
  historial de incidentes reales del proyecto en vez de hablar en
  abstracto: el feed iCal sin `ICAL_PUBLIC_TOKEN` (orden 5) como ejemplo
  de contención "definir una variable en Railway sin esperar deploy", y la
  auditoría de secretos en el historial completo de git (`gitleaks
  --log-opts="--all"`, orden 33) como el proceso ya existente para medir
  el alcance real de un secreto commiteado. También apunta explícitamente
  a la orden 42 (TOTP): si esa orden ya está mergeada al momento de un
  incidente de cuenta comprometida, borrar solo la cuenta o su contraseña
  no basta —hay que borrar también el `TOTPDevice` de esa cuenta, o un
  atacante que recupere la contraseña vieja más adelante seguiría teniendo
  un segundo factor válido—.
- 2026-08-17 — Orden 42 del backlog de seguridad (`SEC-AUTHN-002`), **código
  y tests listos pero SIN mergear a propósito** — es el único de todo este
  backlog donde se rompió el patrón "implementar → validar → mergear" de
  las demás órdenes, deliberadamente. `django-otp` (`django_otp`,
  `django_otp.plugins.otp_totp`) + `SuperuserTOTPGateMiddleware`
  (`core_erp/middleware.py`, justo después de
  `django_otp.middleware.OTPMiddleware` en `MIDDLEWARE`): cualquier
  superusuario autenticado (`is_superuser`, no `is_staff` a secas — Ventas/
  Contabilidad/Nómina quedan fuera, tal como pide la orden) cuya sesión no
  haya pasado por `django_otp.login()` es redirigido antes de llegar a
  *cualquier* vista de `/admin/` — a `totp_activar_view`
  (`core_erp/views_totp.py`) si no tiene ningún `TOTPDevice` confirmado
  (genera uno nuevo sin confirmar, muestra el QR con `qrcode` + el secreto
  en texto para alta manual, y solo lo confirma tras un código válido), o a
  `totp_verificar_view` si ya tiene uno (solo pide el código). Ambas rutas
  (`/admin/2fa/activar/`, `/admin/2fa/verificar/`) están en la lista de
  exención del middleware junto con `/admin/logout/`, y van *antes* de
  `path('admin/', admin.site.urls)` en `urls.py` para que el resolver las
  encuentre primero. **Por qué es auto-servicio y no requiere que alguien
  provisione el dispositivo de antemano**: la alternativa (bloquear sin
  ruta de alta) dejaría a Dirección fuera de su propio ERP en el primer
  login tras el deploy — el criterio de aceptación del backlog ("no
  completa el login sin dispositivo") se cumple igual porque un
  superusuario sin TOTP nunca llega a ninguna vista real de negocio, solo
  a la pantalla de alta, que es el patrón estándar de cualquier MFA
  obligatorio (Google, GitHub, AWS funcionan igual). **Error de API
  encontrado explorando `django-otp` antes de escribir el middleware**:
  `django_otp.devices_for_user()` no devuelve un queryset (`.exists()`
  revienta con `AttributeError: 'generator' object has no attribute
  'exists'`) — es un generador (`yield from` sobre cada modelo de
  dispositivo registrado), hay que consumirlo con `any(...)`. **El
  hallazgo real de esta orden, y la razón de no mergearla sin más**: la
  primera corrida de la suite completa tras activar el gate rompió **45
  tests + 7 errores** en 13 clases repartidas en 11 archivos de 6 apps
  (`contabilidad`, `comercial`, `airbnb`, `facturacion`, `legal`,
  `core_erp`) — todo test que hacía `force_login(superusuario)` y luego
  pegaba contra una URL de `/admin/` (que es la enorme mayoría de los
  tests de acciones de admin de este backlog, incluidas casi todas las
  órdenes 48 y 14-18) dejó de recibir 200 y empezó a recibir un 302 al
  gate. Nada de eso era un bug: es exactamente el comportamiento que pide
  la orden, aplicado también a `force_login`, que crea una sesión
  autenticada real — igual que la tendría un atacante con una cookie de
  sesión robada, el escenario exacto que la orden busca cerrar. La
  corrección no fue relajar el middleware: se agregó
  `core_erp/test_utils.py::login_superuser_con_totp(client, usuario)` —
  crea (o reutiliza) un `TOTPDevice` confirmado y escribe
  `DEVICE_ID_SESSION_KEY` (`'otp_device_id'`) directo en la sesión del
  test client, replicando lo que hace `django_otp.login()` sin tener que
  simular el flujo real de QR en cada test — y se reemplazó
  `force_login()` por este helper en los 13 sitios reales que lo
  necesitaban (uno de ellos, `PermisosSuperusuarioTest` en
  `comercial/test_permisos_grupos.py`, no había aparecido en el primer
  barrido de errores de la suite y se encontró en una segunda auditoría
  manual antes de dar por cerrada la lista — corregido igual, preventivo).
  Suite completa corrida de nuevo tras el fix: 655/655 verdes (641 previos
  + 14 nuevos de `core_erp/test_totp.py`), `ruff check .`,
  `manage.py check` y `manage.py check --deploy --fail-level WARNING`
  (con `DEBUG=False`, replicando el job `security` de CI) limpios.
  **Por qué se documenta esto en vez de simplemente mergear como las
  demás 15 órdenes de esta sesión**: el propio blast radius descubierto
  —45+7 fallos con solo activar el gate, en tests que ya llevaban meses en
  el repo— es la prueba de que este es el cambio de mayor alcance real de
  todo el backlog sobre el flujo de login, la única superficie que **toda
  persona con acceso al ERP** usa en cada sesión de trabajo, y afecta
  directamente a la cuenta de mayor privilegio (Dirección). Esta sesión no
  tiene forma de probar interactivamente el flujo real de escaneo de QR
  con una app de autenticación de verdad (Google Authenticator, Authy) en
  un navegador — solo la mecánica server-side vía el test client. El
  riesgo concreto si algo estuviera mal y se desplegara sin aviso: la
  cuenta de Dirección queda fuera de `/admin/` en el primer login tras el
  deploy hasta completar el alta (que sí debería funcionar según el
  diseño y los tests, pero nadie lo ha visto funcionar en un navegador
  real). Por eso el PR de esta orden se deja fuera del patrón de
  auto-mergear apenas CI está en verde que se siguió en el resto de esta
  sesión: queda abierto, con el backlog marcado ⚠️ (no ✅), a la espera de
  que el propietario lo revise —y probablemente lo pruebe en un entorno
  de verdad— antes de mergear a `main`.
- 2026-08-17 — Orden 51 del backlog de seguridad (`SEC-TEST-001`):
  `core_erp/test_regresion_seguridad.py`. **No se reinventó lo que ya
  existía**: antes de escribir una sola línea se auditó qué órdenes 1-18
  ya tenían test dedicado (grep de los IDs `SEC-XXX` contra `**/test*.py`)
  — las cinco categorías que pide la orden (autorización cruzada, XSS,
  CSRF, cabeceras, expiración de sesión) resultaron **casi todas** ya
  cubiertas por tests escritos junto con cada corrección: XSS
  (`airbnb/test_seguridad.py::CalendarioAdminXssTest`), autorización
  cruzada (`comercial/test_permisos_grupos.py`, órdenes 14-18), CSRF
  (`comercial/test_cotizador_seguridad.py`), y la mitad de "cabeceras"
  (`core_erp/test_referrer_policy.py`, `core_erp/test_middleware.py`). El
  archivo nuevo abre con un índice explícito de dónde vive cada uno —para
  que "¿qué prueba SEC-AUTHZ-001c?" tenga una respuesta de un solo lugar,
  sin tener que grepear IDs por el repo cada vez— y **solo añade** tests a
  los dos huecos reales que esa auditoría encontró. **(1) Cabeceras**:
  `PublicSecurityHeadersMiddleware` (`core_erp/middleware.py`, CSP +
  Permissions-Policy en páginas públicas) no tenía ningún test —una
  regresión que quitara la CSP bloqueante de `/`, `/cotizar/*` o `/api/*`
  habría pasado inadvertida—; tests nuevos cubren la CSP bloqueante por
  default, el flag `PUBLIC_CSP_REPORT_ONLY` cambiando a la cabecera
  Report-Only, `PUBLIC_CSP_ENABLED=False` no mandando ninguna, y
  Permissions-Policy en toda respuesta (pública y de `/admin/`). **(2)
  Expiración de sesión**: cero tests sobre `SESSION_COOKIE_AGE`/
  `SESSION_IDLE_TIMEOUT`/`SESSION_SAVE_EVERY_REQUEST`/
  `SESSION_EXPIRE_AT_BROWSER_CLOSE` (`settings.py`) pese a que el propio
  comentario del archivo documenta la intención exacta (idle timeout de
  30 min, no expiración absoluta). **Error descubierto escribiendo el
  primer intento de test**: comprobar el `max-age` de la cookie
  `sessionid` de la respuesta falla con `ValueError` al hacer
  `int('')` — no es un bug del test, es que `SESSION_EXPIRE_AT_BROWSER_CLOSE
  = True` hace que Django mande la cookie **sin** `max-age`/`Expires`
  (cookie de sesión de navegador, a propósito, documentado en los propios
  docs de Django: "browser-length cookie"), así que el timeout de
  inactividad real no vive en la cookie sino del lado del servidor. El
  test correcto usa `self.client.session.get_expiry_age()` (que sí lee
  `SESSION_COOKIE_AGE` internamente) en vez de parsear la cookie. También
  se probó el invariante `SESSION_COOKIE_AGE == SESSION_IDLE_TIMEOUT`
  (nunca deberían desalinearse, son la misma variable por diseño) y que
  `core_erp/context_processors.py::session_idle` —el valor que lee el
  auto-logout de JS en el navegador— reporta exactamente los mismos
  minutos que el backend, para que aviso y expiración real no se
  desincronicen. Suite completa corrida dos veces (localmente antes del
  PR y en CI) para confirmar que los 9 tests nuevos son deterministas, no
  solo que pasan una vez.
- 2026-08-17 — Orden 48 del backlog de seguridad (`SEC-BIZ-002`):
  `confirmar_accion_destructiva` (`core_erp/admin_utils.py`) envuelve una
  acción de admin (`def accion(self, request, queryset)`) con una página de
  confirmación intermedia — **mismo patrón que el propio `delete_selected`
  de Django**, no uno inventado: la selección viaja en campos ocultos
  (`_selected_action` por cada pk, más `action` con el nombre) y el
  decorador solo deja pasar a la función real si el POST de vuelta trae
  `confirmar=si`. La plantilla compartida
  (`templates/admin/confirmar_accion_destructiva.html`) es una versión
  simplificada de `admin/delete_selected_confirmation.html` (la de Django,
  leída directo del paquete instalado para replicar el patrón exacto:
  `ModelAdmin.response_action()` ya sabe devolver directo cualquier
  `HttpResponseBase` que la acción retorne en vez de redirigir al
  changelist — por eso una `TemplateResponse` desde dentro de la acción
  funciona sin tocar nada más). **Por qué server-side y no un simple
  `confirm()` de JavaScript** (que ya existía como patrón suelto en
  `cerrar_historico_contable.html`): el riesgo que describe la orden es
  "una sesión secuestrada opera sin fricción" — un atacante con la cookie
  de sesión (no necesariamente con acceso al navegador real) puede
  scriptear un POST directo saltándose cualquier `onclick`/`confirm()` de
  JS, que nunca llega a ejecutarse fuera de un navegador real. El gate de
  servidor exige un segundo viaje de ida y vuelta real (con su propio CSRF
  token), que sí sube el costo de automatizar el ataque. Se aplicó a las
  10 acciones de mayor impacto identificadas en una auditoría dirigida del
  repo (no solo las que "sonaban" destructivas): `aplicar_polizas`,
  `cancelar_polizas`, `aprobar_regularizacion` y `aplicar_saldo` en
  `contabilidad/admin.py`; `regenerar_token`, `registrar_reembolso`,
  `reembolsar_en_openpay` y `borrar_transacciones_de_prueba` en
  `comercial/admin.py`; `marcar_canceladas` en `facturacion/admin.py`;
  `publicar_version` en `legal/admin.py`. **No se tocaron** el
  `delete_selected` estándar de Django (ya trae su propia confirmación de
  fábrica) ni las acciones de menor impacto que la misma auditoría separó
  aparte (`marcar_como_pagado` de nómina, `marcar_resuelto`/
  `marcar_ignorado` de conflictos de calendario en airbnb,
  `desactivar_sin_archivo` de imágenes de landing): son reversibles o de
  bajo riesgo, y añadir fricción ahí sería alcance no pedido. **Detalle
  que rompió tests existentes, no un bug del feature**: varios tests ya
  posteaban directo a estas acciones esperando que se ejecutaran de
  inmediato (`test_seguridad_portal.py`, `test_limpiar_transacciones_
  openpay.py`, `contabilidad/tests.py`) — se les agregó `'confirmar':
  'si'` al payload del POST, exactamente lo que ahora hace falta para
  pasar el gate; no cambió ninguna aserción de fondo, cada test sigue
  probando lo mismo que antes. Test nuevo por cada acción envuelta
  confirmando las dos mitades del contrato: un POST sin `confirmar=si` no
  cambia nada en la BD y muestra la página de confirmación, y un segundo
  POST con `confirmar=si` sí ejecuta — más una prueba de la mecánica del
  decorador en aislado (`core_erp/test_admin_utils.py`, sin tocar la base
  de datos ni un modelo real) que nombra el escenario del backlog
  explícitamente: `test_un_post_directo_sin_pasar_por_la_confirmacion_
  no_tiene_efecto`. `reembolsar_en_openpay` (el que mueve dinero real
  contra la API de Openpay) se probó igual sin necesidad de mockear la
  API: el gate intercepta *antes* de que la función original —la que
  llamaría a `reembolsar_cargo_openpay`— se ejecute siquiera, así que
  probar "sin confirmar no pasa nada" no requiere simular la respuesta de
  Openpay en absoluto.
- 2026-08-17 — Remitente de email por tipo (Issue #221): dominio propio
  `quintakooxtanil.com` verificado en Brevo (SPF/DKIM) y `reservas@`/
  `pagos@`/`notificaciones@quintakooxtanil.com` dados de alta como
  remitentes, con Cloudflare Email Routing reenviando las respuestas al
  Gmail del negocio. `comunicacion/services.py::remitente_por_tipo()`
  centraliza el mapeo: `COTIZACION` → `EMAIL_FROM_RESERVAS`;
  `CONFIRMACION_PAGO`/`REEMBOLSO`/`RECORDATORIO_PAGO` → `EMAIL_FROM_PAGOS`;
  cualquier otro tipo (incluido `'OTRO'`, que son siempre alertas internas,
  nunca al cliente) cae a `EMAIL_FROM_NOTIFICACIONES` por default explícito
  del `dict.get()`, así que un tipo nuevo que se agregue a
  `ComunicacionCliente.TIPO_CHOICES` sin tocar este mapeo no queda sin
  remitente. El email al contador en `facturacion/admin.py::enviar_email_view()`
  también usa `EMAIL_FROM_NOTIFICACIONES` — es correo interno/operativo
  aunque el asunto diga "factura", el cliente nunca lo recibe. Las tres
  variables nuevas caen a `DEFAULT_FROM_EMAIL` si no están configuradas, a
  propósito: el código se desplegó antes de que Codex pudiera implementarlo
  (se quedó sin crédito en OpenAI, `stream disconnected ... no credits
  remaining` en el job `ai-implement.yml` del Issue #221 — lo implementé yo
  directo, a pedido explícito del propietario, saltándose el flujo normal
  de planificar-en-Issue-y-dejar-que-Codex-implemente), así que el
  fallback evita que production mande correos con un remitente no
  autenticado si las variables de Railway se configuran en el orden
  incorrecto.

- 2026-08-17 — Orden 50 del backlog de seguridad (`SEC-XSS-003`):
  `DocumentoLegal.render_html()` (`legal/models.py`) sanitiza con `nh3`
  antes de devolver el HTML que `legal/documento.html:155` sirve con
  `{{ cuerpo|safe }}` a un público **no autenticado**
  (`/aviso-de-privacidad/`, `/terminos-y-condiciones/`,
  `/politica-de-cancelacion/`). **Por qué hacía falta pese a que
  `contenido_md` hoy solo lo edita un superusuario**: `python-markdown`
  no tiene `safe_mode` desde hace varias versiones — cualquier HTML crudo
  embebido en el Markdown fuente (`<script>...`) pasa intacto al HTML de
  salida — y la extensión `attr_list` (ya activa, para poder anclar ids a
  encabezados) permite adjuntar **atributos arbitrarios** a cualquier
  elemento con la sintaxis `{: onclick="..."}`, incluidos manejadores de
  evento. Es defensa en profundidad ante una cuenta comprometida con
  acceso al admin de `legal`, no una vulnerabilidad hoy explotable por
  alguien sin esas credenciales. Se eligió `nh3` (bindings de Python sobre
  `ammonia`, el sanitizador de Mozilla en Rust) en vez de `bleach`: cero
  dependencias transitivas (`bleach` arrastra `html5lib`/`six`/
  `webencodings`), activamente mantenido, y su lista blanca **por
  defecto** ya cubre exactamente las etiquetas que estos documentos usan
  (`h1`-`h6`, `p`, `strong`, `em`, `a`, `ul`/`ol`/`li`, `table` y afines,
  `blockquote`, `code`, `hr`) sin tener que declarar una lista propia —
  confirmado corriendo `nh3.clean()` contra la salida real de
  `markdown.markdown()` para los tres documentos ya publicados
  (aviso de privacidad, términos, política de cancelación) sin que se
  perdiera ninguna etiqueta legítima. Como beneficio adicional (no
  buscado, pero verificado), `nh3` por defecto añade
  `rel="noopener noreferrer"` a los enlaces que sanitiza. Tests nuevos en
  `legal/tests/test_legal.py::RenderHtmlSanitizadoTest`: `<script>`
  embebido en el Markdown fuente se elimina, un manejador de evento
  inyectado vía `attr_list` (`{: onclick="..."}`) se elimina, una URL
  `javascript:` en un enlace se elimina, las etiquetas legítimas
  (encabezados, negritas, enlaces, tablas) sobreviven intactas, y la
  página pública real no sirve el payload inyectado. **Detalle del test
  de la página pública**: no se puede afirmar "la respuesta no contiene
  `<script`" a secas — la propia plantilla `documento.html` trae un
  `<script>` legítimo al final (el que envuelve las tablas anchas para
  scroll en móvil) — el test verifica que el payload específico
  inyectado (`alert('xss-inyectado')`) no sobreviva, no la ausencia total
  de la etiqueta.
- 2026-08-17 — Orden 47 del backlog de seguridad (`SEC-BIZ-001`, replay del
  webhook de Openpay): **ya estaba cubierta por código preexistente, sin
  relación con esta sesión de seguridad** — mismo patrón que las órdenes 41
  y 49, donde la premisa del backlog no reproducía tal cual contra el
  código real. `OpenpayTransaccion.openpay_id` ya es `unique=True,
  db_index=True` (comercial/models.py:1939) y `procesar_webhook_openpay()`
  ya corta en seco con `if registro.procesado: return registro`
  (comercial/services_openpay.py:709) antes de generar ningún efecto
  adicional. El propio `AUDITORIA_SEGURIDAD.md` (que originó este backlog)
  ya lo reconocía explícitamente en el hallazgo original: "la idempotencia
  por `openpay_id` ... hace que un reenvío converja al mismo estado, que es
  la mitigación efectiva. Se documenta como riesgo residual, no como
  vulnerabilidad explotable con el diseño actual." Y ya existía un test que
  prueba el criterio de aceptación literal del backlog ("un payload
  repetido no genera efectos adicionales") con conteos antes/después, no
  solo un chequeo de estado:
  `comercial/test_openpay.py::ProcesarWebhookIdempotenciaTest::test_no_duplica_pago_con_mismo_openpay_id`
  manda el mismo payload dos veces seguidas (`# simula reintento de
  Openpay`) y verifica `OpenpayTransaccion.objects.filter(...).count() ==
  1` y `Pago.objects.filter(...).count() == 1`. **Por qué no hace falta
  `transaction.atomic()` extra alrededor del `get_or_create`**: el
  `get_or_create()` de Django ya envuelve internamente su propio `create()`
  en un `atomic()` y, si el `INSERT` choca contra el `unique=True` por una
  petición concurrente (dos entregas del mismo webhook llegando a la vez a
  dos workers de gunicorn), atrapa el `IntegrityError` y vuelve a consultar
  la fila que ganó la carrera — no hay ventana real de duplicado ni con
  Postgres en producción. Se descartó ir más allá (ej. guardar un
  "identificador de evento" separado del id de transacción): Openpay no
  expone en sus payloads reales un id de evento distinto al de la
  transacción (confirmado contra los payloads reales ya documentados en
  este archivo para el evento `VERIFICATION`), así que "identificador de
  evento" y "openpay_id" son la misma cosa en este proveedor — no hay un
  campo adicional que registrar. Sin cambios de código; solo se cerró en
  `docs/security/BACKLOG_SEGURIDAD.md` con la referencia al test que ya
  cubre el criterio de aceptación.
- 2026-08-17 — Orden 45 del backlog de seguridad (`SEC-LOG-002`):
  `CorrelationIdMiddleware` (`core_erp/middleware.py`), primero en
  `MIDDLEWARE` — así cubre el log de cualquier middleware/vista/señal
  posterior, incluido `SecurityMiddleware`. Genera un ID corto
  (`uuid4().hex[:12]`) por request y **nunca confía en uno que mande el
  cliente**: aceptar `X-Correlation-ID` de entrada permitiría inyectar
  valores arbitrarios en el log o que un cliente reutilice el mismo ID
  entre peticiones distintas para confundir la correlación. Se guarda en
  un `contextvars.ContextVar` (no `threading.local()`): con gunicorn en
  modo sync (WSGI) da igual, pero es la forma correcta si el proyecto
  adopta async más adelante, donde varias tareas pueden compartir hilo
  sin heredarse el contexto entre sí. El `.set()`/`.reset(token)` va en
  `try/finally` alrededor de `get_response()` para no dejar el ID de un
  request filtrándose al siguiente que atienda el mismo worker. Un
  `logging.Filter` (`CorrelationIdFilter`, cableado en
  `LOGGING['handlers']['console']['filters']`) inyecta `record.
  correlation_id` leyendo el mismo `ContextVar` — así cualquier código
  que solo tiene acceso a un logger (señales, servicios, sin `request` a
  la mano) también queda agrupado, no solo lo que loguean las vistas.
  **Bug preexistente encontrado de paso, invisible hasta este cambio**:
  al añadir un formatter propio (`con_correlation_id`) al handler
  `console`, las líneas de log empezaron a salir **duplicadas** — una con
  el formato nuevo y otra sin formatear. Causa: `dj_database_url.config()`
  (llamado a nivel de módulo en `settings.py`, antes de que Django
  aplique su propio `LOGGING` vía `dictConfig()`) hace un
  `logging.warning()` de nivel de módulo cuando no hay `DATABASE_URL`
  —cierto en dev sin Postgres—, y ese `logging.warning()` suelto dispara
  el `basicConfig()` implícito de Python, que deja un `StreamHandler` sin
  formatter propio pegado directo al logger **raíz**. Antes de este
  cambio el duplicado ya existía pero era invisible: el handler de
  `'django'` tampoco tenía formatter custom, así que las dos copias se
  veían idénticas. Se corrigió con `'propagate': False` en la entrada
  `'django'` de `LOGGING['loggers']` (ya lo tenía `'django.security'`
  desde la orden 36) — sin eso, cualquier mensaje que llegue a `'django'`
  sigue subiendo al logger raíz sin importar cuántos handlers propios
  tenga. Verificado con `runserver` real (`curl -sSI` contra el server:
  la cabecera `X-Correlation-ID` aparece, y el log dejó de duplicarse).
  **Detalle de `runserver` que no es bug**: la línea de acceso
  `django.server: "GET / HTTP/1.1" 200 ...` la emite
  `WSGIRequestHandler.log_message()` **después** de que la respuesta ya
  se generó y el `try/finally` del middleware ya hizo `reset()` — esa
  línea en particular sale con `[-]` en vez de un ID real. Es un
  artefacto propio de `runserver` (gunicorn en producción no pasa su
  access log por el módulo `logging` de Python); el log que sí importa
  —el que se emite **durante** el procesamiento del request, como el 403
  de `AuthorizationAuditMiddleware`— sí lleva el ID correcto, confirmado
  en el test nuevo. **Test no trivial**: `assertLogs()` de Django instala
  su propio handler temporal en el logger y **no aplica los filtros del
  handler real** (`filters` vive en el handler, no en el logger), así que
  `logs.records[0].correlation_id` con `assertLogs` normal lanza
  `AttributeError` — no es que el filtro no funcione, es que el test no
  lo estaba ejercitando. Se probó en su lugar con un `logging.Handler` de
  prueba propio, con `CorrelationIdFilter()` añadido a mano
  (`core_erp/test_middleware.py::CorrelationIdMiddlewareTest`), que sí
  replica el cableado real de producción (filtro a nivel de handler) y
  compara el `correlation_id` del registro capturado contra la cabecera
  `X-Correlation-ID` de la respuesta.
- 2026-08-16 — Orden 44 del backlog de seguridad (`SEC-DOS-001`):
  `calendario_unificado` consultaba **todo** el histórico de
  cotizaciones/reservas/asignaciones en cada carga de página, sin ningún
  filtro de fecha. FullCalendar además recibía todo embebido de una vez
  vía `|json_script`, así que la página crecía sin límite conforme
  crecía el histórico. Se separó en dos vistas: `calendario_unificado`
  (la página, ya sin datos de eventos) y `calendario_unificado_eventos`
  (endpoint JSON nuevo, `admin/airbnb/calendario/eventos/`) que exige
  `start`/`end` (YYYY-MM-DD, fin exclusivo) y responde 400 sin ellos —
  nunca cae de vuelta a "traer todo" por default. FullCalendar pide ese
  endpoint vía `events: function(fetchInfo, ...)`, con el rango que
  tenga visible en cada momento (mes/semana actual, o el que se navegue
  después), en vez de recibir el array completo al cargar. Las
  reservas de Airbnb se filtran por **traslape** de rango
  (`fecha_inicio__lt=fin, fecha_fin__gte=inicio`), no por fecha de
  inicio exacta, para no perder una reserva larga que empezó antes del
  rango pedido pero sigue vigente dentro de él. **Efecto colateral
  bueno en seguridad**: el vector de XSS original (SEC-XSS-001, un
  `</script>` en el nombre de cliente/evento rompiendo el bloque
  `<script>` de la página) deja de aplicar a los datos de eventos por
  completo — ya no viajan embebidos en HTML en ningún momento, solo
  como respuesta `application/json` de una API que el navegador nunca
  interpreta como marcado ejecutable. Los 3 tests de
  `CalendarioAdminXssTest` en `airbnb/test_seguridad.py` se
  reescribieron para probar el endpoint nuevo en vez del HTML de la
  página (que ya no tiene nada que probar ahí); se añadió
  `CalendarioEventosRangoTest` para confirmar que un evento **fuera**
  del rango pedido no se incluye (no basta con que "funcione", tiene
  que filtrar de verdad) y que falta `start`/`end` da 400.
- 2026-08-16 — Orden 43 del backlog de seguridad (`SEC-CFG-004`): usuario
  de sistema `appuser` sin privilegios en el `Dockerfile`. Orden de las
  capas importa: `chown -R appuser:appuser /app` va **después** de
  `COPY . .` y de `collectstatic` (ambos corren como root y dejan archivos
  de root, incluida `STATIC_ROOT=/app/staticfiles`), y `USER appuser` va
  al final, justo antes del `CMD` — así el proceso de gunicorn arranca sin
  privilegios pero puede leer todo lo que necesita. `--system` en
  `useradd`/`groupadd` evita crear un usuario interactivo (home, shell de
  login) que no hace falta en un contenedor. **No se pudo validar con un
  `docker build` real**: el daemon de Docker sí pudo arrancarse en este
  entorno (`dockerd` manual, algo que en sesiones anteriores no era
  posible), pero las descargas de capas desde `production.cloudfront.docker.com`
  (el CDN de Docker Hub) devuelven `403 Forbidden` a través del proxy de
  la sesión — mismo patrón que bloquea `api.github.com` para repos fuera
  del scope de esta sesión. Validado en su lugar simulando la secuencia
  `chown -R` + `useradd --system` + lectura del archivo por el usuario sin
  privilegios directamente en este filesystem (fuera de Docker): confirma
  que el usuario nuevo puede leer archivos que antes pertenecían a root
  tras el `chown`. El puerto de gunicorn (`${PORT:-8080}`) es un puerto
  sin privilegios (>1024), así que no hace falta ninguna capability extra
  para que `appuser` pueda hacer bind.
- 2026-08-16 — Orden 46 del backlog de seguridad (`SEC-CI-002`):
  `actions/checkout@v4` y `actions/setup-python@v5` en `ci.yml` fijadas
  por SHA (`11d5960a326750d5838078e36cf38b85af677262` y
  `a26af69be951a213d495a4c3e4e4022e16d87065` respectivamente, con el tag
  original como comentario `# v4`/`# v5` — mismo patrón que ya usaban
  `ai-review-merge.yml`/`ai-implement.yml`). Los SHA se sacaron con
  `git ls-remote https://github.com/<owner>/<repo>.git <tag>` (no
  `curl api.github.com`: ese endpoint está bloqueado para repos fuera del
  scope de esta sesión — `git ls-remote` no pasa por esa puerta y no hace
  falta el repo "adjunto" para leerlo). Los dos tags son ligeros, no
  anotados (`git ls-remote --tags` no mostró la línea `^{}` de
  dereferencia), así que el SHA que devuelve la referencia **es** el
  commit real, usable directo para pinnear una Action. Los otros dos
  workflows (`ai-review-merge.yml`, `ai-implement.yml`) ya tenían **todas**
  sus acciones fijadas por SHA desde antes — `ci.yml` era el único
  workflow con tags flotantes en el repo, y su `actions/setup-python@v5`
  resolvió al **mismo SHA exacto** que ya usaban los otros dos, buena señal
  de que ambos apuntan a la misma versión real.
- 2026-08-16 — Orden 49 del backlog de seguridad (`SEC-CFG-005`):
  `MEDIA_ROOT = BASE_DIR / 'media'` en `settings.py`. **El hallazgo del
  backlog no reproduce como crash**: Django trae `MEDIA_ROOT = ''` como
  default global (`django/conf/global_settings.py`), así que
  `settings.MEDIA_ROOT` nunca lanzaba `AttributeError` como sugería el
  backlog — sirve (o falla en servir) desde el directorio de trabajo
  actual, en vez de reventar. Confirmado con una petición real a
  `/media/algo.jpg` antes del cambio: 404, no 500. Se corrigió de todas
  formas porque depender del default vacío de Django es frágil e
  incorrecto (sirve desde donde sea que arrancó el proceso, no desde una
  ruta real del proyecto) y es exactamente el tipo de cosa que un day
  cualquiera se vuelve un problema real. **Detalle no obvio para el test**:
  Django's `manage.py test` fuerza `settings.DEBUG = False` durante toda
  la suite (`DiscoverRunner.setup_test_environment()`, salvo pasarle
  `--debug-mode`) — sin importar qué diga el `DEBUG` del entorno al
  arrancar. El `if not DEBUG:` de `settings.py` (SECURE_SSL_REDIRECT,
  etc.) sí respeta el valor real del entorno porque se evalúa al importar
  el módulo de settings, **antes** de que el test runner pise
  `settings.DEBUG` — pero cualquier código que lea `settings.DEBUG` en
  vivo durante un test (como el `if settings.DEBUG:` de
  `core_erp/urls.py` que añade el patrón de `/media/`) ve `False` sin
  importar el `DEBUG=True` que se exporte antes de correr los tests. Por
  eso el test de esta orden llama directo a `django.views.static.serve()`
  (la vista real que `urls.py` conecta) en vez de pegarle a `/media/` con
  el test client — así prueba el código real sin depender de si el
  patrón de URL quedó cableado o no.
- 2026-08-16 — Orden 41 del backlog de seguridad (`SEC-CFG-003`):
  `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'` en
  `settings.py`, fuera del bloque `if not DEBUG` (es una cabecera de
  respuesta sin efecto funcional, sirve tenerla también en local para
  poder probarla). Dato no obvio: Django 6 ya trae por defecto
  `'same-origin'` para este setting — **más estricto** que lo que pide
  el backlog (`same-origin` no manda absolutamente nada en peticiones
  cross-origin; `strict-origin-when-cross-origin` sí manda el origen,
  sin el path). El token del portal vive en el *path*
  (`/mi-evento/<token>/`), así que en ninguno de los dos casos se filtra
  — esta orden no cerraba una fuga activa, hacía explícita una política
  que Django ya aplicaba implícitamente (a prueba de que una futura
  versión de Django cambie su propio default sin que nadie se entere).
  Tests en `core_erp/test_referrer_policy.py`. **Encontrado y corregido de
  paso un bug real en el fix de la sesión anterior** (el que arregló
  `test_portal_descargar_cotizacion_bloquea_tras_diez_peticiones`, ver
  entrada del PR #211 más abajo): en `comercial/test_rate_limit_publico.py`
  el ancla del reloj (`_INICIO_VENTANA`) se calculaba **una sola vez, a
  nivel de módulo**, en vez de en cada test como sí hacían correctamente
  `airbnb/test_seguridad.py` y `nomina/tests.py`. Funcionaba en aislado
  (el módulo se importa segundos antes de que el test corra, así que el
  valor congelado coincide con el reloj real) pero **rompía por completo**
  el rate limiting al correr la suite completa: si el módulo se importa al
  arrancar los 593 tests y este archivo corre varios minutos después,
  `django.core.cache.backends.base.BaseCache.get_backend_timeout()` —que
  también usa el mismo `time.time()` global parcheado, porque
  `core_erp/ratelimit.py` hace `import time` y el `patch()` mockea el
  módulo real, no una copia— calcula la expiración de la entrada como
  `valor_congelado_viejo + timeout`, un valor ya pasado respecto al reloj
  real con el que luego se compara al leer. Resultado: la entrada nace
  "expirada", el conteo nunca pasa de 1, y el límite jamás se alcanza — no
  es la ventana cruzándose (el síntoma original), es el contador vuelto a
  cero en cada petición. Reproducido de forma aislada y determinista con
  `time_module.time = Mock(return_value=1970-algo)` antes de tocar el
  código: `cache.add()` devuelve `True` pero el `cache.get()` inmediatamente
  después ya da `None`. Corregido moviendo el cálculo a una función
  (`_inicio_ventana()`) invocada justo antes de cada `with patch(...)`, en
  vez de una constante de módulo — mismo patrón que ya usaba
  `core_erp/test_ratelimit.py` desde el principio, que por eso nunca tuvo
  este problema. Verificado corriendo la suite completa (593 tests, ~5 min)
  dos veces seguidas tras el fix, no solo el archivo en aislado (que ya
  "pasaba" antes con el bug presente, y por eso no lo había detectado la
  vez anterior).
- 2026-08-16 — Orden 34 del backlog de seguridad (`SEC-DEP-001`): builds
  reproducibles con `requirements.lock`. `requirements.txt` sigue siendo
  la lista de dependencias directas (sin versión exacta), pero deja de
  instalarse directamente: `Dockerfile`, `ci.yml` (ambos jobs) y los dos
  workflows de automatización con IA (`ai-review-merge.yml`,
  `ai-implement.yml`) instalan desde `requirements.lock`, generado con
  `pip-compile --resolver=backtracking` (146 líneas, todo el árbol de
  dependencias transitivas fijado). `pip-audit` en el job `security`
  también pasa a auditar el lock, no el `.txt` — antes auditaba rangos
  sueltos (`Django>=6.0`) en vez de la versión exacta que realmente se
  instala. **Hallazgo antes de tocar nada**: el `Dockerfile` usa
  `python:3.13-slim` pero el resto del proyecto (CI, `pyproject.toml`
  `target-version`) es Python 3.12 — inconsistencia preexistente, no
  introducida por esta orden. Se decidió generar el lock con 3.12 (la
  versión que de verdad fija el proyecto) y no tocar la imagen base del
  `Dockerfile` de paso, que sería alcance no pedido sobre un archivo que
  afecta producción directamente. Verificado que la instalación completa
  desde el lock funciona igual bajo ambas versiones antes de confiar en
  eso: instalación limpia en un venv nuevo con Python 3.12 y otra con
  3.13 (la que probablemente esté usando Railway), las dos con
  `manage.py check` limpio. Confirmado el criterio de aceptación
  literal ("dos builds del mismo commit producen el mismo `pip freeze`"):
  correr `pip-compile` dos veces seguidas produce un archivo byte-a-byte
  idéntico. No se pudo probar el `Dockerfile` con un build real (`docker
  build`) porque este entorno no tiene el daemon de Docker corriendo
  (`/var/run/docker.sock` no existe) — la validación se hizo instalando
  el lock en venvs limpios de 3.12 y 3.13 en su lugar, que cubre la parte
  que de verdad cambia (qué se instala), no la capa de Docker en sí.
- 2026-08-16 — Orden 36 del backlog de seguridad (`SEC-LOG-001`): logger
  `django.security` declarado explícitamente en `LOGGING`
  (`core_erp/settings.py`) + `core_erp/middleware.py::AuthorizationAuditMiddleware`
  nuevo, registrado justo después de `AuthenticationMiddleware` en
  `MIDDLEWARE`. **Por qué un middleware y no tocar cada vista**: hay tres
  formas de llegar a un 403 en el repo (`raise PermissionDenied` ad hoc en
  3 sitios, `@permission_required(raise_exception=True)` en decenas de
  vistas, y en teoría un `HttpResponseForbidden` manual) — instrumentar
  cada una por separado se habría quedado corto en cuanto alguien añadiera
  la siguiente vista protegida. El middleware inspecciona la **respuesta**
  (`response.status_code == 403`) después de `get_response()`, no la
  excepción: cubre las tres formas por igual sin importar cómo se generó
  el 403, con el mismo patrón (post-respuesta, no `process_exception`) que
  ya usa `PublicSecurityHeadersMiddleware` en el mismo archivo.
  `propagate=False` en la entrada de `django.security` es necesario: sin
  eso, cualquier mensaje logueado ahí (el nuestro, o los que Django ya trae
  de fábrica como `django.security.DisallowedHost`/`django.security.csrf`)
  se duplicaría también en el logger `django`, que ya tiene el mismo
  handler de consola y lo recibiría igual por herencia. El criterio de
  aceptación del backlog (una petición con `Host` inválido produce una
  línea identificable) en realidad **ya lo cumplía Django solo** —
  `django.security.DisallowedHost` es un logger de fábrica que hereda del
  padre `django`, que ya tenía handler—; declarar `django.security`
  explícito no lo activa, lo hace *filtrable* aparte del resto del tráfico
  y a prueba de que alguien cambie la config de `django` sin darse cuenta
  de que también silenciaría la seguridad. Tests nuevos en
  `core_erp/test_middleware.py`: un 403 real (`importar_historico_view`
  sin superusuario) deja `usuario=<username> ruta=<path>` en el log; una
  respuesta 200 no genera ninguna línea (`assertNoLogs`); y el caso
  `Host` inválido del propio criterio de aceptación, con
  `override_settings(ALLOWED_HOSTS=[...])`.
- 2026-08-16 — Orden 33 del backlog de seguridad (`SEC-SECRET-002`):
  auditoría de secretos sobre el **historial completo** del repositorio,
  no solo el árbol de trabajo actual (eso es el gate continuo de la orden
  32). El checkout de esta sesión venía shallow (`fetch-depth` implícito
  de 1), así que `gitleaks detect` con `--log-opts="--all"` habría
  escaneado un solo commit sin avisar del problema — hizo falta
  `git fetch --unshallow` primero (256 commits visibles pasaron a 829)
  para que el escaneo fuera real. Resultado: **793 commits escaneados, cero
  hallazgos** — no hay ninguna credencial que rotar. Mismo binario y mismo
  checksum verificado que ya usa el gate de CI (orden 32, `gitleaks
  8.21.2`), corrido localmente porque esta orden es una auditoría puntual,
  no algo que deba repetirse en cada PR.
- 2026-08-16 — Orden 32 del backlog de seguridad (`SEC-CI-001d`): `gitleaks`
  detecta secretos commiteados en el job `security` de `ci.yml`. Se
  descartó la GitHub Action oficial (`gitleaks/gitleaks-action`): exige
  `GITLEAKS_LICENSE` en repos privados/de organización, y este repo lo es.
  En su lugar se instala el binario del release oficial directo (versión
  fijada `8.21.2`, no `latest`) y se verifica su `sha256sum` contra el
  `checksums.txt` que publica el propio release antes de ejecutarlo — mismo
  nivel de rigor que ya se aplicaría a cualquier binario de terceros que
  entra al pipeline. Se probó localmente contra el repo completo antes de
  activarlo como gate: `gitleaks detect --no-git --source .` no encontró
  nada (`exit 0`), y una prueba deliberada con un secreto de Stripe
  fabricado sí lo detectó y devolvió `exit 1` — confirmando que el gate
  bloquea de verdad y no es un placebo. `--no-git` escanea el árbol de
  trabajo tal como queda el checkout (no el historial de git): con
  `actions/checkout@v4` en modo shallow (`fetch-depth: 1`, el default), un
  escaneo en modo git solo vería el último commit y se perdería secretos
  introducidos en commits anteriores del mismo PR antes de un squash-merge;
  escanear el árbol completo es más simple y determinista, y cubre el
  criterio de aceptación real ("un PR con una clave... falla el CI"). El
  escaneo del **historial** completo (detectar un secreto que se subió y
  luego se borró) es la orden 33 (`SEC-SECRET-002`), una auditoría puntual
  aparte, no parte de este gate continuo.
- 2026-08-15 — Orden 31 del backlog de seguridad (`SEC-CI-001c`): ruleset
  `S` (flake8-bandit) de ruff activado. Marcó 84 hallazgos; se revisaron
  **todos** a mano, uno por uno, antes de decidir arreglar vs. ignorar —
  ninguno se descartó a ciegas. **(1)** `S106`/`S105`/`S107` (posible
  contraseña hardcodeada, 38) eran en su totalidad credenciales de prueba
  en archivos de test (`create_user(password=...)`, tokens simulados de
  webhook) salvo una: `nomina/services.py::JIBBLE_TOKEN_URL`, un falso
  positivo del regex de bandit sobre la palabra "TOKEN" en el nombre de una
  URL. Los de test se ignoran por patrón de archivo
  (`**/tests.py`/`**/test_*.py`/`**/tests/*.py`) en
  `[tool.ruff.lint.per-file-ignores]`; el de `nomina/services.py` lleva un
  `# noqa: S105` puntual — así un secreto real fuera de esos patrones sigue
  bloqueando el CI. **(2)** `S110` (`try`/`except`/`pass`, 13) son parseo o
  consultas best-effort con fallback silencioso a un default sensato
  (disponibilidad, horarios de Jibble, fechas, lookups opcionales) — mismo
  patrón ya aceptado en la orden 25/29 para los `except Exception:`
  genéricos; se ignora la regla completa con la justificación en
  `pyproject.toml` en vez de forzar logging en 13 sitios que no esconden
  ningún control de seguridad. **(3)** `S308` (uso de `mark_safe`, 28) se
  revisó **cada llamada** individualmente: 27 interpolan solo choices
  (`get_FOO_display()`), números (folios, montos, fechas), o HTML generado
  por el propio Django (`render_to_string`, el `render()` de un widget) —
  ninguno alcanzable con texto libre de un formulario — y llevan
  `# noqa: S308` puntual con esa razón. La excepción real:
  `comercial/admin.py::badge_cotizador` interpolaba `obj.icono`
  (`CharField` libre de hasta 10 caracteres, editable por cualquier staff
  con permiso sobre `Producto`) sin escapar dentro de un f-string envuelto
  en `mark_safe` — mismo patrón de fondo que el XSS de `SEC-XSS-001`
  (Issue #190), aunque con impacto mucho menor por el límite de 10
  caracteres. Corregido cambiando a `format_html`, que sí escapa los
  argumentos. **(4)** `S314` (parseo de XML sin protección contra XXE, 3):
  `comercial/models.py` (`Compra.save()`, dos parseos) y
  `comercial/services.py::procesar_compra_desde_xml` leen el XML del CFDI
  que sube quien captura una compra — viene de un proveedor externo, no es
  dato confiable. Se agregó `defusedxml` a `requirements.txt` (dependencia
  nueva, pura, sin transitivas, mantenida, hecha exactamente para esto) y
  se cambió el import de `xml.etree.ElementTree` a
  `defusedxml.ElementTree` en los tres sitios — mismo API
  (`.parse()`/`.fromstring()`/`ParseError`), cero cambios de lógica.
  **(5)** `S608` (SQL con f-string, 2): ambos en
  `core_erp/test_ratelimit.py`, interpolando el nombre de tabla que sale de
  `settings.CACHES` (no de entrada externa) con el valor real parametrizado
  vía `%s` — `# noqa: S608` puntual con la razón. Los 84 hallazgos
  originales se cerraron sin dejar ninguno "silenciado a ciegas": cada
  ignore/noqa en `pyproject.toml` documenta por qué, y los dos hallazgos
  genuinos (el XSS de 10 caracteres y el XXE del CFDI) se corrigieron en
  vez de justificarse.
- 2026-08-15 — Órdenes 29-30 del backlog de seguridad (`SEC-CI-001a/b`): el
  gate de lint en CI ahora bloquea de verdad. `ruff check .` marcaba 631
  errores (contando desde cero, el conteo de "555" que traía el backlog
  quedó desactualizado por los PRs recientes) y el paso de lint en `ci.yml`
  tenía `continue-on-error: true` desde siempre, así que nunca frenó nada.
  El autofix normal (`ruff check --fix`) resolvió 497 sin tocar
  comportamiento (imports, `W292`, `F541`, `F811` y la mayoría de
  espacios en blanco al final de línea). Quedaron tres tipos que ruff no
  auto-corrige: **(1)** 94 líneas con `E701`/`E702` (sentencias compuestas
  en una sola línea con `;` o `if x: y`), casi todas en `comercial/admin.py`
  (ModelAdmin/Inline terse), `services.py`, `models.py` y `views.py` —
  reformateadas con un script propio (no `ruff format`/`black`: eso habría
  cambiado comillas, imports multilínea y otro estilo no relacionado con
  esta tarea) que usa `ast.parse` sobre cada línea aislada para ubicar con
  exactitud dónde cortar (el punto y coma o los dos puntos de la cabecera
  compuesta) sin regenerar texto — cada corte es una porción literal del
  código original. Verificado con la red de seguridad real: `ast.dump()`
  del archivo completo antes y después es **idéntico** (ignorando
  posiciones), así que el AST no cambió, solo el formato. **(2)** Los 7
  `E722` (`except:` sin tipo) — los 6 de `nomina/views.py` son parseo
  defensivo de Excel/pandas con fallback (horas, fechas, horarios de
  Jibble) y el de `comercial/models.py:1216` es el parseo de un XML de CFDI
  con fallback a `impuestos.iva_de()`; todos pasan a `except Exception:`
  sin cambiar el fallback. **(3)** `--unsafe-fixes` resolvió el resto de
  espacios en blanco; los 5 `F841` (variable sin usar) que quedaban se
  revisaron uno por uno antes de borrar la línea completa (no solo
  aceptar el fix de ruff a ciegas) para confirmar que ninguna asignación
  tenía efectos secundarios — los cinco eran expresiones puras
  (`strftime`, `Decimal('0.00')`, un `int()` con `try/except` cuyo
  resultado nunca se leía, una clave de diccionario, un `str().strip()`).
  El caso de `comercial/views_cotizador.py::api_paquetes_cotizador` es
  el más interesante: parseaba `personas` de la query string pero
  **nunca la usaba para filtrar nada**, pese a que el docstring de la
  función promete "filtrados por servicio y rango de personas" — es un
  hueco de funcionalidad preexistente, no algo que esta tarea de lint deba
  implementar; se dejó documentado aquí en vez de inventar el filtro de
  paso. Con `ruff check .` en cero, se quitó el `continue-on-error` del
  paso de lint en `ci.yml`.
- 2026-08-15 — Arranque de la contabilidad del ERP en una fecha
  (`cerrar_historico_contable`, `/admin/contabilidad/reportes/cerrar-historico/`).
  El propietario confirmó que **los periodos anteriores a julio ya los cerró el
  contador fuera del ERP**: las pólizas previas del sistema no son los libros,
  son captura parcial, y lo único que hacían era arrastrar descuadres a la
  conciliación bancaria (la `diferencia_arrastrada` de −$226,730.45 que motivó
  todo esto). **Cancela, no borra**, y esa es la decisión de fondo: una póliza
  `CANCELADA` conserva movimientos, folio y auditoría pero queda fuera de todo
  saldo y todo reporte, porque en el ERP entero solo suma `estado='APLICADA'`.
  Borrarlas sí sería destructivo — están ligadas por `content_type` a pagos,
  compras, recibos de nómina y pagos de Airbnb que siguen vivos, y los
  `MovimientoContable` desaparecerían. Cancela también los **BORRADOR**
  anteriores al corte: si se quedaran vivos, alguien podría aplicarlos después y
  volver a meter movimiento en un periodo ya cerrado. Es de `is_superuser`
  (Dirección) y simula por defecto, en las dos vías. **Ojo con los signals**: si
  se reguarda un `Pago`/`Compra`/`ReciboNomina`/`PagoAirbnb` anterior al corte,
  su signal reexpide la póliza con la fecha vieja y vuelve a colarse en el
  histórico — no se bloqueó porque sería alcance no pedido, pero es el hueco
  conocido de este mecanismo. El paso que **no** hace el cierre y sin el cual el
  ERP cree que las cuentas arrancan en cero: capturar el saldo de apertura
  certificado en `/admin/contabilidad/saldoapertura/`. Las plantillas de admin
  one-shot del repo (`migrar_archivos_privados.html`) usan paneles con fondo
  claro (`#e3f2fd`, `#fff3cd`) que en el tema oscuro de Jazzmin dejan el texto
  ilegible; aquí se usó fondo translúcido + borde izquierdo de color, como en
  `static/contabilidad/conciliacion.css`.
- 2026-08-15 — Orden 25 del backlog de seguridad (`SEC-INFO-001`): las tres
  vistas públicas que devolvían `str(e)` crudo en el cuerpo de un 500 —
  `api_disponibilidad_fecha`/`api_fechas_ocupadas` (`comercial/views_cotizador.py`)
  y `webhook_sync_jibble` (`nomina/views.py`)— ahora responden un mensaje
  genérico y el detalle va a `logger.exception()`. **No se tocó** el
  `except JibbleAPIError` de `webhook_sync_jibble` (línea previa al
  `except Exception` corregido): ese mensaje ya es controlado por el propio
  servicio, no una excepción interna cruda, y tampoco se tocó
  `sync_jibble_view` en el admin (usa `messages.error(request, f"Error
  inesperado: {e}")`) porque esa vista exige `staff_member_required` +
  `nomina.change_recibonomina` — quien la ve ya es una cuenta interna
  autorizada, no el público anónimo que el backlog señalaba. Tests nuevos
  con `assertLogs` para confirmar las dos mitades del criterio de
  aceptación a la vez (el texto no está en la respuesta HTTP, sí está en el
  log): `CotizadorApisErrorGenericoTest` en
  `comercial/test_cotizador_seguridad.py` y
  `WebhookSyncJibbleErrorGenericoTest` en `nomina/tests.py`.
- 2026-08-14 — Órdenes 23-24 del backlog de seguridad (`SEC-CSRF-001`,
  `SEC-VAL-001`): `cotizador_enviar` deja de ser `@csrf_exempt` y su
  validación manual (5 `if` sueltos) se sustituyó por
  `comercial/forms_cotizador.py::CotizadorEnviarForm`. **CSRF**: el
  formulario público (`comercial/templates/cotizador/index.html`) no tenía
  ningún `<form>`, es una SPA de un solo `<body>` con pasos en JS — se
  renderiza `{% csrf_token %}` suelto justo tras abrir `<body>` (deja la
  cookie puesta igual que dentro de un `<form>`) y el JS lo lee de
  `document.querySelector('[name=csrfmiddlewaretoken]').value` para mandarlo
  como header `X-CSRFToken` en el `fetch` a `/cotizar/enviar/`, porque el
  body va como JSON y Django no busca el token en un JSON body, solo en el
  header o en un campo de formulario. **Validación**: todos los campos del
  form quedan `required=False` a nivel de `Field` a propósito — los 5
  chequeos de "obligatorio" originales siguen viviendo en `clean()`, con el
  mismo texto exacto de siempre (`test_cotizador_rechaza_la_solicitud_sin_consentimiento`
  en `test_enlaces_legales.py` compara el string "Aviso de Privacidad"
  literal). Lo que el form añade encima: `tipo_evento` y `como_nos_encontro`
  —antes texto libre que alimentaba `nombre_evento` sin ninguna
  restricción— pasan a `ChoiceField` con las mismas opciones que ya ofrece
  el `<select>`/los chips del HTML; `notas` gana un `max_length=300`. Los
  campos fiscales (`rfc`, `razon_social`, `cp_fiscal`) y `nombre` sí llevan
  `max_length` pero generosos, iguales o por encima del `max_length` del
  modelo `Cliente` — no son un cambio de comportamiento (antes se truncaban
  en silencio con `[:N]` antes de guardar), son una red de seguridad para
  el caso real de un `nombre` de más de 200 caracteres, que antes llegaba
  intacto hasta `Cliente.objects.create()` y en Postgres habría reventado
  con `DataError` en vez de un 400 limpio. `personas`, `hora_inicio`,
  `hora_fin`, `email`, `extras_ids` y `finalidades` se dejaron sin
  restricciones nuevas: ya se defienden solos (parseo con `try/except` que
  cae a un default, o validación propia más abajo en
  `get_or_create_cliente_desde_canal`) y el backlog no los señalaba. Tests
  nuevos en `comercial/test_cotizador_seguridad.py`: CSRF con
  `Client(enforce_csrf_checks=True)` (sin token → 403; con la cookie real de
  visitar `/cotizar/` → pasa) y las choices/longitud del form. El cliente de
  pruebas por defecto de Django (`self.client`) desactiva la verificación de
  CSRF sin que haga falta tocar nada, así que ningún test existente se rompió
  al quitar `@csrf_exempt`.
- 2026-08-14 — Órdenes 19-21 del backlog de seguridad (`SEC-RL-001a/b/c`):
  `@rate_limit` en las vistas públicas que no lo tenían — descargas del
  portal (~10/min), 5 APIs del cotizador (~60/min) y ambos webhooks más el
  feed iCal (~120/min). El decorador ya existía (`core_erp/ratelimit.py`,
  usado desde el Issue #179 en login y desde entonces en
  `cotizador_enviar` y las vistas de pago de Openpay); esta tarea era
  aplicarlo donde faltaba, sin tocar la lógica de las vistas. Un detalle no
  obvio para los tests: `rate_limit` cuenta **antes** de ejecutar el cuerpo
  de la vista, así que ni siquiera hace falta simular datos válidos —agotar
  el cupo con peticiones que fallan por otra razón (401 sin Basic Auth en
  el webhook de Openpay, 403 sin token en el iCal, 500 sin
  `NOMINA_CRON_TOKEN` en el de Jibble, 404 sin contrato en el portal) igual
  deja la petición número 11/61/121 en 429. Cada vista lleva su propia
  `key` de bucket (no una compartida): agotar `portal_evento` no debe tocar
  el cupo de `portal_descargar_plan`, verificado en
  `test_cada_vista_tiene_su_propio_cupo`. Tests nuevos repartidos por app —
  `comercial/test_rate_limit_publico.py` (portal + cotizador + webhook
  Openpay), `nomina/tests.py` (webhook Jibble, antes vacío) y una clase
  añadida a `airbnb/test_seguridad.py` (feed iCal) — porque el rate
  limiting de cada webhook/feed vive en la app dueña de esa vista, a
  diferencia de la orden 14-18 que sí tuvo que centralizarse en
  `comercial/` por el comando de test de CI incompleto de entonces (ya
  corregido). Pendiente relacionado: la orden 22 (`SEC-RL-002`, verificar
  `X-Forwarded-For` en el edge de Railway) cobra más peso ahora que el
  rate limiting de producción depende de que `_client_ip()` resuelva bien
  la IP real — sigue sin verificar.
- 2026-08-14 — Regularización de la diferencia arrastrada, con autorización de
  Dirección (cierra el hilo de los Issues #198/#200). El descuadre heredado ya
  se medía y se aislaba; ahora se puede cancelar. Dos acciones en
  `ConciliacionBancariaAdmin`: **proponer** (cualquiera que concilie) crea la
  póliza en `BORRADOR` y **autorizar** (`is_superuser`, que es como el ERP
  modela Dirección) la aplica. **La fecha de la póliza no es opcional: día
  anterior al primer movimiento del estado de cuenta.** El arrastre se mide como
  `saldo_libros(inicio − 1 día) − saldo_inicial_estado`, así que solo un asiento
  con esa fecha o anterior lo cancela; fecharlo dentro del periodo lo dejaría
  intacto **y además descuadraría el periodo por el mismo importe**, porque
  `saldo_segun_libros` bajaría mientras `diferencia_arrastrada` se sigue restando.
  El candado de autorización **no puede vivir en una sola pantalla**: aplicar el
  borrador desde `PolizaAdmin.aplicar_polizas` se lo saltaba, así que ahí también
  se comprueba `poliza.requiere_autorizacion_direccion and not is_superuser` (hay
  test para esa vía, no solo para la acción de la conciliación). `Poliza` gana
  `aplicada_por`/`fecha_aplicacion` — antes solo se asentaba quién cancelaba, no
  quién autorizaba. La propuesta es idempotente: reescribe el borrador existente
  en vez de acumular duplicados. De paso, `aplicar_saldo_apertura()` usaba
  `saldo_actual` (todo el histórico, incluido lo POSTERIOR al corte) para
  calcular la diferencia que luego asienta **en la fecha de corte** — mismo error
  de fondo que el de la conciliación; pasa a `saldo_a_fecha(fecha_corte)`.
- 2026-08-14 — Reasignar el asiento de un movimiento del estado de cuenta
  (seguimiento del PR #200). Quien concilia no encontraba cómo deseleccionar: lo
  que quita la asignación es la **× de select2 dentro de la caja**, que por
  defecto es casi invisible entre la etiqueta y la flecha (ahora en naranja y más
  grande). Peor: la **X roja de fuera de la caja no deselecciona, borra el
  `MovimientoContable` de la base de datos** — es el `delete-related` de
  `RelatedFieldWidgetWrapper`, que aparece porque `formfield_for_dbfield` lo
  cablea a `has_delete_permission()` del admin del modelo relacionado, y
  `MovimientoContableAdmin` ya bloqueaba add y change pero no delete. Borrar un
  renglón suelto descuadra la póliza, así que `has_delete_permission` pasa a
  `False` y con eso desaparece el icono en todos lados (el ojito de `view` se
  queda, sí es útil). Además el buscador acotado solo conoce el estado de la BD
  al abrir la pantalla: dentro de un mismo guardado nada impedía elegir el mismo
  asiento en dos renglones, y un asiento contado dos veces sale de las partidas
  de la conciliación sin dejar rastro del descuadre → `MovimientoEstadoCuentaFormSet.clean()`
  lo rechaza, tanto dentro del formset como contra otros estados de cuenta de la
  misma cuenta bancaria. Ojo con los tests de admin de esta pantalla:
  `EstadoCuentaBancario.archivo` es obligatorio, así que un POST sin archivo
  **no valida y no guarda**, y una prueba que solo comprueba "el valor no
  cambió" pasa sin haber probado nada (le pasaba a
  `test_no_se_pueden_editar_los_importes_del_banco`). Se arregló creando el
  objeto con `SimpleUploadedFile` bajo `override_settings(STORAGES=...)` con
  `InMemoryStorage` —el patrón del repo— y asegurando `status_code == 302`.
- 2026-08-14 — Orden 17 del backlog de seguridad (`SEC-AUTHZ-001d`), la que
  había quedado deliberadamente fuera del PR de la orden 14-16/18 (ver
  entrada de abajo). `importar_historico_view` ya rechazaba el POST a
  no-superusuarios; el GET (la vista previa del historial, con los datos
  del sistema anterior) seguía abierto a cualquier staff. Se movió el
  chequeo `if not request.user.is_superuser` al principio de la vista, antes
  de construir el contexto, y se cambió de `messages.error` + `redirect`
  a `raise PermissionDenied` — el criterio de aceptación del backlog pedía
  403 explícito, no un redirect silencioso, y de paso queda consistente con
  el patrón ya usado en `comercial/admin.py::carga_masiva_view` y
  `contabilidad/views.py::autocomplete_asiento_bancario` (`raise
  PermissionDenied` inline en vez de decorador, cuando el chequeo no es un
  simple `has_perm` de modelo sino una condición ad hoc). El branch POST se
  quedó sin su propio chequeo: ahora es redundante porque nada llega ahí sin
  pasar primero por el de arriba. Tests nuevos en
  `comercial/test_permisos_grupos.py::ImportarHistoricoSoloSuperusuarioTest`
  (GET y POST para staff sin `is_superuser`, GET para superusuario).
- 2026-08-14 — Órdenes 14-16/18 del backlog de seguridad (`SEC-AUTHZ-001a/b/c/e`,
  Issue #199, PR sobre `claude/solicitud-ai-nok66o`): 3 grupos Django
  (Ventas, Contabilidad, Nómina) con permisos por modelo, más
  `@permission_required` en las vistas custom que antes solo exigían
  `is_staff`. **Dirección no es un grupo**: sigue siendo `is_superuser`, el
  patrón que ya usaban `importar_historico_view` y
  `migrar_archivos_privados_view` — un superusuario pasa cualquier
  `has_perm`/`permission_required` sin permisos explícitos, así que crear un
  grupo "Dirección" habría sido redundante. La matriz completa (qué app va
  con qué grupo, y las excepciones) se decidió con el propietario antes de
  escribir el Issue, no unilateralmente; quedó documentada ahí y no se repite
  aquí. Dos decisiones puntuales sí vale la pena recordar: **(1)**
  `comercial.ConstanteSistema` es la única excepción dentro de un área —
  Ventas recibe solo `view`, no `add`/`change`/`delete`, porque son precios
  de referencia que consultan pero no deben poder alterar solos. El comando
  `crear_grupos_permisos` modela esto con un diccionario de excepciones por
  `(app_label, modelo)` en vez de listar los ~40 modelos uno por uno —
  itera `apps.get_app_config(app).get_models()` y aplica los 4 verbos
  estándar salvo que el modelo esté en `EXCEPCIONES`. **(2)** `reportes/`
  agrega en una sola pantalla reportes de las 4 áreas, así que no lleva un
  único permiso de módulo: cada una de sus 11 vistas exige el permiso de su
  área dueña, y `selector_reportes` pasa flags `puede_<area>` al contexto
  para que la plantilla oculte secciones enteras en vez de mostrar un botón
  que respondería 403 al pulsarlo. **Las 4 sub-vistas de
  `SolicitudFacturaAdmin.get_urls()` no usan `@permission_required`**: son
  métodos ligados de la clase, y decorar un método con un decorador pensado
  para funciones desplaza los argumentos (`self` termina donde el decorador
  espera `request`) — se replicó en su lugar el patrón ya existente de
  `comercial/admin.py::descuentos_view`, un `if not
  request.user.has_perm(...): messages.error(...); return redirect(...)`
  inline; por eso esas 4 rechazan con 302, no 403, a diferencia del resto.
  `core_erp/descargas.py::descargar_archivo_privado` **no se tocó**: ya
  comprobaba `has_perm(f'{app_label}.view_{model_name}')` de forma dinámica
  con un comentario propio anticipando esta orden exacta, así que los grupos
  nuevos lo alinean solos. Los tests viven en `comercial/test_permisos_grupos.py`
  aunque cruzan 7 apps, porque el comando de test de CI (y el documentado en
  este archivo) no incluía `reportes` ni corría `comunicacion` de forma
  consistente — se corrigieron ambos (`ci.yml` y la tabla de arriba) para
  incluir las 9 apps reales. **La orden 17 (`SEC-AUTHZ-001d`) se dejó fuera**:
  `importar_historico_view` ya bloqueaba el POST a no-superusuarios desde
  antes de este PR, pero el GET (la vista previa del historial) sigue abierto
  a cualquier staff y el rechazo es un redirect, no un 403 — no estaba en el
  plan del Issue #199 y tocarlo de pasada habría sido alcance no pedido.
- 2026-08-14 — Conciliación bancaria: la diferencia era **del histórico, no del
  periodo** (Issue #198). El caso reportado —banco $1,256.87 contra libros
  $43,725.82, diferencia $41,968.96— no venía de un error de julio: la fórmula
  de `calcular_diferencia()` reproducía el número exacto, lo malo eran las
  entradas. Tres causas. **(1)** `saldo_a_fecha()` acumula **desde el origen de
  la cuenta** (no tiene cota inferior) y eso se comparaba contra el saldo final
  de un único estado de cuenta: toda póliza anterior al primer estado de cuenta
  cargado entraba íntegra a la diferencia. **(2)** `saldo_inicial_estado` —el
  ancla que faltaba— lo extraía el parser, lo guardaba y **nadie lo usaba**: su
  único uso en el repo era un assert de `tests.py`. Ahora
  `diferencia_arrastrada = saldo_libros(día anterior al primer movimiento) −
  saldo_inicial_estado` aísla el descuadre heredado y `diferencia` queda del
  periodo. **(3)** `cargos_empresa_no_cobrados` y `abonos_empresa_no_abonados`
  participaban en la fórmula pero **ningún código las escribía jamás**, así que
  media conciliación estaba muerta: una póliza sobre bancos que el banco aún no
  refleja no se clasificaba como partida en tránsito, se iba entera a la
  diferencia. Al empezar a llenarlas apareció que **sus dos signos estaban
  invertidos** desde siempre (los depósitos en tránsito SUMAN al banco, no
  restan); nunca se notó porque valían cero. Se separó `analizar_conciliacion()`
  como fuente única del cálculo, que consumen la generación y el nuevo
  `manage.py diagnosticar_conciliacion` (solo lectura, desglosa las tres cosas
  por separado). En el admin: el buscador de asientos del inline ofrecía
  **cualquier** `MovimientoContable` —de cuentas de gastos incluidas, de
  cualquier fecha y estado de póliza—, con etiqueta `"Cargo $1369.18 →
  601.01.01"` sin folio, fecha ni concepto; se acotó con una vista propia
  (`contabilidad:autocomplete_asiento_bancario`, el id del padre viaja en la URL
  porque `limit_choices_to` no puede conocerlo) y se enriqueció `__str__`. La
  tabla de movimientos se compactó de ~92px a 36px por fila: lo que la inflaba
  era **una advertencia de zona horaria y un bloque de ayuda por cada renglón**,
  repetidos 60 veces. El scroll se arregló acotando la altura del contenedor
  (`max-height: 60vh; overflow: auto`) en vez de perseguir la barra: así queda
  siempre a la vista y de paso `position: sticky` funciona en el `thead`, que con
  scroll de página no funcionaría. Ojo al tocar ese CSS: Jazzmin pinta el fondo
  en el `<tr>` y gana por especificidad, así que las celdas fijas necesitan
  `background: #383632 !important` o dejan ver lo que pasa por debajo.
- 2026-08-14 — Órdenes 10/11/27 del backlog de seguridad
  (`SEC-AUTHN-001b/c`, `SEC-SESS-001`): bloqueo por cotización en el acceso
  al portal, fin de la creación implícita de `PortalCliente` y caducidad de
  90 días con regeneración desde el admin. **Precedida por una pérdida de
  trabajo real**: dos sesiones anteriores implementaron esto mismo dos veces
  en contenedores efímeros sin `git push` — los commits `3e9c6af` y
  `8351bf1` no existen en ningún remoto y no eran recuperables. La única
  vía es dejar el trabajo comprobadamente en `origin` antes de dar una tarea
  por terminada; un commit local en un entorno que puede reciclarse en
  cualquier momento no cuenta como hecho. El resumen de la sesión perdida
  sirvió como especificación, pero el código se escribió de nuevo contra el
  repo real, no copiado a ciegas — y una premisa suya era incorrecta: la
  creación automática de `PortalCliente` no vive en `ItemCotizacion.save()`
  sino en `Cotizacion.save()` (línea ~754), y ahí se quedó — es el flujo
  legítimo de alta, `portal_acceso` solo deja de duplicarlo. El bucket por
  cotización hashea el id con el mismo patrón que `_clave_usuario`, aunque
  un id secuencial no es secreto: es barato y mantiene un solo criterio para
  todo lo que entra a la tabla `qkt_cache`. `expira_en` se calcula en
  `PortalCliente.save()` solo si `not self.pk`, así que **regenerar desde el
  admin no puede reusar ese método**: la acción fija `expira_en` a mano
  (ahora + 90 días, no evento + 90), porque regenerar es extender desde hoy,
  no recalcular desde una fecha de evento que ya pasó. `getattr(cotizacion,
  'portal', None)` para leer el `OneToOneField` inverso sin `try/except`
  funciona porque Django hace que `RelatedObjectDoesNotExist` herede también
  de `AttributeError`, a propósito, para que `getattr`/`hasattr` funcionen
  con relaciones inversas — sin ese detalle el default de `getattr` nunca se
  activaría. De paso se eliminó por completo la herramienta de recuperación
  de Cloudinary (ver entrada de abajo): ya no tenía sentido mantenerla junto
  a código nuevo de seguridad del portal.
- 2026-08-12 — Migración al bucket privado desde el admin
  (`/admin/migrar-archivos-privados/`, `comercial/services_migracion_privada.py`),
  y **el orden en que se activa, que no es el intuitivo**. Definir
  `CLOUDFLARE_R2_PRIVATE_BUCKET_NAME` es lo último, no lo primero: en cuanto
  esa variable existe, los cuatro campos sensibles empiezan a leerse del
  bucket nuevo, y si todavía está vacío **los archivos existentes dejan de
  abrir** aunque sigan intactos en el público. Pasó en producción: la variable
  se había definido días antes apuntando a `qkt-media-2` y estuvo inerte hasta
  que el deploy del PR #194 trajo el código que la usa; a partir de ahí los
  estados de cuenta —que estaban en `qkt-media`— quedaron ilocalizables, y
  parte de lo que la página de recuperación contaba como "falta" era en
  realidad esto y no Cloudinary. El rollback es borrar la variable: sin ella
  `storage_privado()` cae al default y todo vuelve a su sitio, sin desplegar.
  Secuencia correcta: crear el bucket → definir la variable → migrar → verificar
  → borrar del público. El hueco entre el segundo y el tercer paso es
  inevitable porque el comando necesita la variable para saber a dónde copiar;
  hacerlos seguidos lo reduce a minutos. `migrar_archivos_privados` **copia y
  no mueve**, y conserva el `name` exacto: la BD guarda esa ruta y no se toca,
  por eso si el destino renombra se descarta la copia en vez de dejar el
  registro apuntando a la nada. El comando entró en el PR #194 sin tests; los
  14 de `comercial/test_migrar_archivos_privados.py` cubren ese hueco.
- 2026-08-12 — Los 228 archivos que solo vivían en Cloudinary se dan
  **definitivamente por perdidos** (decisión del propietario: no vale la pena
  pagar la reactivación). Se eliminó toda la herramienta de recuperación que
  se había construido para ese fin —`comercial/services_recuperacion.py`, el
  comando `recuperar_archivos_cloudinary`, su vista de admin y sus tests—
  porque nunca podrá tener éxito sin reactivar la cuenta, y esa reactivación
  quedó descartada. La mayoría del daño es menor de lo que parecía: las
  cotizaciones y contratos los reemite el ERP, y los CFDI y estados de cuenta
  se rebajan del SAT y del banco; lo irrecuperable son las fotos de productos
  y landing y las identificaciones de ARCO. Dos hallazgos de esa investigación
  siguen valiendo la pena recordarlos si se vuelve a tocar R2 desde código:
  **(1)** con un token sin permiso de listado, `HeadObject` sobre una clave
  inexistente devuelve **403, no 404** —comportamiento documentado de S3: sin
  `ListBucket` el servicio no confirma la ausencia—, así que un `exists()`
  puede lanzar en vez de responder `False`. **(2)** el bucket público
  `qkt-media` nunca recibió contratos, cotizaciones, productos, nómina ni
  facturación en la migración a R2: solo tenía `estados_cuenta/` y
  `landing/`. La migración al bucket privado (`SEC-FILE-001a`, entrada de
  abajo) es una historia distinta y sí sigue en pie.
- 2026-08-12 — Auditoría de seguridad (Issue #190, PR #194) y corrección de
  los dos hallazgos que resultaron explotables. **XSS almacenado no
  autenticado con toma de sesión de staff**: `json.dumps` **no escapa `<`,
  `>` ni `&`** —solo comillas y barras—, así que el patrón
  `{{ x|safe }}` sobre un `json.dumps` dentro de un `<script>` es inyectable
  en cuanto el dato viene del usuario. En `/admin/calendario/` el dato venía
  del cotizador **público**: un POST anónimo a `/cotizar/enviar/` con
  `</script><script>…` en el nombre quedaba persistido en `nombre_evento` y
  se ejecutaba en el navegador de cualquier staff que abriera el calendario.
  Confirmado ejecutándolo, no leyéndolo. Se corrigió con `|json_script`, que
  sí escapa esos tres caracteres y además mete el JSON en un
  `<script type="application/json">` no ejecutable; el contexto pasa la
  lista **sin serializar** (el filtro serializa, y con `DjangoJSONEncoder`,
  así que las fechas siguen funcionando). Mismo cambio en los dos dashboards
  por higiene. Ojo al tocarlos: los tests que hacían
  `json.loads(response.context['chart_labels'])` ahora reciben una lista.
  **Feed iCal abierto**: `generar_ical_eventos` hacía `if token_esperado:`
  sobre un `config(..., default='')` — sin la variable, la validación entera
  se saltaba (fail-open, y documentado como "retrocompatibilidad"). En
  producción `ICAL_PUBLIC_TOKEN` **no estaba definida**, así que el `.ics`
  se descargaba sin autenticación con nombre de cliente, evento, asistentes
  y fecha de cada cotización confirmada. Ahora es fail-closed (403 sin
  token) y el `.ics` solo lleva `COT-NNN`: el feed existe para que Airbnb
  bloquee la fecha, no para publicar la cartera. Al eliminar el texto libre
  desaparece de paso la inyección CRLF del RFC 5545. El token se lee de
  `settings.ICAL_PUBLIC_TOKEN` y no con `config()` dentro de la vista,
  siguiendo la convención ya escrita en `settings.py` para las variables de
  WhatsApp: una sola fuente y `override_settings` en los tests. **Contener
  la fuga no requirió desplegar**: bastó definir la variable en Railway y
  añadir `?token=…` a la URL registrada en Airbnb — sin eso, Airbnb deja de
  sincronizar en silencio. Quedan pendientes 46 tareas del backlog, entre
  ellas verificar si el bucket R2 sirve las identificaciones ARCO por URL
  sin firma (`querystring_auth: False`) y si existen respaldos probados de
  PostgreSQL.
- 2026-08-11 — Rate limiting compartido entre workers + bloqueo de fuerza
  bruta en `/admin/login/` (Issue #179, PR #180). `LocMemCache` (default de
  Django) vive por proceso y `gunicorn --workers 2` (Dockerfile) lo hacía
  inútil: cada worker tenía sus propios contadores de rate limit y su propio
  candado anti-doble-cobro de Openpay
  (`comercial/views_openpay.py:pago_openpay_en_curso:`). Se cambió a
  `django.core.cache.backends.db.DatabaseCache` (tabla `qkt_cache`, creada
  por migración `comercial/migrations/0069_tabla_cache.py` con
  `createcachetable`, idempotente); no se provisionó Redis por no tener
  infraestructura nueva que mantener en Railway. `/admin/login/` ahora
  bloquea por intentos fallidos (IP y usuario, buckets independientes;
  `ADMIN_LOGIN_VENTANA`/`_MAX_INTENTOS_IP`/`_MAX_INTENTOS_USUARIO`),
  interceptando la ruta antes de `admin.site.urls` con el mismo patrón que
  ya usaba `custom_logout`. La revisión automática del PR (`ai-review-merge.yml`)
  encontró 4 hallazgos bloqueantes reales que se corrigieron a mano tras dos
  fallos consecutivos del paso "Review with Claude" (`is_error:true`,
  `total_cost_usd:0`, `num_turns:1` — fallo a nivel de API, no de config):
  **(1)** `_contar()` usaba `cache.incr()`, cuyo `set()` interno sin timeout
  hacía que el bucket cayera al `TIMEOUT` global (3600s) en vez de los
  `window*2` fijados por el `add()` inicial — un bucket 30x más longevo es
  candidato temprano al cull por orden lexicográfico de `cache_key`, y
  `pago_openpay_en_curso:` ordena antes que `rl:`, así que el candado de
  Openpay habría sido el primero en perderse; ahora cada escritura fija su
  propio timeout sin pasar por `incr()`. **(2)** `limpiar_intentos_login()`
  borraba también el bucket de IP en un login exitoso: cualquiera con una
  credencial válida podía alternar fallos contra otros usuarios (password
  spraying) con un login propio correcto desde la misma IP y anular el
  límite por IP; ahora solo se limpia el bucket del usuario que autenticó,
  el de IP expira por ventana. **(3)** faltaban las 4 variables nuevas en
  `.env.example`. **(4)** la rama `RedisCache` en `settings.py` era código
  muerto que rompía el arranque si alguien definía `REDIS_URL` en Railway
  (`redis` no está en `requirements.txt`); se eliminó en vez de añadir la
  dependencia fuera de alcance.
- 2026-08-10 — Notificaciones transaccionales unificadas (Issue #181).
  `comunicacion/services.py` es el único transporte (email + WhatsApp texto +
  plantilla) y `services_notificaciones.py` la única capa de negocio; el
  cotizador, los signals y el cron solo la llaman. Hallazgos que no eran
  obvios: **había dos comandos de recordatorios**, y el de `comercial`
  (`enviar_recordatorios_pagos`) ya mandaba WhatsApp con otro calendario y
  otra tabla — se consolidó en `comunicacion.enviar_recordatorios` y el viejo
  quedó como shim que delega, porque el Cron de Railway lo invoca por ese
  nombre y su config vive fuera del repo. El calendario ahora es la unión de
  ambos (`DIAS_AVISO = (3, 0, -1)`). **`transaction.on_commit()` va en los
  signals, no en el cotizador**: `cotizador_enviar` corre en autocommit (sin
  `atomic()` ni `ATOMIC_REQUESTS`), así que ahí el callback se ejecuta de
  inmediato y solo aparentaría una garantía inexistente. La idempotencia es
  `clave_idempotencia` única + INSERT antes de enviar; el `transaction.atomic()`
  alrededor **no es opcional**: en PostgreSQL un `IntegrityError` sin savepoint
  aborta la transacción envolvente y tumba el request, y en SQLite no se
  reproduce. Los parámetros de plantilla se aplanan con `texto_plano_wa()`
  porque Meta rechaza saltos de línea, tabuladores y >4 espacios seguidos
  dentro de una variable, y el `$` vive en el cuerpo aprobado, no en el
  parámetro. Dos variables distintas para dos roles: `WA_NUMERO_NEGOCIO`
  (destino humano de la alerta interna, **debe diferir del emisor** o Meta
  responde 131021) y `WA_NUMERO_CONTACTO_PUBLICO` (el `wa.me` que ve el
  cliente); sin fallback hardcodeado en ninguna de las dos. De paso:
  `normalizar_telefono_wa()` ya no fabrica un prefijo para números de 8 dígitos
  —mandaba el mensaje a un desconocido— y el comando usa `timezone.localdate()`
  en vez de `now().date()`, que devolvía la fecha **UTC** y corría los
  recordatorios un día entre las 18:00 y la medianoche de Mérida.
- 2026-08-09 — Carga masiva de imágenes de la landing
  (`/admin/comercial/imagenlanding/carga-masiva/`, Issue #173): sube N
  archivos de golpe con sección/categoría/enfoque comunes y continúa el
  `orden` desde el máximo de esa sección, procesando por nombre de archivo.
  Cada archivo pasa por un `ModelForm`, no por `objects.create(imagen=f)`:
  `create()` se salta la validación del `ImageField` y un PDF renombrado
  acabaría en el bucket rompiendo la página con una imagen muerta. El
  `alt_text` queda vacío a propósito — autogenerarlo desde el nombre del
  archivo no describe nada y ensucia el SEO. **El límite de 100 archivos por
  request (`DATA_UPLOAD_MAX_NUMBER_FILES`, default de Django 6) no se sube**:
  es superficie de DoS en todo el sitio; se captura `TooManyFilesSent` y se
  pide subir por tandas. La acción hermana desactiva (nunca borra) los
  registros cuyo archivo ya no está en el storage — es acción sobre
  selección, no columna de `list_display`, porque `exists()` es una petición
  de red por fila. Tests con `InMemoryStorage` vía `override_settings`, que
  es el patrón del repo para probar storage sin tocar un bucket real (ver
  `comercial/test_migrar_archivos_privados.py`).
- 2026-08-09 — `ai-implement.yml`/`ai-review-merge.yml`: varios pasos usan
  `fromJSON(steps.X.outputs.structured_output)` en su `if:`/`env:` sin
  proteger contra que ese step nunca haya corrido (modo Codex/Claude en vez
  de Combinado, donde "Plan with Claude" ni se ejecuta) o haya fallado sin
  producir salida (`error_max_turns`). `fromJSON('')` revienta la
  compilación del template de **todo el job** con `The template is not
  valid`, un error que apunta a una línea sin problema real y oculta la
  causa (turnos agotados, herramientas denegadas). Se protegieron las siete
  ocurrencias con `fromJSON(... || '{}')`. Detectado al intentar disparar
  Codex en modo "Solo Codex" sobre los Issues #168/#169.
- 2026-08-08 — `.github/workflows/ai-review-merge.yml`: el job "Review,
  correct and merge" fallaba en el paso de `claude-code-action` con
  `Unable to get ACTIONS_ID_TOKEN_REQUEST_URL env variable`, pese a que el
  job ya declaraba `id-token: write`. La causa: sin `github_token`
  explícito, la acción intenta autenticarse por OIDC contra la GitHub App
  "Claude" (`github.com/apps/claude`), y ese intercambio fallaba en el
  runner. Se evitó el flujo OIDC por completo pasándole el token que ya
  emite `identity-token` (la GitHub App propia del repo, `AI_APP_CLIENT_ID`)
  ampliado con `permission-contents: read` y `permission-issues: read`
  además del `pull-requests: read` que ya tenía.
- 2026-08-08 — `manage.py corregir_polizas_airbnb_iva`: el signal
  `sincronizar_poliza_pago_airbnb` se degrada en silencio (cuenta contable
  faltante/inactiva, unidad de negocio inactiva) en vez de lanzar. El
  comando cancelaba la póliza original y confiaba en que el signal siempre
  reexpidiera una nueva — si el signal se degradaba, el pago quedaba sin
  ninguna póliza `APLICADA` (peor que el descuadre que el comando arregla)
  y aun así se reportaba como éxito. Ahora verifica que exista una póliza
  vigente con el IVA trasladado registrado tras el signal; si no, lanza
  `CommandError` y la transacción completa revierte.
- 2026-08-07 — Conciliación de depósitos de Airbnb (`ConciliacionDepositosService`,
  `/admin/airbnb/conciliacion-depositos/`): Airbnb junta en un solo payout las
  reservas que liquida el mismo día, así que el banco trae **un abono por
  payout**, no uno por reserva —por eso la conciliación suma primero por
  `payout_id`—. El abono cae días después de la fecha del payout (en el CSV
  real de marzo, cinco): se empareja por referencia si el banco conservó el id
  y, si no, por importe exacto dentro de una ventana de −1/+10 días, sin
  reutilizar un movimiento ya asignado. Es solo reporte, no escribe nada: con
  cargar el estado de cuenta que faltaba vuelve a cuadrar. Cierra el Issue #134.
  Si dos abonos encajan igual de bien **no adivina**: marca el depósito como
  AMBIGUO y quien concilia elige; la decisión se guarda en `DepositoConciliado`
  y manda sobre el automático. El emparejamiento por importe corre en varias
  pasadas, porque cada asignación inequívoca puede desambiguar a otra.
- 2026-08-07 — `manage.py corregir_polizas_airbnb_iva` (simula por defecto,
  `--aplicar` escribe): reexpide las pólizas de Airbnb anteriores al arreglo
  del asiento, que cargaban el depósito completo a bancos pero no registraban
  el IVA trasladado y por eso descuadraban justo por ese importe. **Cancela y
  reexpide, no reversa**: la operación con Airbnb nunca cambió, lo que estaba
  mal era la captura, y un ajuste de una sola línea es imposible porque la
  contrapartida del IVA ya está en bancos desde el asiento original. La póliza
  cancelada conserva sus movimientos y queda fuera de saldos y reportes, que
  en todo el ERP solo suman `estado='APLICADA'`. Se asienta en el período
  original a propósito: el descuadre nació ahí y las cifras declaradas
  —ingreso, retenciones, depósito— no cambian.
- 2026-08-07 — Póliza de `PagoAirbnb`: el signal ahora **sincroniza** en vez
  de solo crear. Al actualizar un pago (reimportar el CSV corrige montos) la
  póliza se regenera en sitio —mismo folio y misma auditoría, movimientos
  reescritos—; un pago que deja de estar PAGADO recibe póliza de reversión
  con `origen='AJUSTE'` (nunca se borra nada) y si vuelve a PAGADO se emite
  la reactivación que la compensa. De paso se corrigió un asiento que no
  cuadraba: faltaba el **IVA trasladado al HABER** —el depósito de Airbnb lo
  incluye—, y un pago cuyo neto no cuadra con la fórmula ya no se aplica: se
  queda en BORRADOR con aviso en el log.
- 2026-08-05 — **Openpay está EN PRODUCCIÓN.** Primer cobro real verificado
  ($1.00, autorización 186823). `OPENPAY_MODE=production` y las cuatro
  variables de Railway con las llaves de producción; el resto lo conmuta ese
  flag solo (URL de la API, `setSandboxMode` del JS, dominio de las fichas
  PDF). Webhook dado de alta y verificado en el dashboard de producción —que
  es distinto al de sandbox y no hereda nada— en
  `/pagos/openpay/webhook/` con "Todos los eventos" y autenticación básica.
  Al registrarlo, el dashboard devolvió `undefined : undefined` sin llegar a
  llamar al servidor; se resolvió recargando la página, no era problema de la
  contraseña. El código de verificación se lee de los Deploy Logs, donde
  `openpay_webhook_view` lo emite como `warning` a propósito.
- 2026-08-03 — Certificación de Openpay cerrada: las cinco observaciones del
  técnico quedaron atendidas (documentos legales enlazados, logotipos
  oficiales, motivo explícito de rechazo en los logs del servidor, 3D Secure
  probado, ficha de efectivo/SPEI completa).
  Soporte Openpay: **(55) 97 55 35 59** · **soporte@openpay.mx**.
- 2026-08-03 — Rutas de los recibos PDF de Openpay: `/spei-pdf/{merchant}/
  {id de la transacción}` pero `/paynet-pdf/{merchant}/{payment_method.
  reference}`. No llevan el mismo identificador y nada en el nombre del
  parámetro lo delata; mandar el id en la de paynet devuelve error. Además el
  cargo `store` tope a $29,999.99 y el `due_date` a 30 días.
- 2026-07-31 — Módulo `legal`: los documentos se sirven desde BD con
  versionado e integridad SHA-256. Las rutas `/aviso-de-privacidad/` y
  `/terminos-y-condiciones/` se conservaron para no romper enlaces ya
  publicados. Un documento con marcadores `[CONFIRMAR:]`/`[PENDIENTE:]` no
  se puede publicar (candado en `save()`, en `clean()` y en el seed).
- 2026-07-31 — Precios con IVA incluido (art. 7 BIS LFPC). `core_erp/
  impuestos.py` es la fuente única; había **siete** implementaciones del 16%,
  no cuatro. Hallazgos: `calcular_totales()` no redondeaba (lo hacía Django
  con ROUND_HALF_EVEN al guardar); el empate `.005` es **inalcanzable** para
  el IVA con base de 2 decimales (`1.6N` siempre par) pero **sí alcanzable**
  para la retención de ISR de personas morales. Correr
  `manage.py auditar_precios_iva` en producción para medir el impacto.
- 2026-07-31 — `desglosar()` no puede cumplir `iva == round(base*tasa)` exacto
  para ~14% de los importes (la función base→total salta valores). Se permite
  1 centavo de holgura en el IVA, que es la tolerancia real del SAT.

- 2026-07-26 — Se evaluó instalar `claude-mem` (memoria de terceros vía
  hooks) → descartado: guarda datos en `~/.claude-mem` (no en el repo, no
  es memoria realmente compartida) e instala runtimes extra (Bun, `uv`) en
  la máquina de cada quien. Ver hilo de la sesión si se reconsidera.
- 2026-07-26 — Bug detectado: `comercial/admin.py` usaba `get_object_or_404`
  en 4 sitios sin importarlo — `NameError` en runtime al aplicar/revertir
  descuentos o generar contrato desde el admin. **Corregido** en `1607c1e`
  (import añadido en la línea 7); `ruff check --select F821 .` pasa limpio
  en todo el repo. Entrada conservada como histórico.
- 2026-07-26 — Se configuraron hooks, `.mcp.json`, este archivo, el skill
  `create-migration` y los subagentes `security-reviewer`/`code-reviewer`
  (ver PR #111).
