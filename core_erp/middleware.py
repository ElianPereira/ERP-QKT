"""
Cabeceras de seguridad para el sitio.

Se aplican en tres niveles según la ruta, para maximizar protección sin romper
el admin (Jazzmin) ni los pagos (Openpay/3-D Secure):

  1. Permissions-Policy: en TODAS las respuestas (es seguro; solo desactiva
     cámara/micrófono/geolocalización, que ninguna página usa). Cubre también
     admin y portal.

  2. Content-Security-Policy (bloqueante): solo en páginas públicas — landing
     ("/"), cotizador ("/cotizar…") y sus APIs ("/api/…").

  3. CSP en modo Report-Only (NO bloquea, solo reporta) para el portal de pago
     ("/mi-evento/…"): opt-in vía ERP_CSP_PORTAL_SOLO_REPORTE=True. Sirve para
     observar qué recursos carga Openpay/3-D Secure y poder diseñar después una
     CSP a medida sin arriesgar cobros reales.

  4. CSP en modo Report-Only para el admin ("/admin/…"), opt-in vía
     ERP_CSP_ADMIN_SOLO_REPORTE=True (orden 37, SEC-CFG-002). Mismo motivo que el
     portal: Jazzmin/AdminLTE, FullCalendar y Chart.js (jsDelivr) cargan
     recursos que una CSP bloqueante rompería sin antes ver qué falta en la
     lista blanca — nunca se activa en modo bloqueante sin haber recorrido el
     admin completo primero y ajustado la política a las violaciones reales.

Toggles de entorno:
  - ERP_CSP_PUBLICO_ACTIVO (default True): apaga la CSP pública sin tocar código.
  - ERP_CSP_PUBLICO_SOLO_REPORTE (default False): la CSP pública en modo prueba.
  - ERP_CSP_PORTAL_SOLO_REPORTE (default False): activa la CSP Report-Only del portal.
  - ERP_CSP_ADMIN_SOLO_REPORTE (default False): activa la CSP Report-Only del admin.
  - ERP_CSP_PORTAL_ACTIVO / ERP_CSP_ADMIN_ACTIVO (default False): CSP bloqueante
    del portal / admin. Activar solo tras revisar los reportes de /csp-report/.
"""
import logging
import uuid
from contextvars import ContextVar

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect
from django.utils.cache import patch_cache_control
from django_otp import devices_for_user

logger_seguridad = logging.getLogger('django.security')

# --- CORRELATION ID (SEC-LOG-002) ---
# ContextVar en vez de threading.local: gunicorn corre en modo sync (WSGI,
# no ASGI) así que ambos funcionarían igual aquí, pero ContextVar es la
# forma correcta si el proyecto adopta async más adelante — cada tarea
# async tiene su propia copia sin herencia entre requests concurrentes.
_correlation_id = ContextVar('correlation_id', default=None)


class CorrelationIdFilter(logging.Filter):
    """Inyecta el correlation ID del request actual en cada LogRecord, para
    que todas las líneas de log de una misma petición se puedan agrupar —
    incluidas las que emiten señales, servicios o código que no tiene
    acceso directo al `request` (solo al logger)."""

    def filter(self, record):
        record.correlation_id = _correlation_id.get() or '-'
        return True


class SinRuidoDe404Filter(logging.Filter):
    """Descarta el WARNING "Not Found" de `django.request`. Los escáneres
    (.env, .git, wp-admin…) disparan cientos por segundo y con el access log
    de gunicorn Railway llegaba a su tope de 500 logs/s y tiraba mensajes
    reales. La petición sigue en el access log (ruta, código y user-agent);
    5xx y demás warnings de `django.request` no se tocan."""

    def filter(self, record):
        return getattr(record, 'status_code', None) != 404


RUTA_SALUD = '/salud/'


class SaludMiddleware:
    """Verificación de arranque de Railway: 200 en cuanto gunicorn atiende.

    Railway no le pasa visitas a la versión nueva hasta recibirlo, así la
    anterior sigue atendiendo mientras corren migraciones y seed. No consulta
    la base ni muestra datos, y no relaja ALLOWED_HOSTS ni el HTTPS del resto.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == RUTA_SALUD and request.method in ('GET', 'HEAD'):
            return HttpResponse('ok', content_type='text/plain', headers={'Cache-Control': 'no-store'})
        return self.get_response(request)


class CorrelationIdMiddleware:
    """Genera un ID corto por request (nunca confía en uno que mande el
    cliente: aceptar `X-Correlation-ID` de fuera permitiría inyectar
    valores arbitrarios en el log, o que un cliente reutilice el mismo ID
    entre peticiones distintas para confundir la correlación) y lo deja
    disponible para el logging vía `CorrelationIdFilter`, y en la cabecera
    de la respuesta para poder cruzarlo con lo que ve el cliente."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        correlation_id = uuid.uuid4().hex[:12]
        token = _correlation_id.set(correlation_id)
        request.correlation_id = correlation_id
        try:
            response = self.get_response(request)
        finally:
            _correlation_id.reset(token)
        response['X-Correlation-ID'] = correlation_id
        return response

# --- Permissions-Policy: seguro en todo el sitio (no incluye 'payment' para no
# interferir con Openpay/3-D Secure en el portal de pago). ---
PERMISSIONS_POLICY = "geolocation=(), microphone=(), camera=()"

# Las violaciones de las tres políticas se reportan aquí (core_erp/views_csp.py).
CSP_REPORT_URI = '/csp-report/'

# --- CSP bloqueante de páginas públicas (unión de lo que cargan landing y
# cotizador): Google Fonts, Cloudinary (imágenes), jsDelivr (flatpickr) y el
# mapa de Google. 'unsafe-inline' es necesario por sus <style>/<script> inline. ---
PUBLIC_CSP = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'self'; "
    "form-action 'self'; "
    "img-src 'self' data: https://media.quintakooxtanil.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://static.cloudflareinsights.com; "
    "frame-src https://www.google.com; "
    "connect-src 'self' https://cloudflareinsights.com; "
    "upgrade-insecure-requests; "
    f"report-uri {CSP_REPORT_URI}"
)

# --- CSP objetivo del portal de pago, SOLO Report-Only (no bloquea). Refleja
# los orígenes conocidos de Openpay para que, al probar un cobro real, las
# violaciones en consola revelen qué más hay que permitir (antifraude, ACS del
# banco en 3-D Secure, etc.) antes de activar una CSP bloqueante. ---
PORTAL_CSP_REPORT_ONLY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'self'; "
    "img-src 'self' data: https://media.quintakooxtanil.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
    "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com data:; "
    # js.openpay.mx: openpay.v1 y openpay-data.v1 (templates/portal/evento.html). Los marcos son
    # la huella del dispositivo de Openpay (antifraude): api.openpay.mx, ssl.kaptcha.com y
    # api.opencontrol.mx, vistos en Report-Only el 13/12/2026 (Issue #466). 3-D Secure es una
    # redirección completa al banco, no un marco: la CSP no la limita.
    "script-src 'self' 'unsafe-inline' https://js.openpay.mx https://static.cloudflareinsights.com; "
    "connect-src 'self' https://api.openpay.mx https://sandbox-api.openpay.mx https://cloudflareinsights.com; "
    "frame-src https://www.google.com https://api.openpay.mx https://sandbox-api.openpay.mx "
    "https://ssl.kaptcha.com https://api.opencontrol.mx; "
    f"report-uri {CSP_REPORT_URI}"
)

# --- CSP objetivo del admin, SOLO Report-Only (no bloquea). Cubre lo que ya
# se sabe que carga el admin: FullCalendar y Chart.js vía jsDelivr (calendario
# unificado, dashboard de comercial), Google Fonts (admin_fix.css) y
# las imágenes del bucket público (miniaturas de ImagenLanding/Producto). Se
# revisa y amplía con las violaciones reales antes de plantear una versión
# bloqueante — ver docstring del módulo. ---
ADMIN_CSP_REPORT_ONLY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'self'; "
    "form-action 'self'; "
    "img-src 'self' data: https://media.quintakooxtanil.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    # cdn.jsdelivr.net: FullCalendar/Chart.js. static.cloudflareinsights.com:
    # el beacon de Cloudflare Web Analytics, inyectado por el propio proxy de
    # Cloudflare delante de erp.quintakooxtanil.com — no es un script que
    # sirva el código del ERP, no se puede quitar desde acá sin desactivarlo
    # en el dashboard de Cloudflare. Detectado en la primera pasada real de
    # Report-Only (orden 37).
    # cdnjs.cloudflare.com: Chart.js 4.4.1 del tablero de Indicadores (visto en Report-Only, Issue #466).
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com "
    "https://static.cloudflareinsights.com; "
    "connect-src 'self' https://cloudflareinsights.com; "
    f"report-uri {CSP_REPORT_URI}"
)


def _acepta_pixel(path):
    """El Pixel de Meta (con su banner de cookies) vive solo en la landing, el cotizador y el catálogo."""
    return path == '/' or path.startswith(('/cotizar', '/catalogo'))


def politica_publica(path):
    """CSP de una página pública. Con `META_PIXEL_ID` y solo en la landing y el cotizador se
    permiten el script del Pixel (connect.facebook.net) y sus avisos a www.facebook.com;
    en las demás rutas públicas (APIs) y sin Pixel configurado queda la política estricta."""
    if not (getattr(settings, 'META_PIXEL_ID', '') and _acepta_pixel(path)):
        return PUBLIC_CSP
    return (
        PUBLIC_CSP
        .replace("img-src 'self' data: ", "img-src 'self' data: https://www.facebook.com ")
        .replace("script-src 'self' 'unsafe-inline' ", "script-src 'self' 'unsafe-inline' https://connect.facebook.net ")
        .replace("connect-src 'self' ", "connect-src 'self' https://www.facebook.com https://connect.facebook.net ")
    )


def _es_pagina_publica(path):
    return path == '/' or path.startswith(('/cotizar', '/catalogo', '/api/'))


def _tiene_csp(response):
    return (
        'Content-Security-Policy' in response
        or 'Content-Security-Policy-Report-Only' in response
    )


class PublicSecurityHeadersMiddleware:
    """CSP + Permissions-Policy escalonadas por ruta (ver docstring del módulo)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path

        # 1) Permissions-Policy en todas las respuestas (seguro).
        response.setdefault('Permissions-Policy', PERMISSIONS_POLICY)

        # 2) CSP bloqueante en páginas públicas.
        if (
            getattr(settings, 'ERP_CSP_PUBLICO_ACTIVO', True)
            and _es_pagina_publica(path)
            and not _tiene_csp(response)
        ):
            cabecera = (
                'Content-Security-Policy-Report-Only'
                if getattr(settings, 'ERP_CSP_PUBLICO_SOLO_REPORTE', False)
                else 'Content-Security-Policy'
            )
            response[cabecera] = politica_publica(path)

        # 3) CSP del portal de pago: bloqueante con ERP_CSP_PORTAL_ACTIVO,
        # Report-Only con ERP_CSP_PORTAL_SOLO_REPORTE.
        elif path.startswith('/mi-evento/') and not _tiene_csp(response):
            if getattr(settings, 'ERP_CSP_PORTAL_ACTIVO', False):
                response['Content-Security-Policy'] = PORTAL_CSP_REPORT_ONLY_POLICY
            elif getattr(settings, 'ERP_CSP_PORTAL_SOLO_REPORTE', False):
                response['Content-Security-Policy-Report-Only'] = PORTAL_CSP_REPORT_ONLY_POLICY

        # 4) CSP del admin: mismo esquema.
        elif path.startswith('/admin/') and not _tiene_csp(response):
            if getattr(settings, 'ERP_CSP_ADMIN_ACTIVO', False):
                response['Content-Security-Policy'] = ADMIN_CSP_REPORT_ONLY_POLICY
            elif getattr(settings, 'ERP_CSP_ADMIN_SOLO_REPORTE', False):
                response['Content-Security-Policy-Report-Only'] = ADMIN_CSP_REPORT_ONLY_POLICY

        return response


_TOTP_RUTAS_EXENTAS = ('/admin/2fa/activar/', '/admin/2fa/verificar/', '/admin/logout/')


class SuperuserTOTPGateMiddleware:
    """SEC-AUTHN-002 (orden 42): ningún superusuario completa el login sin
    verificar un segundo factor (TOTP). `django_otp.middleware.OTPMiddleware`
    (justo antes en MIDDLEWARE) resuelve `request.user.is_verified()` — True
    solo si la sesión actual ya pasó por `django_otp.login()`. Para
    cualquier superusuario autenticado pero no verificado que pida una URL
    de `/admin/`, esta clase redirige a la pantalla de activación (sin
    dispositivo confirmado aún) o de verificación (ya tiene uno, falta el
    código de esta sesión) antes de dejarlo llegar a cualquier otra vista.

    Deliberadamente acotado a superusuarios: el staff de Ventas/Contabilidad/
    Nómina (is_staff sin is_superuser) no lleva TOTP, tal como pide la
    orden — es Dirección quien tiene acceso a todo el ERP sin restricción de
    grupo, así que es la cuenta cuyo robo tiene el impacto más alto.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # La ruta va antes que el usuario: leer `request.user` abre la sesión y
        # Django añade `Vary: Cookie`, lo que impide cachear las páginas
        # públicas (Issue #543). Fuera de /admin/ la sesión no se toca.
        if not request.path.startswith('/admin/') or request.path in _TOTP_RUTAS_EXENTAS:
            return self.get_response(request)
        usuario = getattr(request, 'user', None)
        necesita_segundo_factor = (
            usuario is not None
            and usuario.is_authenticated
            and usuario.is_superuser
            and not usuario.is_verified()
        )
        if necesita_segundo_factor:
            destino = 'totp_verificar' if any(devices_for_user(usuario)) else 'totp_activar'
            return redirect(destino)
        return self.get_response(request)


class AuthorizationAuditMiddleware:
    """Registra explícitamente cada 403 de autorización, con quién y qué ruta.

    Se apoya en la respuesta (no en un `process_exception`) para cubrir por
    igual el `raise PermissionDenied`/`@permission_required(raise_exception=
    True)` y cualquier vista que regrese un 403 manual sin lanzar excepción.
    Django ya loguea el 403 en `django.request` (solo la ruta y el status);
    esta línea aparte añade el usuario y queda en un logger propio
    (`django.security`) para poder filtrarla o alertar sobre ella sin
    mezclarla con el resto del tráfico.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code == 403:
            usuario = request.user if getattr(request, 'user', None) and request.user.is_authenticated else 'anónimo'
            logger_seguridad.warning(
                "403 de autorización: usuario=%s ruta=%s método=%s",
                usuario, request.path, request.method,
            )
        return response


# --- Caché HTTP de las páginas públicas (Issue #543, PR 2) ---------------------
# Lista blanca: solo estas rutas pueden guardarse en el navegador (max-age) y en
# Cloudflare (s-maxage). Su contenido es igual para todos los visitantes.
# Fechas ocupadas cambian al confirmarse una venta: 60 s también en el borde.
CACHE_PUBLICA = {
    '/': 300,
    '/cotizar/': 300,
    '/catalogo/eventos/': 300,
    '/catalogo/pasadia/': 300,
    '/aviso-de-privacidad/': 300,
    '/terminos-y-condiciones/': 300,
    '/politica-de-cancelacion/': 300,
    '/reglamento/': 300,
    '/api/cotizador/productos/': 300,
    '/api/cotizador/paquetes-evento/': 300,
    '/api/fechas-ocupadas/': 60,
}
CACHE_PUBLICA_NAVEGADOR = 60

# Nunca se guardan en ningún lado: datos de un cliente o del ERP, envíos y
# webhooks. Se marcan `private, no-store` aunque la vista no diga nada.
RUTAS_PRIVADAS = (
    '/mi-evento/',
    '/admin/',
    '/cotizar/enviar/',
    '/cotizar/gracias/',
    '/api/cotizador/csrf/',
    '/api/whatsapp/',
    '/api/comentarios/',
    '/api/nomina/',
    '/api/contabilidad/',
    '/pagos/',
    '/legal/',
    '/cotizacion/',
    '/contrato/',
    '/producto/',
)


def _comparte_algo_del_visitante(response):
    """Una respuesta que pone cookies o varía por cookie es de un visitante."""
    vary = response.get('Vary', '').lower()
    return bool(response.cookies) or 'cookie' in vary


class CacheHttpMiddleware:
    """Pone `Cache-Control` según la ruta (Issue #543, PR 2).

    Va casi al principio de MIDDLEWARE para ver la respuesta final, con las
    cookies y el `Vary` que agregan sesión y CSRF. Una ruta pública solo se
    marca `public` si es GET/HEAD, respondió 200 y no lleva nada del
    visitante; si algo cambia y una de ellas empieza a poner cookies, deja de
    cachearse sola en vez de servir la cookie de uno a todos.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path
        if path.startswith(RUTAS_PRIVADAS):
            patch_cache_control(response, private=True, no_store=True)
            return response
        borde = CACHE_PUBLICA.get(path)
        if (
            borde is not None
            and request.method in ('GET', 'HEAD')
            and response.status_code == 200
            and not response.has_header('Cache-Control')
            and not _comparte_algo_del_visitante(response)
        ):
            patch_cache_control(
                response, public=True,
                max_age=min(CACHE_PUBLICA_NAVEGADOR, borde), s_maxage=borde,
            )
        return response
