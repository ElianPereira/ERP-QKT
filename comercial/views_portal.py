# ==========================================
# CREAR ARCHIVO: comercial/views_portal.py
# ==========================================
"""
Portal del Cliente — Vistas Públicas
=====================================
Permite al cliente ver su cotización, plan de pagos, contrato
y estado de pagos sin necesidad de login al admin.

Acceso: código de cotización + últimos 4 dígitos del teléfono.
"""
import json
import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST
from weasyprint import HTML

from core_erp.documentos import nombre_archivo, respuesta_pdf
from core_erp.ratelimit import (
    limpiar_portal_acceso,
    portal_acceso_bloqueado,
    registrar_portal_acceso_fallido,
)
from core_erp.ratelimit import (
    rate_limit as _rate_limit,
)
from core_erp.validadores import FIRMAS_IMAGEN_O_PDF, validar_archivo

from . import datos_bancarios
from .models import (
    Cotizacion,
    EspacioLanding,
    GuiaTipoServicio,
    ImagenLanding,
    PlanPago,
    PortalCliente,
    PreguntaFrecuente,
    TestimonioLanding,
)
from .paynet import TIENDAS_PAYNET
from .services_consentimiento import (
    FINALIDAD_MARKETING,
    FINALIDAD_USO_IMAGEN,
    registrar_desde_portal,
    tiene_aceptacion_vigente,
)

MENSAJE_ACEPTAR_PRIMERO = ('Para continuar, primero acepta el Aviso de Privacidad en el portal de tu '
                           'reservación. Es un solo toque.')


def landing_publico(request):
    """
    Landing pública — quintakooxtanil.com
    erp.* redirige al admin; clientes.* redirige al dominio principal.
    """
    host = request.get_host().split(':')[0].lower()
    if host.startswith('erp.'):
        return redirect('/admin/')

    imagenes = ImagenLanding.objects.filter(activo=True)
    img = {}
    for sec in ('HERO', 'NOSOTROS', 'EVENTO', 'PASADIA', 'HOSPEDAJE'):
        img[sec.lower()] = imagenes.filter(seccion=sec).first()
    galeria_imgs = imagenes.filter(Q(seccion='GALERIA') | Q(mostrar_en_galeria=True))
    img['galeria'] = galeria_imgs

    cats_con_fotos = set(galeria_imgs.values_list('categoria_galeria', flat=True))
    galeria_categorias = [
        (c, d) for c, d in ImagenLanding.CATEGORIA_GALERIA_CHOICES
        if c in cats_con_fotos
    ]

    testimonios = TestimonioLanding.objects.filter(activo=True)
    espacios = EspacioLanding.objects.filter(activo=True)
    preguntas = PreguntaFrecuente.objects.filter(activo=True)

    context = {
        'img': img,
        'galeria_categorias': galeria_categorias,
        'testimonios': testimonios,
        'espacios': espacios,
        'preguntas': preguntas,
    }
    return render(request, 'landing/index.html', context)


def _portal_vigente_o_404(token):
    """Resuelve un PortalCliente por token, exigiendo activo y sin expirar.

    Un solo 404 para inactivo, expirado o inexistente: no confirma si el
    token existió alguna vez (mismo criterio que ERROR_ACCESO en portal_acceso).
    """
    return get_object_or_404(
        PortalCliente, token=token, activo=True, expira_en__gt=timezone.now()
    )


@_rate_limit(key='portal_acceso', limit=20, window=60)
def portal_acceso(request):
    """
    Página de acceso al portal. El cliente ingresa:
    - Código de cotización (ej: 7 o COT-007)
    - Últimos 4 dígitos de su teléfono
    """
    error = None

    # Un único mensaje para todos los fallos de acceso. Distinguir "no existe
    # esa cotización" de "el teléfono no coincide" permitía enumerar qué
    # códigos son válidos —y el código es el id secuencial— antes de gastar un
    # solo intento adivinando los 4 dígitos.
    ERROR_ACCESO = "Los datos no coinciden. Verifica tu código y los últimos 4 dígitos de tu teléfono."

    if request.method == 'POST':
        codigo = request.POST.get('codigo', '').strip()
        telefono = request.POST.get('telefono', '').strip()

        # Limpiar código: aceptar "7", "007", "COT-007", "cot007"
        codigo_limpio = ''.join(filter(str.isdigit, codigo))

        if not codigo_limpio or not telefono:
            error = "Ingresa tu código de cotización y los últimos 4 dígitos de tu teléfono."
        elif len(telefono) != 4 or not telefono.isdigit():
            error = "Ingresa exactamente los últimos 4 dígitos de tu teléfono."
        else:
            cotizacion_id = int(codigo_limpio)

            # Bucket por cotización, no por IP: reparte los intentos entre IPs
            # distintas y sigue topando aquí, porque el objetivo (los 4
            # dígitos de un mismo cliente) no cambia con la IP.
            if portal_acceso_bloqueado(cotizacion_id):
                return HttpResponse(
                    'Demasiados intentos. Espera unos minutos antes de volver a intentarlo.',
                    status=429,
                    headers={'Retry-After': str(settings.ERP_PORTAL_ACCESO_VENTANA_SEGUNDOS)},
                )

            try:
                cotizacion = Cotizacion.objects.select_related('cliente').get(id=cotizacion_id)

                # Validar últimos 4 dígitos del teléfono
                tel_cliente = ''.join(filter(str.isdigit, cotizacion.cliente.telefono or ''))
                portal = getattr(cotizacion, 'portal', None)
                if tel_cliente[-4:] == telefono and portal is not None and portal.vigente:
                    limpiar_portal_acceso(cotizacion_id)
                    return redirect('portal_evento', token=portal.token)
                else:
                    # Ya sea el teléfono, un portal inexistente/inactivo o uno
                    # expirado: mismo error y mismo contador, para no revelar
                    # cuál de los tres fue. El alta del portal ocurre en el
                    # flujo comercial (ItemCotizacion.save), no aquí.
                    registrar_portal_acceso_fallido(cotizacion_id)
                    error = ERROR_ACCESO
            except Cotizacion.DoesNotExist:
                registrar_portal_acceso_fallido(cotizacion_id)
                error = ERROR_ACCESO

    from comunicacion.services import normalizar_telefono_wa
    return render(request, 'portal/acceso.html', {
        'error': error,
        'wa_numero': normalizar_telefono_wa(getattr(settings, 'META_WA_KOOXI_NUMERO', '')),
    })


def portal_ir_a_pagar(request, token):
    """Botón «Pagar ahora» de la plantilla de recordatorio.

    Meta solo admite la variable al final de la URL del botón y la codifica,
    así que el ancla `#pagar` no puede viajar en ella: la plantilla apunta aquí
    (`/mi-evento/pagar/<token>`) y aquí se agrega. No toca la base: el token lo
    valida `portal_evento`, con su propio límite de peticiones.
    """
    return redirect(reverse('portal_evento', args=[token]) + '#pagar')


@_rate_limit(key='portal_evento', limit=10, window=60)
def portal_evento(request, token):
    """
    Vista principal del portal — muestra toda la info del evento.
    """
    portal = _portal_vigente_o_404(token)
    portal.registrar_visita()

    cotizacion = portal.cotizacion
    cliente = cotizacion.cliente
    items = cotizacion.items.all()
    pagos = cotizacion.pagos.all().order_by('fecha_pago').select_related('transaccion_openpay')

    # Plan de pagos
    plan = None
    parcialidades = []
    try:
        plan = cotizacion.plan_pago
        if plan and plan.activo:
            parcialidades = plan.parcialidades.all()
    except PlanPago.DoesNotExist:
        pass

    # Contrato
    contrato = None
    try:
        contrato = cotizacion.contratos.filter(archivo__isnull=False).order_by('-generado_en').first()
    except Exception:
        pass

    # Historial de comunicaciones
    try:
        from comunicacion.models import ComunicacionCliente
        # 'OTRO' son las alertas internas al equipo ("Nueva cotización web",
        # "Pago acreditado"): van ligadas a la cotización pero no son del cliente.
        comunicaciones = ComunicacionCliente.objects.filter(
            cotizacion=cotizacion
        ).exclude(tipo='OTRO').order_by('-fecha_envio')[:20]
    except Exception:
        comunicaciones = []

    # Calcular datos
    total_pagado = cotizacion.total_pagado()
    saldo_pendiente = cotizacion.saldo_pendiente()
    porcentaje = cotizacion.porcentaje_pagado
    monto_minimo, monto_minimo_motivo = cotizacion.monto_minimo_pago_detalle()
    admite_pago, admite_pago_motivo = cotizacion.admite_pago_detalle()

    # Número público de contacto para los enlaces wa.me que ve el cliente.
    # Es el de atención, distinto del emisor de la Cloud API y distinto del
    # número interno al que van las alertas internas. Si no está configurado
    # la plantilla oculta el enlace en vez de renderizar un wa.me/ roto.
    from comunicacion.services import normalizar_telefono_wa
    wa_numero = normalizar_telefono_wa(getattr(settings, 'META_WA_KOOXI_NUMERO', ''))

    facturas = cotizacion.solicitudes_factura.filter(estado='FACTURADA').order_by('fecha_pago', 'pk')

    from .services_openpay import monto_en_camino, transacciones_pendientes
    pagos_pendientes_openpay = transacciones_pendientes(cotizacion) if saldo_pendiente > 0 else []

    # Depósito en garantía: se cobra aparte del saldo (Issue #318).
    deposito = getattr(cotizacion, 'deposito_garantia', None)
    deposito_por_pagar = Decimal('0.00')
    if deposito and not deposito.liquidado:
        deposito_por_pagar = max(
            deposito.por_recibir - monto_en_camino(cotizacion, 'DEPOSITO'), Decimal('0.00'),
        )
        for ref in transacciones_pendientes(cotizacion, 'DEPOSITO'):
            ref['es_deposito'] = True
            pagos_pendientes_openpay.append(ref)
    openpay_habilitado = bool(settings.OPENPAY_PAGOS_ID and settings.OPENPAY_PAGOS_API_KEY_PUBLICA)
    consentimiento_pendiente = not tiene_aceptacion_vigente(cliente)
    puede_pagar_en_linea = openpay_habilitado and admite_pago and not consentimiento_pendiente and (
        saldo_pendiente > 0 or deposito_por_pagar > 0
    )

    context = {
        'portal': portal,
        'cotizacion': cotizacion,
        'cliente': cliente,
        'items': items,
        'pagos': pagos,
        'plan': plan,
        'parcialidades': parcialidades,
        'contrato': contrato,
        'facturas': facturas,
        'total_pagado': total_pagado,
        'saldo_pendiente': saldo_pendiente,
        'porcentaje': porcentaje,
        'wa_numero': wa_numero,
        'comunicaciones': comunicaciones,
        'deposito': deposito,
        'deposito_por_pagar': deposito_por_pagar,
        'puede_pagar_en_linea': puede_pagar_en_linea,
        'consentimiento_pendiente': consentimiento_pendiente,
        'consentimiento_error': request.GET.get('privacidad') == 'falta',
        # Checkout Openpay (solo si hay credenciales configuradas)
        'openpay_habilitado': openpay_habilitado,
        'openpay_merchant_id': settings.OPENPAY_PAGOS_ID,
        'openpay_public_key': settings.OPENPAY_PAGOS_API_KEY_PUBLICA,
        'openpay_sandbox': settings.OPENPAY_PAGOS_MODO == 'sandbox',
        'monto_minimo_pago': monto_minimo,
        'monto_minimo_pago_motivo': monto_minimo_motivo,
        'identificacion_completa': cotizacion.identificacion_completa(),
        # Una cotización cancelada o expirada ya no admite pagos: la tarjeta de
        # checkout no se pinta, en vez de dejar al cliente intentar y comerse el
        # rechazo del servidor. El gate real vive en `portal_procesar_pago_openpay`.
        'admite_pago': admite_pago,
        'admite_pago_motivo': admite_pago_motivo,
        # Transferencia directa: con el folio en el concepto el pago se identifica solo.
        'filas_transferencia': datos_bancarios.filas_portal(cotizacion) if admite_pago and saldo_pendiente > 0 else None,
        # Catálogo de cadenas Paynet como JSON: el portal y la ficha PDF leen
        # la misma lista, así no se desincronizan.
        'tiendas_paynet': json.dumps([list(t) for t in TIENDAS_PAYNET]),
        # Referencias de efectivo/SPEI de un intento anterior, aún vigentes:
        # se muestran de entrada para que el cliente las reintente en vez de
        # generar otra sin saber que ya tenía una pendiente.
        'pagos_pendientes_openpay': pagos_pendientes_openpay,
    }

    return render(request, 'portal/evento.html', context)


@_rate_limit(key='portal_aceptar_privacidad', limit=10, window=60)
@require_POST
def portal_aceptar_privacidad(request, token):
    """Aceptación del Aviso de Privacidad desde el portal (Issue #506). Es evidencia del
    propio cliente: IP y navegador, origen PORTAL_CLIENTE, mismas casillas del cotizador."""
    portal = _portal_vigente_o_404(token)
    cliente = portal.cotizacion.cliente
    destino = redirect('portal_evento', token=portal.token)
    if request.POST.get('acepta_legales') != 'si':
        destino['Location'] += '?privacidad=falta'
        return destino
    if not tiene_aceptacion_vigente(cliente):
        permitidas = {FINALIDAD_MARKETING, FINALIDAD_USO_IMAGEN}
        registrar_desde_portal(request, cliente, [f for f in request.POST.getlist('finalidades') if f in permitidas])
    return destino


@_rate_limit(key='portal_descargar_cotizacion', limit=10, window=60)
def portal_descargar_cotizacion(request, token):
    """Descarga PDF de cotización desde el portal."""
    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion

    from .views import nombre_pdf_cotizacion, obtener_contexto_cotizacion
    return respuesta_pdf(
        'cotizaciones/pdf_recibo.html', obtener_contexto_cotizacion(cotizacion),
        nombre_pdf_cotizacion(cotizacion),
    )

@_rate_limit(key='portal_descargar_plan', limit=10, window=60)
def portal_descargar_plan(request, token):
    """Descarga PDF del plan de pagos desde el portal."""
    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion

    try:
        plan = cotizacion.plan_pago
    except PlanPago.DoesNotExist:
        raise Http404("No hay plan de pagos disponible.")

    from .views import contexto_plan_pagos
    return respuesta_pdf(
        'cotizaciones/pdf_plan_pagos.html', contexto_plan_pagos(cotizacion, plan),
        nombre_archivo('PlanPagos', f"COT-{cotizacion.id:03d}"),
    )


@_rate_limit(key='portal_firmar_contrato', limit=20, window=60)
def portal_firmar_contrato(request, token):
    """Pantalla de firma electrónica del contrato (Issue #318, fase 2).

    POST `accion=codigo` envía el código de verificación; `accion=firmar`
    valida código y trazo y genera el PDF firmado. La lógica vive en
    `services_firma`; aquí solo se traduce a mensajes para el cliente.
    """
    from core_erp.ratelimit import _client_ip

    from .services_firma import (
        VIGENCIA_CODIGO,
        FirmaError,
        contrato_vigente,
        firmar,
        solicitar_codigo,
    )

    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion
    contrato = contrato_vigente(cotizacion)
    if not contrato:
        raise Http404("No hay contrato disponible.")

    error = aviso = None
    if request.method == 'POST' and not tiene_aceptacion_vigente(cotizacion.cliente):
        error = MENSAJE_ACEPTAR_PRIMERO
    elif request.method == 'POST':
        accion = request.POST.get('accion')
        try:
            if accion == 'codigo':
                destino = solicitar_codigo(contrato)
                minutos = int(VIGENCIA_CODIGO.total_seconds() // 60)
                aviso = f"Te enviamos un código a {destino}. Vence en {minutos} minutos."
            elif accion == 'firmar':
                if request.POST.get('acepto') != 'si':
                    raise FirmaError("Confirma que leíste y aceptas el contrato.")
                firmar(
                    contrato,
                    codigo=request.POST.get('codigo', ''),
                    firma_data_url=request.POST.get('firma', ''),
                    nombre=request.POST.get('nombre', ''),
                    ip=_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', ''),
                    acepta_publicidad=request.POST.get('publicidad') == 'si',
                    acepta_transmision=request.POST.get('transmision') == 'si',
                )
                return redirect(f"{request.path}?firmado=1")
        except FirmaError as e:
            error = str(e)

    firma = getattr(contrato, 'firma', None)
    return render(request, 'portal/firmar_contrato.html', {
        'portal': portal,
        'cotizacion': cotizacion,
        'contrato': contrato,
        'firma': firma,
        'codigo_enviado': bool(firma and firma.codigo_hash and not firma.firmado),
        'error': error,
        'aviso': aviso,
    })


@xframe_options_sameorigin  # la pantalla de firma lo muestra en un visor
@_rate_limit(key='portal_descargar_contrato', limit=10, window=60)
def portal_descargar_contrato(request, token):
    """Sirve el contrato PDF desde el portal, sin revelar la URL del storage.

    Antes se redirigía a `contrato.archivo.url`, que en R2 es una URL pública y
    permanente: quedaba en el historial del cliente y podía compartirse —o
    filtrarse por Referer— dando acceso al contrato a cualquiera. Ahora el
    contenido pasa por aquí, donde el token del portal sigue siendo el control
    de acceso, y la respuesta se marca como no cacheable.
    """
    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion

    contrato = cotizacion.contratos.filter(archivo__isnull=False).order_by('-generado_en').first()
    if not contrato or not contrato.archivo:
        raise Http404("No hay contrato disponible.")
    # Firmado, el cliente descarga la versión con la constancia de firma.
    firma = getattr(contrato, 'firma', None)
    campo = firma.archivo_firmado if firma and firma.firmado and firma.archivo_firmado else contrato.archivo

    try:
        archivo = campo.open('rb')
    except (FileNotFoundError, OSError):
        # Heredado de Cloudinary y dado por perdido (la cuenta quedó
        # deshabilitada; ver Memoria en CLAUDE.md).
        raise Http404("El contrato no está disponible en este momento.") from None

    respuesta = FileResponse(
        archivo,
        as_attachment=False,
        filename=nombre_archivo('Contrato', f'COT-{cotizacion.id:03d}'),
        content_type='application/pdf',
    )
    respuesta['Cache-Control'] = 'private, no-store'
    return respuesta


@_rate_limit(key='portal_descargar_guia', limit=10, window=60)
def portal_descargar_guia(request, token):
    """Sirve el PDF de la guía informativa del tipo de servicio de la cotización.

    Es el enlace que manda el WhatsApp de `notificar_guia_evento` (Issue #234)
    — el email adjunta el PDF directamente, esta vista es solo para el canal
    que no puede llevar el archivo adjunto sin una plantilla de Meta más lenta
    de aprobar.
    """
    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion

    guia = GuiaTipoServicio.objects.filter(tipo_servicio=cotizacion.tipo_servicio).first()
    if not guia or not guia.archivo_pdf:
        raise Http404("La guía no está disponible en este momento.")

    try:
        archivo = guia.archivo_pdf.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404("La guía no está disponible en este momento.") from None

    respuesta = FileResponse(
        archivo,
        as_attachment=False,
        filename=f'Guia_{cotizacion.get_tipo_servicio_display()}.pdf',
        content_type='application/pdf',
    )
    respuesta['Cache-Control'] = 'private, no-store'
    return respuesta


_FORMATOS_FACTURA = {
    'pdf': ('archivo_pdf', 'application/pdf'),
    'xml': ('archivo_xml', 'application/xml'),
    'zip': ('archivo_zip', 'application/zip'),
}


@_rate_limit(key='portal_descargar_factura', limit=10, window=60)
def portal_descargar_factura(request, token, solicitud_id, formato):
    """Sirve el PDF/XML/ZIP de una factura ya emitida de esta cotización.

    Mismo criterio que el contrato: el archivo pasa por aquí (el token del
    portal es el control de acceso) en vez de exponer la URL del storage, y
    solo se sirven solicitudes FACTURADA de la cotización del propio portal.
    """
    portal = _portal_vigente_o_404(token)
    if formato not in _FORMATOS_FACTURA:
        raise Http404("Formato no disponible.")
    campo_nombre, content_type = _FORMATOS_FACTURA[formato]

    solicitud = portal.cotizacion.solicitudes_factura.filter(
        pk=solicitud_id, estado='FACTURADA',
    ).first()
    campo = getattr(solicitud, campo_nombre, None) if solicitud else None
    if not campo:
        raise Http404("La factura no está disponible.")

    try:
        archivo = campo.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404("La factura no está disponible en este momento.") from None

    folio = solicitud.uuid_factura or f"SOL-{solicitud.pk:04d}"
    respuesta = FileResponse(
        archivo,
        as_attachment=(formato != 'pdf'),
        filename=f'Factura_{folio}.{formato}',
        content_type=content_type,
    )
    respuesta['Cache-Control'] = 'private, no-store'
    return respuesta


# Mismo criterio de tamaño/formato para una identificación oficial escaneada
# o fotografiada con el celular — suficiente para una foto de buena calidad
# sin abrir la puerta a archivos arbitrarios.
IDENTIFICACION_TIPOS_PERMITIDOS = {'image/jpeg', 'image/png', 'application/pdf'}
IDENTIFICACION_TAMANO_MAXIMO = 8 * 1024 * 1024  # 8 MB


def _destino_visible(destino: str) -> str:
    """El correo se muestra tal cual; un teléfono, enmascarado."""
    from comunicacion.services_codigos import enmascarar_telefono
    return destino if '@' in (destino or '') else enmascarar_telefono(destino)


@_rate_limit(key='portal_cancelacion', limit=20, window=60)
def portal_solicitar_cancelacion(request, token):
    """Solicitud de cambio de fecha o cancelación (Fase 2c). No hay botón que
    cancele: se envía una solicitud, se verifica con un código al correo
    registrado y Dirección decide. Primero se ofrece cambiar la fecha."""
    from datetime import date

    from . import reglas_contrato
    from .models import SolicitudCancelacion
    from .services_cancelacion import CancelacionError, enviar_codigo, iniciar, verificar

    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion
    error = aviso = None
    abierta = SolicitudCancelacion.objects.filter(
        cotizacion=cotizacion, estado__in=SolicitudCancelacion.ESTADOS_ABIERTOS).first()
    if request.method == 'POST' and not tiene_aceptacion_vigente(cotizacion.cliente):
        error = MENSAJE_ACEPTAR_PRIMERO
    elif request.method == 'POST':
        accion = request.POST.get('accion')
        try:
            if accion == 'iniciar':
                fecha = None
                if request.POST.get('fecha_nueva'):
                    try:
                        fecha = date.fromisoformat(request.POST['fecha_nueva'])
                    except ValueError as e:
                        raise CancelacionError('La fecha no es válida.') from e
                abierta = iniciar(cotizacion, canal='PORTAL', tipo=request.POST.get('tipo', ''),
                                  motivo=request.POST.get('motivo', ''), fecha_nueva=fecha)
                aviso = (f"Te enviamos un código a {_destino_visible(abierta.codigo_destino)}. "
                         "Escríbelo abajo para enviar tu solicitud.")
            elif accion == 'reenviar' and abierta is not None:
                aviso = f"Te enviamos un código nuevo a {enviar_codigo(abierta)}."
            elif accion == 'verificar' and abierta is not None:
                verificar(abierta.pk, request.POST.get('codigo', ''))
                abierta = SolicitudCancelacion.objects.get(pk=abierta.pk)
                aviso = "Recibimos tu solicitud. Dirección la revisará y te responderemos por correo y WhatsApp."
        except CancelacionError as e:
            error = str(e)
        if abierta is not None:
            abierta.refresh_from_db()
    return render(request, 'portal/solicitar_cancelacion.html', {
        'portal': portal, 'cotizacion': cotizacion, 'solicitud': abierta, 'error': error, 'aviso': aviso,
        'tabla': reglas_contrato.TABLA_CANCELACION['HOSPEDAJE' if cotizacion.tipo_servicio == 'HOSPEDAJE' else 'SERVICIO'],
        'puede_solicitar': cotizacion.estado == 'CONFIRMADA',
    })


@_rate_limit(key='portal_subir_identificacion', limit=10, window=60)
@require_POST
def portal_subir_identificacion(request, token):
    """
    Sube la identificación oficial (INE) de quien contrata. Se guarda en
    storage privado (ver Cotizacion.identificacion_oficial) — el gate real de
    "obligatoria antes de pagar" vive en
    views_openpay.portal_procesar_pago_openpay, esta vista solo la recibe.
    """
    portal = _portal_vigente_o_404(token)
    cotizacion = portal.cotizacion

    archivo = request.FILES.get('identificacion')
    if not archivo:
        return JsonResponse({'ok': False, 'mensaje': 'Selecciona un archivo.'}, status=400)

    if archivo.content_type not in IDENTIFICACION_TIPOS_PERMITIDOS:
        return JsonResponse({
            'ok': False,
            'mensaje': 'Formato no válido. Sube una foto (JPG/PNG) o un PDF de tu identificación.',
        }, status=400)

    # El content_type lo declara el navegador (falsificable): la firma real
    # del archivo decide, y el nombre se genera aquí, no viene del cliente.
    try:
        extension = validar_archivo(archivo, FIRMAS_IMAGEN_O_PDF, IDENTIFICACION_TAMANO_MAXIMO)
    except ValidationError as exc:
        mensaje = exc.messages[0]
        if mensaje == 'Formato no válido.':
            mensaje = ('Formato no válido. Sube una foto (JPG/PNG) o un PDF de tu identificación. '
                       'Si usas iPhone, elige «Más compatible» o toma la foto en JPG.')
        return JsonResponse({'ok': False, 'mensaje': mensaje}, status=400)
    archivo.name = f'{uuid.uuid4().hex}.{extension}'

    cotizacion.identificacion_oficial = archivo
    cotizacion.save(update_fields=['identificacion_oficial'])

    return JsonResponse({'ok': True, 'mensaje': 'Identificación recibida.'})
