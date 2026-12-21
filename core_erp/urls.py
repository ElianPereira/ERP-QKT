import logging

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import logout
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import include, path
from django.views.generic import RedirectView

from comercial.views import (
    descargar_plan_pagos_pdf,
    enviar_contrato_email,
    generar_contrato,
    generar_plan_pagos,
    importar_historico_view,
    migrar_archivos_privados_view,
    ver_cartera_cxc,
    vista_previa_contrato_propio,
)
from comercial.views_calendario import calendario_unificado, calendario_unificado_eventos
from comercial.views_catalogo import catalogo_descargar, catalogo_indice, catalogo_publico, catalogo_vista_previa
from comercial.views_cotizador import (
    api_csrf_cotizador,
    api_disponibilidad_fecha,
    api_fechas_ocupadas,
    api_habitaciones_cotizador,
    api_paquetes_evento,
    api_productos_cotizador,
    api_total_cotizador,
    cotizador_enviar,
    cotizador_gracias,
    cotizador_publico,
)
from comercial.views_openpay import (
    openpay_webhook_view,
    portal_ficha_paynet,
    portal_procesar_pago_openpay,
    portal_retorno_3ds,
)
from comercial.views_portal import (
    landing_publico,
    portal_acceso,
    portal_aceptar_privacidad,
    portal_descargar_contrato,
    portal_descargar_cotizacion,
    portal_descargar_factura,
    portal_descargar_guia,
    portal_descargar_plan,
    portal_evento,
    portal_firmar_contrato,
    portal_ir_a_pagar,
    portal_solicitar_cancelacion,
    portal_subir_identificacion,
)
from comunicacion.views_whatsapp import whatsapp_webhook
from contabilidad.views_estados_correo import estado_cuenta_correo_webhook
from contabilidad.views_impuestos_correo import impuestos_correo_webhook
from core_erp.descargas import descargar_archivo_privado
from core_erp.ratelimit import _client_ip, login_bloqueado
from core_erp.views_csp import csp_report
from core_erp.views_seo import apple_touch_icon, favicon, robots_txt, sitemap_xml
from core_erp.views_totp import totp_activar_view, totp_verificar_view

logger = logging.getLogger(__name__)

# --- FUNCIÓN DE LOGOUT MANUAL (CORREGIDA) ---
def custom_logout(request):
    """
    Fuerza el cierre de sesión aceptando GET o POST.
    Redirige explícitamente al login del admin.
    """
    logout(request)
    return redirect('/admin/login/')


def admin_login_limitado(request, *args, **kwargs):
    """Sirve el login del admin con bloqueo por intentos fallidos."""
    username = request.POST.get('username', '') if request.method == 'POST' else ''
    if login_bloqueado(request, username):
        logger.warning(
            'Login de admin bloqueado por exceso de intentos (IP %s, usuario %s).',
            _client_ip(request),
            username,
        )
        return HttpResponse(
            'Demasiados intentos fallidos. Espera unos minutos antes de volver a intentarlo.',
            status=429,
            headers={'Retry-After': str(settings.ERP_ADMIN_LOGIN_VENTANA_SEGUNDOS)},
        )
    return admin.site.login(request, *args, **kwargs)

# Importamos las vistas de Comercial (Manejo de errores por si falta alguna)
try:
    from comercial.views import (
        configurar_plantilla_barra,
        descargar_ficha_producto,
        descargar_lista_compras_pdf,
        enviar_cotizacion_email,
        exportar_cierre_excel,
        generar_pdf_cotizacion,
        ver_dashboard_kpis,
    )
except ImportError as e:
    print(f"Advertencia de importación en Comercial: {e}")

# Importamos vistas de otros módulos de forma segura
try:
    from nomina.views import cargar_nomina, jibble_diagnostico_view, sync_jibble_view, webhook_sync_jibble
except ImportError:
    cargar_nomina = sync_jibble_view = jibble_diagnostico_view = webhook_sync_jibble = None

try:
    from facturacion.views import crear_solicitud
except ImportError:
    crear_solicitud = None

urlpatterns = [
    # --- 1. REGLAS DE ORO (Van primero para interceptar acciones) ---

    # FIX LOGOUT: Esta línea intercepta CUALQUIER intento de ir a /admin/logout/
    path('admin/logout/', custom_logout, name='logout'),
    path('admin/login/', admin_login_limitado, name='admin_login_limitado'),

    # TOTP obligatorio para superusuarios (SEC-AUTHN-002, orden 42). Deben ir
    # antes de la línea 6 (el resto del admin de Django) para que el gate del
    # middleware pueda redirigir aquí sin que "admin/" las intercepte primero.
    path('csp-report/', csp_report, name='csp_report'),

    # --- SEO / iconos que los navegadores y buscadores piden solos ---
    path('robots.txt', robots_txt, name='robots_txt'),
    path('sitemap.xml', sitemap_xml, name='sitemap_xml'),
    path('favicon.ico', favicon, name='favicon'),
    path('apple-touch-icon.png', apple_touch_icon, name='apple_touch_icon'),
    path('apple-touch-icon-precomposed.png', apple_touch_icon),
    path('admin/2fa/activar/', totp_activar_view, name='totp_activar'),
    path('admin/comercial/catalogo/', catalogo_vista_previa, name='catalogo_vista_previa'),
    path('admin/2fa/verificar/', totp_verificar_view, name='totp_verificar'),

    # --- 2. EL DASHBOARD (Tu página principal del admin) ---
    path('admin/', ver_dashboard_kpis, name='admin_dashboard'),

    # --- 3. RUTAS DEL SISTEMA COMERCIAL ---
    path('cotizacion/<int:cotizacion_id>/pdf/', generar_pdf_cotizacion, name='cotizacion_pdf'),
    path('cotizacion/<int:cotizacion_id>/email/', enviar_cotizacion_email, name='cotizacion_email'),
    path('cotizacion/<int:cotizacion_id>/lista-compras/', descargar_lista_compras_pdf, name='cotizacion_lista_compras'),
    path('producto/<int:producto_id>/ficha/', descargar_ficha_producto, name='producto_ficha_pdf'),

    # ASISTENTE DE CONFIGURACIÓN DE PLANTILLA DE BARRA
    path('admin/comercial/configurar-plantilla-barra/', configurar_plantilla_barra, name='configurar_plantilla_barra'),

    # Reportes y Herramientas
    path('admin/calendario/', calendario_unificado, name='calendario_unificado'),
    path('admin/calendario/eventos/', calendario_unificado_eventos, name='calendario_unificado_eventos'),
    # Los reportes de ventas y pagos viven en el Centro de reportes (Issue #373).
    path('admin/exportar-cotizaciones/', RedirectView.as_view(pattern_name='reportes:selector')),
    path('admin/reporte-pagos/', RedirectView.as_view(pattern_name='reportes:selector')),
    path('admin/exportar-cierre/', exportar_cierre_excel, name='exportar_cierre_excel'),

    # --- 4. MÓDULOS EXTRA ---
    path('admin/nomina/cargar/', cargar_nomina if cargar_nomina else admin.site.urls, name='cargar_nomina'),
    path('admin/facturacion/nueva/', crear_solicitud if crear_solicitud else admin.site.urls, name='crear_solicitud'),
    path('admin/nomina/sync-jibble/', sync_jibble_view, name='sync_jibble'),
    path('admin/nomina/jibble-diagnostico/', jibble_diagnostico_view, name='jibble_diagnostico'),
    path('api/nomina/sync-jibble/', webhook_sync_jibble, name='webhook_sync_jibble'),
    path('api/whatsapp/webhook/', whatsapp_webhook, name='whatsapp_webhook'),
    path('api/contabilidad/estados-cuenta/correo/', estado_cuenta_correo_webhook, name='estado_cuenta_correo_webhook'),
    path('api/contabilidad/impuestos/correo/', impuestos_correo_webhook, name='impuestos_correo_webhook'),

    #---- CXC VISUALIZACION---
    path('admin/cartera/', ver_cartera_cxc, name='cartera_cxc'),

    # IMPORTACIÓN HISTÓRICA (una sola vez)
    path('admin/importar-historico/', importar_historico_view, name='importar_historico'),

    # MIGRACIÓN AL BUCKET PRIVADO (solo superusuario) — SEC-FILE-001a
    path('admin/migrar-archivos-privados/', migrar_archivos_privados_view,
         name='migrar_archivos_privados'),
    path('admin/contabilidad/reportes/', include('contabilidad.urls')),
    path('admin/cumplimiento/', include('cumplimiento.urls')),

    #--- PLAN DE PAGOS---
    path('cotizacion/<int:cotizacion_id>/plan-pagos/generar/', generar_plan_pagos, name='generar_plan_pagos'),
    path('cotizacion/<int:cotizacion_id>/plan-pagos/pdf/', descargar_plan_pagos_pdf, name='plan_pagos_pdf'),

    #---Contrato de prestacion de servicios---
    path('cotizacion/<int:cotizacion_id>/contrato/generar/', generar_contrato,    name='cotizacion_contrato'),
    path('cotizacion/<int:cotizacion_id>/contrato/vista-previa/', vista_previa_contrato_propio,
         name='cotizacion_contrato_vista_previa'),
    path('contrato/<int:contrato_id>/email/', enviar_contrato_email, name='contrato_email'),

    # --- MÓDULO REPORTES ---
    path('admin/reportes/', include('reportes.urls')),

    # --- MÓDULO INDICADORES (solo Dirección) ---
    path('admin/indicadores/', include('indicadores.urls')),
    path('admin/manual/', include('manual.urls')),

    # --- MÓDULO MARKETING (solo Dirección) ---
    path('admin/marketing/', include('marketing.urls')),

    # --- MÓDULO VENTAS (tablero: Dirección; «Mis comisiones»: la vendedora) ---
    path('admin/ventas/', include('ventas.urls')),

    # --- PORTAL DEL CLIENTE (público) ---
    path('mi-evento/', portal_acceso, name='portal_acceso'),
    # Sin diagonal final: es la URL del botón de la plantilla de recordatorio.
    path('mi-evento/pagar/<str:token>', portal_ir_a_pagar, name='portal_ir_a_pagar'),
    path('mi-evento/<str:token>/', portal_evento, name='portal_evento'),
    path('mi-evento/<str:token>/privacidad/', portal_aceptar_privacidad, name='portal_aceptar_privacidad'),
    path('mi-evento/<str:token>/cotizacion.pdf', portal_descargar_cotizacion, name='portal_descargar_cotizacion'),
    path('mi-evento/<str:token>/plan-pagos.pdf', portal_descargar_plan, name='portal_descargar_plan'),
    path('mi-evento/<str:token>/contrato.pdf', portal_descargar_contrato, name='portal_descargar_contrato'),
    path('mi-evento/<str:token>/contrato/firmar/', portal_firmar_contrato, name='portal_firmar_contrato'),
    path('mi-evento/<str:token>/solicitud/', portal_solicitar_cancelacion, name='portal_solicitar_cancelacion'),
    path('mi-evento/<str:token>/guia.pdf', portal_descargar_guia, name='portal_descargar_guia'),
    path('mi-evento/<str:token>/factura/<int:solicitud_id>.<str:formato>', portal_descargar_factura, name='portal_descargar_factura'),
    path('mi-evento/<str:token>/identificacion/', portal_subir_identificacion, name='portal_subir_identificacion'),
    path('mi-evento/<str:token>/pagar-openpay/', portal_procesar_pago_openpay, name='portal_procesar_pago_openpay'),
    path('mi-evento/<str:token>/pago-3ds/', portal_retorno_3ds, name='portal_retorno_3ds'),
    path('mi-evento/<str:token>/ficha-paynet/<str:openpay_id>.pdf',
         portal_ficha_paynet, name='portal_ficha_paynet'),

    path('catalogo/', catalogo_indice, name='catalogo_indice'),
    path('catalogo/<slug:servicio>/', catalogo_publico, name='catalogo'),
    path('catalogo/descargar/<slug:servicio>/', catalogo_descargar, name='catalogo_descargar'),
    path('cotizar/', cotizador_publico, name='cotizador_publico'),
    path('cotizar/enviar/', cotizador_enviar, name='cotizador_enviar'),
    path('api/cotizador/csrf/', api_csrf_cotizador, name='api_csrf_cotizador'),
    path('cotizar/gracias/', cotizador_gracias, name='cotizador_gracias'),
    path('api/disponibilidad/', api_disponibilidad_fecha, name='api_disponibilidad_fecha'),
    path('api/fechas-ocupadas/', api_fechas_ocupadas, name='api_fechas_ocupadas'),
    path('api/cotizador/productos/', api_productos_cotizador, name='api_productos_cotizador'),
    path('api/cotizador/habitaciones/', api_habitaciones_cotizador, name='api_habitaciones_cotizador'),
    path('api/cotizador/total/', api_total_cotizador, name='api_total_cotizador'),
    path('api/cotizador/paquetes-evento/', api_paquetes_evento, name='api_paquetes_evento'),

    # --- WEBHOOK OPENPAY (público, protegido con Basic Auth) ---
    path('pagos/openpay/webhook/', openpay_webhook_view, name='openpay_webhook'),

    # --- DESCARGA DE ARCHIVOS SENSIBLES (sesión + permiso del modelo) ---
    # Sirve el contenido en vez de publicar la URL del bucket, que es de
    # lectura anónima. Ver core_erp/descargas.py.
    path('admin/archivo/<str:app_label>/<str:model_name>/<str:campo>/<int:pk>/',
         descargar_archivo_privado, name='descargar_archivo_privado'),

    # --- 6. ADMIN DE DJANGO (El resto de las URLs del admin) ---
    path('admin/', admin.site.urls),

    # --- PÁGINAS LEGALES (públicas) ---
    # Sirven desde el módulo `legal`, que versiona el contenido en base de datos
    # y guarda el SHA-256 de cada versión. Las rutas se conservan para no romper
    # los enlaces ya publicados (footers, correos, BBVA/Openpay).
    path('', include('legal.urls')),

    # --- 7. RUTA RAÍZ — LANDING PÚBLICA ---
    path('', landing_publico, name='landing'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
