# Marca pública: landing, cotizador y catálogo

Inventario de la identidad visual de las páginas que ve el cliente (Issue #563).

**Dónde vive (desde la Fase 1)**: `static/css/qkt_publico.css` (tokens y componentes compartidos),
`templates/publico/_tokens.html` (fuentes + esa hoja), `_nav.html`, `_footer.html` y `_wa_float.html`. Las anclas del
nav y del footer llevan `{{ ancla_base }}` delante: vacío en la landing, `/` en cualquier otra página. Lo propio de la
landing está en `static/css/landing.css`. El cotizador **conserva su copia en línea** (2,000 líneas, no se migró): sus
tokens coinciden con los de aquí y suma `--borde`, `--error`, `--morado` y `--morado-bg`. Todo componente nuevo de una
página pública sale de aquí o se deriva de aquí y se anota en la última sección.

**Imágenes**: nunca `imagen.url` directo en una página pública; usar `{{ registro|imagen_url:ANCHO }}`
(`comercial/templatetags/qkt_imagenes.py`), que sirve la versión WebP ligera (800/1600/2400 px, `core_erp/imagenes.py`).

## Tokens (`:root`)

| Token | Valor | Uso |
|---|---|---|
| `--verde` | `#2E7D32` | `.stag`, enlaces, acentos en cursiva de `.stitle` |
| `--verde-d` | `#1B5E20` | títulos, nav (al 94 % con blur), texto de `.btn-am` |
| `--verde-h` | `#388E3C` | hover verde |
| `--amarillo` | `#F5C518` | `.btn-am`, `.divider`, logo, números de tarjeta |
| `--amarillo-h` | `#E6B800` | hover de `.btn-am` |
| `--crema` | `#F7F7F4` | fondo alterno de secciones, `.cta`, tarjetas de testimonio |
| `--oscuro` | `#2c2b28` | footer |
| `--texto` | `#1A1A1A` | texto base |
| `--texto-s` | `#4A4A4A` | texto secundario |
| `--blanco` | `#FFFFFF` | fondo base |

Solo en el cotizador: `--borde #e0e0d8`, `--error #e74c3c`, `--morado #7B1FA2`, `--morado-bg #F3E5F9`. La landing usa
`#e8e8e2` y `#e0e0d8` como literales para bordes: en la Fase 1 pasan a `--borde`.

## Tipografía

- **Cormorant Garamond** (títulos): 300 en `.stitle`, hero y tarjetas de servicio; 400 en el logo; cursiva 300 en
  los `<em>` de títulos. La landing carga 300/400/600 y cursivas 300/400; el cotizador solo 300/400/cursiva 300.
- **IBM Plex Sans** (texto): 300 párrafos, 400 nav, 500 `.stag`/`.srv-lnk`, 600 botones.
- Se cargan de Google Fonts (`fonts.googleapis.com`). Para el PDF (WeasyPrint, sin red) hay que tenerlas en
  `static/fonts/`: hoy solo están Cormorant **600** e IBM Plex 400/400 cursiva/600/700. Faltan Cormorant 300, 400 y
  300 cursiva, e IBM Plex 300 y 500.

## Escala y espacios

| Elemento | Medida |
|---|---|
| Sección | `padding: 6rem 5%` (4rem bajo 900 px) |
| `.stag` | 0.64rem, peso 500, `letter-spacing .28em`, mayúsculas, `--verde` |
| `.stitle` | `clamp(1.9rem, 4vw, 2.85rem)`, peso 300, `--verde-d` |
| `.divider` | 46 × 2 px, degradado `--amarillo` → transparente, margen 1.5rem |
| Hero `h1` | `clamp(3rem, 8vw, 6rem)`, peso 300 (2.6rem bajo 600 px) |
| Texto de párrafo | 0.79–0.95rem, peso 300, interlineado 1.65–1.85 |
| Contenedor de rejilla | `max-width: 1080px`, `gap: 1.5rem` |

Radios: 4px (tarjetas, imágenes), 6–8px (formulario, galería), 40px (botones píldora), 50 % (íconos redondos).
Sombras: `0 8px 25px rgba(245,197,24,.28)` (hover de `.btn-am`), `0 12px 30px rgba(27,94,32,.08)` (hover de tarjetas).
Transiciones: .2–.3 s; elevación de tarjetas `translateY(-4px | -6px)`; zoom de foto `scale(1.04)` en .5 s.
Breakpoints: 900 px (nav a menú, rejillas a 1 columna) y 600 px. `prefers-reduced-motion` anula animaciones y
transiciones. Foco: `outline: 2px solid var(--amarillo); outline-offset: 2px`.

## Componentes

| Clase | Qué es |
|---|---|
| `nav` | Fija, `rgba(27,94,32,.94)` + `backdrop-filter: blur(12px)`; logo Cormorant amarillo; enlaces 0.75rem mayúsculas; píldora `.nav-wa` amarilla. Bajo 900 px: `.menu-btn` y `.mobile-nav` a pantalla completa en `--verde-d`. |
| `.hero` / `.hero-grad` | Foto a sangre con degradado verde 160° (93 % → 82 % → 95 %). |
| `.btn-am` | Píldora amarilla, texto `--verde-d`, 0.76rem 600 mayúsculas. |
| `.btn-out` | Píldora de contorno blanco (sobre fondo oscuro). |
| `.btn-vd` / `.btn-wa` | Píldora verde oscura / verde de WhatsApp. |
| `.srv-card` | Foto con degradado verde de abajo hacia arriba, número `.srv-num` amarillo, título Cormorant blanco, enlace `.srv-lnk` amarillo en mayúsculas; hover: sube 6 px, zoom y borde amarillo. |
| `.srv-pat` | Patrón de círculos amarillos al 5 %: respaldo cuando no hay foto. |
| `.cta` | Fondo `--crema`, círculo decorativo, `.stag` + `.stitle` + botones centrados. |
| `footer` | `--oscuro`, logo amarillo, enlaces 0.68rem mayúsculas, íconos sociales redondos, leyenda legal. |
| `.wa-float` | Botón flotante verde WhatsApp, 54 px, pulso. |

Contraste: el amarillo solo va sobre verde u oscuro (sobre blanco no pasa AA).

## Componentes del catálogo (Fase 2, diseño C)

Viven en `static/css/catalogo.css` con prefijo `cat-`; los del boceto A (`cat-idx`, `cat-card`, `btn-sec`) no se usaron.

| Clase | Deriva de | Uso |
|---|---|---|
| `.cat-hero` | `.hero` | 68vh, texto abajo, misma foto (sección EVENTO/PASADIA de Imágenes) y degradado verde. |
| `.cat-tabs` | — | Pestañas Eventos/Pasadía sobre el hero, objetivos de 44 px; la actual en amarillo. |
| `.cat-paso` / `.cat-num` | `.stitle` | Paso numerado: número Cormorant en amarillo y título a la izquierda, opciones a la derecha. |
| `.cat-base` | `.srv-card` | La renta de la Quinta en verde oscuro con foto. |
| `.cat-op` | `.srv-card` | Tarjeta de producto, foto 4:3 opcional, precio abajo. |
| `.cat-nivel` (`--dest`) | — | Niveles de Pasadía; Premium en verde oscuro. |
| `.cat-monto` / `.cat-iva` | `.stag` | Precio IBM Plex 600 `tabular-nums` y «IVA incluido». |
| `.cat-barra` | `.btn-am` | Barra fija abajo con «Cotiza tu fecha»; el botón de WhatsApp sube para no taparla. |

## Derivados del catálogo (boceto A de la Fase 0, no adoptado)

Componentes nuevos, todos construidos con los tokens y medidas de arriba (`docs/catalogo/boceto.html`):

| Clase | Deriva de | Diferencia |
|---|---|---|
| `.cat-hero` | `.hero` | 55vh en vez de 100vh; misma foto y degradado. |
| `.cat-idx` | `.stag` + nav | Índice de anclas fijo bajo el nav; en móvil se desliza en horizontal; objetivos de 48 px. |
| `.cat-card` | `.srv-card` | Foto 4:3 arriba (mismo degradado y patrón de respaldo) y cuerpo claro abajo, porque lleva precio y texto que no se leen sobre la foto. Mismo radio, elevación y sombra. |
| `.cat-monto` | — | IBM Plex 600, `tabular-nums`. |
| `.cat-iva` | `.stag` | 0.58rem, «IVA incluido» / «IVA e ISH incluidos». |
| `.btn-sec` | `.btn-am` | Contorno `--verde-d` sobre fondo claro (para «Descargar PDF»). |
