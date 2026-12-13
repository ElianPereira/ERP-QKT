# Rutina de Seguridad 2026-12-11

1 hallazgo: 0 críticos, 1 alto, 0 medios, 0 bajos. Corrección propuesta en PR en borrador (`sec/2026-12-11`).

## Hallazgos

### ALTO — Django 6.1.2 en `requirements.lock:51` (VERIFICADO versión; A CONFIRMAR explotabilidad)
- Django 6.1.4 (2 de dic. 2026) corrige 2 CVE de severidad alta, 1 moderada y 4 bajas. Notas: https://docs.djangoproject.com/en/stable/releases/6.1.4
- Más relevante: CVE-2026-132092, inyección SQL en los lookups `range` e `in` (columnas alias o transformaciones de clave con `%`).
  Otros: envenenamiento de caché por dot segments (CVE-2026-125673); fugas del changelist del admin (CVE-2026-119642, CVE-2026-127929, severidad baja).
  CVE-2026-124827 (GeoDjango RasterField) y CVE-2026-132809 (WKB) no aplican: no usamos GeoDjango.
- `pip-audit -r requirements.lock` aún dice «sin vulnerabilidades» (la base de datos va retrasada). El Dependabot #476 ya lo proponía y sigue abierto.
- No se verificó si algún lookup nuestro cae en el patrón del CVE; se asume expuesto hasta que se actualice.
- Corrección: este PR sube solo `django==6.1.4` en el lock (regenerado con pip-compile). Suite completa: 3078 tests OK; `ruff check .` limpio.
  Riesgo: bajo, es un parche menor. Tras el deploy, vaciar la caché de producción (`qkt_cache`) por el aviso de caché de Django.

## Revisado sin hallazgos
- Avisos de la semana: se cruzó Django. Dependabot #528 (python 3.13-slim-trixie) falla en el job `docker`: es un cambio de versión mayor de la imagen, revisar aparte antes de aceptar. #522 (actions) y #476 pasan CI.
- CI de main (`375b7a6`): test, security y docker en verde.
- Cadena de suministro: todas las Actions fijadas por SHA; checkout v7.0.1, setup-python v7.1.0, create-github-app-token v3.3.0 y trivy-action v0.36.0 coinciden con su tag (`git ls-remote`).
- Código de los últimos 7 días (7 commits, comisiones, precio sellado, fondeos, Dockerfile): sin `csrf_exempt`, `mark_safe`/`|safe`, SQL crudo, `FileField` nuevo, lecturas de entorno fuera de `env()` ni cambios en `settings.py`. El Dockerfile solo añade `crear_grupos_permisos || true` al arranque (decisión del propietario, sin impacto de seguridad). La herramienta de Dirección `resolver_pendientes` ya exige el teléfono activo.
- QKT-Pages: `check_page_security.py` OK.

## Producción (Railway, solo lectura)
- Último deploy de `web` y `Programador`: SUCCESS (commit `375b7a6`).
- Variables presentes en ambos servicios (el conector solo da nombres): `ERP_R2_PRIVADO_OBLIGATORIO`, `CLOUDFLARE_R2_PRIVADO_BUCKET`, `DJANGO_DEBUG`, `ERP_RATELIMIT_PROXIES`.
  **No verificable** (valores redactados): que `DJANGO_DEBUG` sea False, `ERP_R2_PRIVADO_OBLIGATORIO` sea True y el bucket no esté vacío. Confirmarlo en Railway.
- Logs HTTP (solo ~6 h, 17:47–23:17 UTC; el conector no devolvió 7 días): 201 respuestas ≥300, 11 de ellas 404 (escáner de WordPress desde una sola IP). Sin 401/403/429 ni 5xx. No se revisaron `/csp-report/` ni las firmas de webhooks (ventana insuficiente).
- Cloudflare/Meta/Openpay/Brevo/Railway: sin avisos específicos buscados esta semana más allá de Django.
