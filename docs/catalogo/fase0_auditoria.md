# Catálogo público — Fase 0: auditoría (Issue #563)

Revisión del 21/12/2026, sin código de producción. Datos de producción leídos solo de las APIs públicas del
cotizador y del bucket público (lectura), nunca de la base.

Entregables: `docs/marca_publica.md` (inventario visual), `docs/catalogo/boceto.html` (página con nombres reales del
ERP), `docs/catalogo/boceto_catalogo.pdf` (portada, una sección, contraportada) y capturas en `docs/catalogo/capturas/`.

## 1. Ruteo

- `quintakooxtanil.com/` y `/cotizar/` los sirve el ERP en Railway detrás de Cloudflare (cabeceras `x-railway-edge`,
  `cache-control: public, max-age=60, s-maxage=300`). `/catalogo/` se monta igual en `core_erp/urls.py`.
- **QKT-Pages ya no sirve nada**: el apex no pasa por Cloudflare Pages y sus `_redirects` apuntan a
  `clientes.quintakooxtanil.com`, que no existe. Se puede archivar (decisión aparte).
- `/cotizar/?servicio=EVENTO|PASADIA|ARRENDAMIENTO|HOSPEDAJE` ya preselecciona el servicio
  (`preseleccionarDesdeURL`, lista blanca en JS; otro valor se ignora). El botón «Cotizar» del catálogo usa solo eso.

## 2. Datos de producción (visibles en el cotizador)

| Servicio | Productos | Hallazgo |
|---|---|---|
| Evento — paquetes cerrados | **0** | `api_paquetes_evento` devuelve vacío: ningún producto tiene «Es paquete» + visible + Evento. Los «Paquete … de Mobiliario» son extras de Mobiliario. |
| Evento — Mobiliario | 6 | Brincolín castillo, Paquete Básico, Crossback, Esencial, Tiffany («Mobil**ai**rio», errata) y Set de Estimulación Temprana. |
| Evento — Alimentos | 1 | Taquiza y botanas. |
| Evento — Bebidas | 4 | Cerveza nacional, Licores nacionales, Licores premium, Refrescos y mezcladores. |
| Evento — Extras / Otro | 3 | Carrito de bolis, Set de mamparas doradas, Servicio de mesero. |
| Pasadía | Básico **$1,500.00**, Premium **$2,500.00**, persona extra **$100.00** (con IVA) | Extra: «Uso de día de una habitación». (En el comentario del Issue puse $2,000/$3,000 de memoria: el ERP dice $1,500/$2,500, y eso es lo que saldrá.) |
| Hospedaje | Ka'an y Otoch, **$962.66**/noche con IVA, 4 personas c/u; persona extra $200.00 | Sin extras de Hospedaje. |

**Para capturar en el admin antes de publicar** (Productos):

- Sin **descripción corta** (12 de 15 extras): Paquete Básico, Crossback, Esencial y Tiffany de Mobiliario; Set de
  Estimulación Temprana; Taquiza y botanas; Cerveza nacional; Licores nacionales; Licores premium; Refrescos y
  mezcladores; Set de mamparas doradas; las dos habitaciones.
- Sin **foto** (`imagen_promocional`): Ka'an y Otoch confirmado por la API; el bucket solo tiene 3 archivos en
  `productos/`, así que casi todos los demás tampoco tienen.
- Corregir «Paquete Tiffany De Mobil**ai**rio».
- Revisar si el Evento debe tener al menos un paquete cerrado visible (hoy el catálogo de Evento serían solo extras).

**Unidades** (mismas reglas que `_lineas_cotizador`): precio fijo = «por evento»; `cantidad_por_persona` con
`factor_personas = N` = «por cada N personas» (N = 1: «por persona»); habitación = «por noche»; niveles de Pasadía =
«por día»; persona extra = «por persona». El cotizador web **no muestra precio por extra** (solo el total), así que
el catálogo será el primer lugar donde se vea; se calcula con `impuestos.con_iva(sugerencia_precio())`, igual que
las tres APIs.

**Reutilización**: `api_productos_cotizador`, `api_paquetes_evento`, `api_habitaciones_cotizador` y `_lineas_paquete`
(`comercial/views_cotizador.py`); `core_erp/impuestos.py`; `core_erp/documentos.py` (`render_pdf`, `WHATSAPP`,
`DOMICILIO`); `HORA_*_PASADIA/HOSPEDAJE` (`views_cotizador`); `ImagenLanding` y `services_landing`;
`core_erp/programador.py`; `marketing/services/medios.py` (permiso de medios).

**Datos con más de una fuente** (no se escriben a mano, pero hay que elegir una): aforo de Evento en
`comercial/reglas_eventos.MAX_PERSONAS_EVENTO = 150` y en `operaciones/constantes.AFORO_MAXIMO['EVENTO'] = 150`
(Pasadía 30 solo en el segundo).

## 3. Hallazgo de precio: el cotizador muestra el hospedaje sin ISH

La tarjeta de habitación del cotizador dice **$962.66 /noche** (IVA incluido, **sin ISH**); el total que calcula el
servidor sí suma el ISH y da $1,000.00 por noche. El ISH es un impuesto: el precio exhibido al consumidor debe
incluirlo (LFPC art. 7 BIS, mismo criterio del Issue de precios con IVA). El catálogo mostrará **$1,000.00 por noche,
IVA e ISH incluidos**, y la función compartida de precio de la Fase 2 debe corregir también la tarjeta del cotizador.

## 4. Imágenes

- **Cloudflare Image Transformations está apagado** en la zona (plan Free; `image_resizing`, `polish` y `webp` en
  `off`; `/cdn-cgi/image/...` da 404). Encenderlo es un cambio en Cloudflare (gratis hasta 5,000 transformaciones
  únicas al mes) que necesita tu aprobación. Alternativa sin depender de Cloudflare: derivados con Pillow al subir
  (800 y 1920 px, WebP/JPEG) guardados junto al original.
- **La landing pesa 16.5 MB** en la primera carga (LCP 1.2 s en móvil con red rápida): 17 fotos originales de iPhone
  en `landing/` suman 20.9 MB (hasta 2.5 MB cada una), y `cldn` no hace nada. El cotizador pesa 0.11 MB.
- **EXIF/GPS**: de las 20 fotos públicas (`landing/` y `productos/`) solo una trae EXIF (`IMG_0652.jpg`, solo
  orientación). **Ninguna trae ubicación.**
- **Validación de subidas**: `imagen_promocional` e `ImagenLanding.imagen` son `ImageField` sin más: Pillow verifica
  que sea imagen (no acepta SVG), pero acepta cualquier formato de Pillow (GIF, BMP, TIFF…), sin tope de peso ni de
  dimensiones, sin `MAX_IMAGE_PIXELS` propio y conserva el EXIF. Va en la Fase 1.

## 5. Seguridad

- `_es_pagina_publica` (`core_erp/middleware.py`) cubre solo `/`, `/cotizar*` y `/api/`: **`/catalogo/` saldría sin
  CSP ni Permissions-Policy pública**. `_acepta_pixel` solo `/` y `/cotizar*`. Los dos se amplían en la Fase 2 con prueba.
- `CACHE_PUBLICA` no incluye `/catalogo/`: hay que agregarlo (y quitar cualquier cookie/CSRF de esa página).
- **Bitácora de precios**: no hay historial de cambios de `Producto`. Solo queda la `LogEntry` del admin de Django
  (quién, cuándo y **qué campos** cambió: «Modificado Precio de venta fijo»), sin el valor anterior ni el nuevo, y
  nada si el cambio no pasa por el admin. Un precio de costo × margen cambia solo con el costo del insumo y no deja
  rastro. No se implementa aquí; se propone un Issue aparte (bitácora `PrecioProducto` con antes/después).
- Prueba del PDF: el boceto se generó con un `url_fetcher` que solo admite `file://` dentro del directorio temporal;
  `https://…` y `file:///etc/passwd` quedan bloqueados. Las fotos se reducen con Pillow (portada 2,400 px, tarjeta
  1,200 px, JPEG 82, sin EXIF): el boceto pesa **1.3 MB** con 5 fotos (meta ≤ 6 MB).

## 6. Bocetos

- **Página**: `docs/catalogo/boceto.html` (ábrelo en el navegador). Capturas: `capturas/boceto_web_390.jpg` y
  `capturas/boceto_web_1440.jpg`. Nombres de productos reales; los precios marcados «ilustrativo» no son reales (el
  ERP no los expone hoy); Pasadía y Hospedaje sí son los reales. Las fotos asignadas a cada tarjeta son de relleno.
- **PDF**: `docs/catalogo/boceto_catalogo.pdf` (3 páginas). Capturas: `capturas/boceto_pdf_p1..p3.jpg`. El
  mobiliario va en tabla para no ocupar una página por artículo.
- **Referencias actuales**: `capturas/landing_390.jpg`, `landing_1440.jpg`, `cotizador_390.jpg`, `cotizador_1440.jpg`.

## Decisiones que necesito antes de la Fase 1

1. ¿Visto bueno al boceto (página y PDF)?
2. Imágenes: ¿encender Image Transformations de Cloudflare, o derivados con Pillow?
3. ¿El cotizador también corrige su tarjeta de hospedaje a precio con ISH ($1,000.00) en la Fase 2?

## 7. Ronda 2 (21/12/2026): un catálogo por servicio y dos direcciones nuevas

Decisiones del propietario: **un catálogo por servicio** (Eventos y Pasadía, cada uno con su página y su PDF);
**Hospedaje se retira del negocio** (no entra al catálogo; su retiro del ERP, landing, cotizador y documentos es un
Issue aparte); imágenes ligeras en la Fase 1 con derivados de Pillow; el primer boceto «no encanta».

**¿Se puede separar por servicio con la lógica actual del cotizador? Sí.** Cada producto ya tiene sus casillas
«Disponible para Evento / Pasadía» y `api_productos_cotizador?servicio=` filtra por ellas. En producción no hay
ningún extra marcado en los dos: Evento tiene 14 y Pasadía 1 («Uso de día de una habitación»). Las bases salen por
rol: Evento = «Renta de la Quinta» (`BASE_EVENTO`, $4,000.00, 6 h; hora extra $550.01); Pasadía = niveles Básico y
Premium. Rutas propuestas: `/catalogo/eventos/` y `/catalogo/pasadia/` (más sus PDF). Un producto marcado en los dos
saldría en los dos catálogos, que es lo correcto.

**Precios reales**: salen del endpoint público del total del cotizador (misma función que cobra), con IVA:
Mobiliario por cada 10 personas — Esencial $300.00, Básico $1,500.00, Tiffany $1,800.00, Crossback $2,400.01;
Brincolín $500.00 y Set de estimulación temprana $800.01 por evento; Taquiza y botanas $1,500.00; Cerveza $650.00,
Refrescos y mezcladores $900.00, Licores nacionales $1,100.01, Licores premium $2,000.01 (por cada 10 personas);
Mesero $700.01 por cada 20 personas; Carrito de bolis $1,000.01; Mamparas doradas $500.00; Uso de día de una
habitación $499.99.

**Hallazgo: precios con un centavo de más o de menos** ($2,400.01, $1,100.01, $499.99, $550.01…). El ERP guarda la
base sin IVA con 2 decimales y le suma el IVA: muchos precios redondos con IVA no tienen base exacta
($2,400 / 1.16 = 2,068.9655…). Además, en cantidades grandes el IVA se aplica una vez a la suma, así que 100 personas
de Taquiza dan $14,999.96 y no $15,000.00. El catálogo debe mostrar lo que el ERP cobra, así que hoy saldrían esos
centavos. Corregirlo toca la lógica de precios (guardar el precio con IVA como dato maestro, o la base con más
decimales): requiere aprobación y va en un Issue aparte.

**Bocetos nuevos** (además del A, `boceto.html`):
- **B «La carta»** (`boceto_b_evento.html`, `boceto_b_pasadia.html`): hoja de papel con marco fino, como el menú de un
  restaurante o la lista de precios de un salón; tipografía protagonista, artículos con línea punteada hasta el
  precio y franjas de foto entre categorías. Pesa poco y se imprime casi igual.
- **C «Arma tu evento / tu día»** (`boceto_c_evento.html`, `boceto_c_pasadia.html`): hero a pantalla, pestañas
  Eventos/Pasadía y pasos numerados (01 la base, 02 mobiliario, 03 alimentos…) que cuentan cómo se arma la
  cotización; barra fija abajo con «Cotiza tu fecha». En Pasadía, comparativo Básico vs. Premium.
- Capturas: `capturas/boceto_{b,c}_{evento,pasadia}_{390,1440}.jpg`.
