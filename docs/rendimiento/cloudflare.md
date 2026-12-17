# Cloudflare delante del ERP

El proxy de Cloudflare está activo en `quintakooxtanil.com` y `erp.quintakooxtanil.com`
(respuestas con `server: cloudflare` y `cf-ray`). Railway ve como par TCP a un nodo de
Cloudflare, no al visitante.

## Qué hace la app (Issue #543, PR 3)

- `core_erp/ratelimit.py::_client_ip` resuelve primero la IP del par con la lógica de
  `X-Forwarded-For` de siempre (`ERP_RATELIMIT_PROXIES`). Solo si ese par está en los
  rangos de Cloudflare (`core_erp/cloudflare_ips.py`) y `ERP_IP_CLOUDFLARE` es True
  (por defecto), lee `CF-Connecting-IP`, y únicamente si es una IP válida; si no, usa la del par.
- Una petición directa al origen (`erp-qkt.up.railway.app`) con `CF-Connecting-IP`
  falsificada no cambia su IP: el par no es de Cloudflare.
- Evidencia previa: un login fallido desde 160.79.106.151 se registró como 162.158.175.163
  (rango `162.158.0.0/15`), es decir, todos los visitantes compartían pocas cubetas.

## Riesgo residual

Cualquier cliente de Cloudflare puede apuntar una zona o Worker al origen de Railway; sus
subpeticiones salen de IPs de Cloudflare y podrían llevar un `CF-Connecting-IP` de su elección.
Con eso podría rotar IPs falsas y esquivar el rate limit por IP de la app (no da acceso a datos).
Se acepta por ahora: exige montar infraestructura en Cloudflare y conocer el origen. El arreglo completo sería bloquear el acceso directo al origen, que Railway no
ofrece (mTLS).

## Refrescar los rangos

Descargar https://www.cloudflare.com/ips-v4 y https://www.cloudflare.com/ips-v6, reemplazar
`RANGOS_IPV4`/`RANGOS_IPV6` en `core_erp/cloudflare_ips.py` y actualizar la fecha del docstring
(lista actual: 2026-12-17). Un rango faltante es seguro: se usa la IP del par.

## Cambios en Cloudflare

**Aplicados el 2026-12-17** con aprobación del propietario: registro `www` (CNAME proxied al apex) con
redirección 301 a `https://quintakooxtanil.com` conservando ruta y query (regla «www a apex (Issue #543)»), TLS
mínimo 1.2 y la regla de rate limiting «Rate limit rutas públicas (Issue #543)» (40 peticiones / 10 s por IP →
bloqueo 10 s). Verificado: `www` responde 301, apex y `erp.` 200, TLS 1.1 rechazado. Para revertir: Security →
WAF → Rate limiting rules, Rules → Redirect Rules, SSL/TLS → Edge Certificates y DNS. Pendientes (4 y 5) siguen
sin aplicar.

### Propuesta original

Estado leído el 2026-12-17 (solo lectura): plan Free, SSL **Full (strict)** ya activo, «Always use
HTTPS» activo, TLS 1.3 activo, **TLS mínimo 1.0**, sin reglas de rate limiting, Bot Fight Mode apagado,
y **`www` sin registro DNS** (no resuelve).

1. **Registro `www`.** CNAME `www` → `quintakooxtanil.com`, nube naranja. Más una *Single Redirect*
   (Reglas → Redirect Rules): `http.host eq "www.quintakooxtanil.com"` → 301 a
   `concat("https://quintakooxtanil.com", http.request.uri.path)` conservando la query. La
   redirección ocurre en el borde: Railway no necesita el dominio `www`.
2. **TLS mínimo 1.2.** SSL/TLS → Edge Certificates → Minimum TLS Version = 1.2. Meta, Openpay y
   navegadores actuales usan 1.2/1.3; 1.0/1.1 están obsoletos (PCI DSS).
3. **Regla de rate limiting** (el plan Free permite 1 regla, por IP, periodo y bloqueo de 10 s).
   Validada con la API en modo `dry_run` (Cloudflare la acepta; no se creó):
   - Expresión: `(starts_with(http.request.uri.path, "/api/cotizador/") or http.request.uri.path in
     {"/api/disponibilidad/" "/api/fechas-ocupadas/" "/cotizar/enviar/" "/admin/login/"} or
     starts_with(http.request.uri.path, "/mi-evento"))`
   - 40 peticiones / 10 s por IP → Block 10 s.
   - Deja fuera a propósito los webhooks (`/api/whatsapp/webhook/`, `/pagos/openpay/webhook/`,
     `/api/nomina/sync-jibble/`, `/api/contabilidad/estados-cuenta/correo/`): Meta y Openpay
     reintentan desde pocas IPs y un bloqueo perdería cobros o mensajes.
   - 40/10 s (≈240/min) está por encima de los límites finos de la app (≈60/min): el borde solo
     corta inundaciones; la app sigue haciendo el límite por vista. Holgado para IP compartidas de
     celular (CGNAT).
4. **Reglas de caché**: después del PR 2.
5. **Bot Fight Mode**: después de medir; no se puede excluir por ruta y podría retar a los webhooks.
