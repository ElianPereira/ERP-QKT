"""
Capa de orquestación de las notificaciones transaccionales del ERP.

Un evento de negocio (cotización, pago, recordatorio) entra por aquí y sale como
Email + WhatsApp. Los triggers —la vista del cotizador, los signals y el comando
de recordatorios— no construyen mensajes ni hablan con Meta/Brevo: solo llaman a
estas funciones.

Reglas que sostienen todo el módulo:

- Cada canal falla por su cuenta. Un error de Brevo no impide el WhatsApp y
  ninguno de los dos revierte la operación de negocio.
- Cada envío lleva clave de idempotencia, así que repetir el trigger no duplica.
- El CTA siempre es la URL del PortalCliente, nunca un enlace de otra parte.
- Los mensajes iniciados por el negocio (pago, recordatorio) van por plantilla
  aprobada; fuera de la ventana de 24 h Meta rechaza el texto libre con 131047.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from comercial import datos_bancarios

from .formato_wa import Aviso, bloques
from .services import (
    alertar_equipo_email,
    enviar_email,
    enviar_whatsapp,
    enviar_whatsapp_template,
    normalizar_telefono_wa,
    texto_plano_wa,
)
from .services_responsables import SIN_DESTINO, destinos_ventas, telefono_de, telefonos_apoyo, telefonos_aviso

logger = logging.getLogger(__name__)


# ─────────────────────────────── Utilidades ────────────────────────────────

def portal_activo(cotizacion):
    """El `PortalCliente` de la cotización (lo crea si falta), o None si está
    desactivado o no se pudo resolver."""
    from comercial.models import PortalCliente
    try:
        portal = getattr(cotizacion, 'portal', None)
        if portal is None:
            portal, _ = PortalCliente.objects.get_or_create(
                cotizacion=cotizacion, defaults={'activo': True}
            )
        return portal if portal.activo else None
    except Exception:
        logger.exception("No se pudo resolver el portal de COT-%s", cotizacion.pk)
        return None


def url_portal(cotizacion) -> str:
    """
    URL canónica del portal del cliente, o '' si no hay portal utilizable.

    Único punto que resuelve la URL: `PortalCliente.get_full_url()`. Antes se
    construía a mano en dos módulos distintos y se desincronizaban.
    """
    portal = portal_activo(cotizacion)
    return portal.get_full_url() if portal else ''


def _nombre_pila(cliente) -> str:
    nombre = (getattr(cliente, 'nombre', '') or '').strip()
    return nombre.split()[0].title() if nombre else 'Hola'


def _dinero(valor) -> str:
    return f"{Decimal(valor or 0):,.2f}"


def _fecha(valor) -> str:
    return valor.strftime('%d/%m/%Y') if valor else '—'


def _tipo_evento(cotizacion) -> str:
    """Nombre del tipo de evento desde el catálogo, no del texto libre del formulario."""
    tipo = getattr(cotizacion, 'tipo_evento', None)
    if tipo is not None:
        return str(tipo)
    return getattr(cotizacion, 'nombre_evento', '') or 'Evento'


def _plantilla(nombre_setting: str) -> str:
    return getattr(settings, nombre_setting, '') or ''


def _seguro(descripcion, funcion, *args, **kwargs):
    """
    Ejecuta un envío aislando su fallo.

    Las comunicaciones son un efecto secundario: que Meta o Brevo estén caídos
    no puede tumbar la cotización ni el pago que las originó.
    """
    try:
        return funcion(*args, **kwargs)
    except Exception:
        logger.exception("Fallo al %s", descripcion)
        return None


def _telefono(cliente) -> str:
    return normalizar_telefono_wa(getattr(cliente, 'telefono', ''))


# ──────────────────────────────── Cotización ────────────────────────────────

def notificar_cotizacion(cotizacion, *, origen: str, whatsapp: bool = True):
    """
    Avisa al cliente de que su cotización está lista.

    `origen` distingue dos eventos que no son el mismo: 'WEB' es el acuse
    inmediato del cotizador público y 'ERP' es la cotización oficial cuando pasa
    a COTIZADA. Una cotización nacida en la web puede recibir después la versión
    del ERP, y ambas deben salir.

    En 'WEB' el cliente acaba de escribir, así que la ventana de 24 h está
    abierta y el texto libre es válido si no hay plantilla configurada. En 'ERP'
    puede haber pasado cualquier tiempo, así que la plantilla es obligatoria.

    Con `whatsapp=False` solo sale el correo: lo usa Kooxi, que entrega el
    enlace en su propia respuesta para no mandar dos mensajes por la misma cotización.
    """
    origen = (origen or '').upper()
    evento = 'web' if origen == 'WEB' else 'erp_cotizada'
    cliente = getattr(cotizacion, 'cliente', None)
    if cliente is None:
        return

    portal = url_portal(cotizacion)
    contexto = {'cotizacion': cotizacion, 'portal_url': portal}

    if cliente.email:
        _seguro(
            'enviar el email de cotización',
            enviar_email,
            cotizacion=cotizacion,
            tipo='COTIZACION',
            destinatario=cliente.email,
            asunto=f"Tu cotización — {cotizacion.nombre_evento}",
            template='comunicacion/email/cotizacion.html',
            context=contexto,
            clave_idempotencia=f"cotizacion:{cotizacion.pk}:{evento}:email",
        )

    telefono = _telefono(cliente)
    if not telefono or not whatsapp:
        return

    clave_wa = f"cotizacion:{cotizacion.pk}:{evento}:whatsapp"
    plantilla = _plantilla('META_WA_PLANTILLA_COTIZACION')
    if plantilla:
        _seguro(
            'enviar el WhatsApp de cotización',
            enviar_whatsapp_template,
            cotizacion=cotizacion,
            tipo='COTIZACION',
            telefono=telefono,
            template_name=plantilla,
            parametros=[
                _nombre_pila(cliente),
                _tipo_evento(cotizacion),
                _fecha(cotizacion.fecha_evento),
                _dinero(cotizacion.precio_final),
                portal,
            ],
            clave_idempotencia=clave_wa,
        )
        return

    if origen != 'WEB':
        # Fuera del cotizador la ventana puede estar cerrada: mandar texto libre
        # fallaría con 131047 y ensuciaría la auditoría con un falso intento.
        from .services import reservar_comunicacion
        comm = _seguro(
            'registrar el WhatsApp de cotización sin plantilla',
            reservar_comunicacion,
            cotizacion=cotizacion, canal='WHATSAPP', tipo='COTIZACION',
            trigger='SIGNAL', destinatario=telefono, asunto='',
            estado='FALLIDO', clave_idempotencia=clave_wa,
            error='META_WA_PLANTILLA_COTIZACION no configurada',
        )
        if comm is not None:
            logger.warning(
                "COT-%s: sin META_WA_PLANTILLA_COTIZACION no se puede notificar por WhatsApp",
                cotizacion.pk,
            )
        return

    _seguro(
        'enviar el WhatsApp de cotización',
        enviar_whatsapp,
        cotizacion=cotizacion,
        tipo='COTIZACION',
        telefono=telefono,
        mensaje=bloques(
            f"Hola {_nombre_pila(cliente)} 👋 Esta es tu cotización:",
            datos=(f"Tipo de evento: {_tipo_evento(cotizacion)}",
                   f"Fecha del evento: {_fecha(cotizacion.fecha_evento)}",
                   f"Total a pagar: *${_dinero(cotizacion.precio_final)}*"),
            enlace=portal, pregunta="Revísala y, si tienes dudas, respóndeme por aquí.",
        ),
        trigger='SIGNAL',
        clave_idempotencia=clave_wa,
    )


class EnvioPortalError(Exception):
    """El portal no se pudo mandar por WhatsApp; el mensaje se muestra tal cual en el admin."""


def enviar_portal_whatsapp(cotizacion):
    """El botón «Enviar portal por WhatsApp» de Cotizaciones.

    Sale por la API, desde el número de Kooxi, igual que los avisos automáticos:
    con la ventana de 24 h abierta va como texto libre; si no, con la plantilla
    de cotización (`META_WA_PLANTILLA_COTIZACION`, que ya lleva el portal). Queda
    en la conversación como mensaje automático para que Kooxi sepa qué recibió
    el cliente. La clave por minuto evita el doble clic sin impedir reenviar.
    """
    from .services_pendientes import ventana_abierta

    cliente = cotizacion.cliente
    telefono = _telefono(cliente)
    if not telefono:
        raise EnvioPortalError(f"{cliente.nombre} no tiene un teléfono válido.")
    portal = url_portal(cotizacion)
    if not portal:
        raise EnvioPortalError("La cotización no tiene un portal activo.")

    folio = f'COT-{cotizacion.pk:03d}'
    clave = f"portal_manual:{cotizacion.pk}:{timezone.now():%Y%m%d%H%M}"
    if ventana_abierta(telefono):
        comm = enviar_whatsapp(
            cotizacion=cotizacion, tipo='COTIZACION', telefono=telefono, trigger='MANUAL',
            mensaje=bloques(
                f"Hola {_nombre_pila(cliente)} 👋 Aquí puedes ver los detalles de tu evento, "
                "tus pagos y tus documentos:",
                enlace=portal, pregunta="Si tienes dudas, respóndeme por aquí.",
            ),
            clave_idempotencia=clave,
        )
    else:
        plantilla = _plantilla('META_WA_PLANTILLA_COTIZACION')
        if not plantilla:
            raise EnvioPortalError(
                "El cliente no ha escrito en las últimas 24 h y no hay plantilla de cotización "
                "configurada (META_WA_PLANTILLA_COTIZACION); WhatsApp no permite mandarle texto libre.")
        comm = enviar_whatsapp_template(
            cotizacion=cotizacion, tipo='COTIZACION', telefono=telefono, trigger='MANUAL',
            template_name=plantilla,
            parametros=[_nombre_pila(cliente), _tipo_evento(cotizacion), _fecha(cotizacion.fecha_evento),
                        _dinero(cotizacion.precio_final), portal],
            clave_idempotencia=clave,
        )

    if comm is None:
        raise EnvioPortalError("Ya se envió hace unos segundos.")
    if comm.estado == 'FALLIDO':
        raise EnvioPortalError(f"WhatsApp no aceptó el mensaje: {comm.error or 'sin detalle'}")
    from .services_agente import registrar_mensaje_automatico
    _seguro('registrar el portal en la conversación', registrar_mensaje_automatico,
            telefono=telefono, wamid=comm.proveedor_id,
            texto=f'El equipo le envió el enlace de su portal de la cotización {folio}.')
    return comm


# ─────────────────────────────────── Pago ───────────────────────────────────

def notificar_pago(pago):
    """Confirma al cliente un pago de ingreso, con el saldo ya recalculado."""
    cotizacion = getattr(pago, 'cotizacion', None)
    cliente = getattr(cotizacion, 'cliente', None) if cotizacion else None
    if cliente is None:
        return

    portal = url_portal(cotizacion)
    total_pagado = cotizacion.total_pagado()
    saldo = cotizacion.saldo_pendiente()

    if cliente.email:
        _seguro(
            'enviar el email de confirmación de pago',
            enviar_email,
            cotizacion=cotizacion, pago=pago,
            tipo='CONFIRMACION_PAGO',
            destinatario=cliente.email,
            asunto=f"Pago recibido — {cotizacion.nombre_evento}",
            template='comunicacion/email/confirmacion_pago.html',
            context={
                'cotizacion': cotizacion, 'pago': pago,
                'total_pagado': total_pagado, 'saldo': saldo,
                'portal_url': portal,
            },
            clave_idempotencia=f"pago:{pago.pk}:email",
        )

    telefono = _telefono(cliente)
    if not telefono:
        return

    # Los parámetros van sin '$': el símbolo vive en el cuerpo aprobado de la
    # plantilla ("Saldo pendiente: ${{4}}"), no en la variable.
    saldo_texto = _dinero(saldo) if saldo > 0 else "0.00 — evento totalmente pagado"
    _seguro(
        'enviar el WhatsApp de confirmación de pago',
        enviar_whatsapp_template,
        cotizacion=cotizacion, pago=pago,
        tipo='CONFIRMACION_PAGO',
        telefono=telefono,
        template_name=_plantilla('META_WA_PLANTILLA_PAGO'),
        parametros=[
            _nombre_pila(cliente),
            _dinero(pago.monto),
            _fecha(pago.fecha_pago),
            saldo_texto,
            portal,
        ],
        clave_idempotencia=f"pago:{pago.pk}:whatsapp",
    )


# ──────────────────────────────── Recordatorio ──────────────────────────────

# Texto de cada recordatorio (`comercial.services_cobranza`): título y cuerpo
# del correo, etiqueta del monto y resumen que queda en la conversación de
# WhatsApp para que Kooxi sepa a qué contesta el cliente.
_TEXTOS_RECORDATORIO = {
    'ABONO': ('Puedes abonar a tu reservación',
              'te recordamos que puedes ir abonando a tu reservación cuando quieras. '
              'El saldo debe quedar liquidado a más tardar en la fecha límite.',
              'Saldo por liquidar', 'puede abonar; el saldo se liquida a más tardar el'),
    'PARCIALIDAD': ('Recordatorio de pago',
                    'te recordamos el siguiente pago de tu plan de pagos.',
                    'Monto a pagar', 'pago de su plan con fecha límite'),
    'LIQUIDACION': ('Liquida tu reservación',
                    'tu reservación debe quedar liquidada a más tardar en la fecha límite.',
                    'Saldo por liquidar', 'debe liquidar el saldo a más tardar el'),
    'VENCIDO': ('Tu reservación tiene saldo pendiente',
                'la fecha límite para liquidar tu reservación ya pasó. Por favor cubre tu saldo lo antes '
                'posible para conservar tu fecha.',
                'Saldo vencido', 'el saldo venció el'),
    'AUMENTO': ('Se actualizó tu reservación',
                'se agregaron servicios a tu reservación y cambió su total. Esto es lo que queda por pagar.',
                'Nuevo saldo', 'se agregaron servicios; nuevo saldo con fecha límite'),
}


def notificar_recordatorio(cotizacion, recordatorio, *, hoy=None, clave=None):
    """Recordatorio de cobro de una venta confirmada, por correo y WhatsApp.

    `recordatorio` sale de `comercial.services_cobranza.recordatorio_del_dia`.
    Idempotente por venta, tipo y día (o por la `clave` que se pase), así que
    correr el comando dos veces el mismo día no duplica. Si el WhatsApp sale,
    queda también en la conversación para que Kooxi tenga el contexto.
    """
    cliente = getattr(cotizacion, 'cliente', None)
    if cliente is None:
        return
    hoy = hoy or timezone.localdate()
    clave = clave or f"recordatorio:{cotizacion.pk}:{recordatorio.tipo}:{hoy.isoformat()}"
    titulo, mensaje, etiqueta, resumen = _TEXTOS_RECORDATORIO[recordatorio.tipo]
    folio = f'COT-{cotizacion.pk:03d}'
    portal_cliente = portal_activo(cotizacion)
    portal = portal_cliente.get_full_url() if portal_cliente else ''

    if cliente.email:
        _seguro(
            'enviar el email de recordatorio',
            enviar_email,
            cotizacion=cotizacion,
            tipo='RECORDATORIO_PAGO',
            destinatario=cliente.email,
            asunto=f"{titulo} — {folio}",
            template='comunicacion/email/recordatorio.html',
            context={
                'cotizacion': cotizacion,
                'titulo': titulo,
                'mensaje': mensaje,
                'etiqueta_monto': etiqueta,
                'monto': recordatorio.monto,
                'fecha_limite': recordatorio.fecha_limite,
                'saldo': recordatorio.saldo,
                'portal_url': portal,
                'instruccion_transferencia': datos_bancarios.instruccion_transferencia(cotizacion),
            },
            trigger='CRON',
            clave_idempotencia=f"{clave}:email",
        )

    telefono = _telefono(cliente)
    if not telefono:
        return
    if portal_cliente is None:
        # El botón «Pagar ahora» lleva el token del portal: sin él Meta rechaza
        # la plantilla. Queda el correo, que dice cómo pagar por transferencia.
        logger.warning("COT-%s sin portal activo: no se manda el recordatorio por WhatsApp", cotizacion.pk)
        return

    cuerpo = [_nombre_pila(cliente), _dinero(recordatorio.monto),
              _fecha(recordatorio.fecha_limite), _dinero(recordatorio.saldo)]
    comm = _seguro(
        'enviar el WhatsApp de recordatorio',
        enviar_whatsapp_template,
        cotizacion=cotizacion,
        tipo='RECORDATORIO_PAGO',
        telefono=telefono,
        template_name=_plantilla('META_WA_PLANTILLA_RECORDATORIO'),
        parametros=cuerpo,
        # Botón «Pagar ahora»: URL dinámica `…/mi-evento/pagar/{{1}}` con el token.
        components=[
            {'type': 'body', 'parameters': [{'type': 'text', 'text': texto_plano_wa(v)} for v in cuerpo]},
            {'type': 'button', 'sub_type': 'url', 'index': '0',
             'parameters': [{'type': 'text', 'text': portal_cliente.token}]},
        ],
        trigger='CRON',
        clave_idempotencia=f"{clave}:whatsapp",
    )
    if comm is not None and comm.estado != 'FALLIDO':
        from .services_agente import registrar_mensaje_automatico
        _seguro(
            'dejar el recordatorio en la conversación', registrar_mensaje_automatico,
            telefono=telefono, wamid=comm.proveedor_id,
            texto=(f'Recordatorio de pago de {folio}: {resumen} {_fecha(recordatorio.fecha_limite)}. '
                   f'Monto ${_dinero(recordatorio.monto)}, saldo total ${_dinero(recordatorio.saldo)}.'),
        )


def avisar_saldo_nuevo(cotizacion_id, precio_antes):
    """Una venta confirmada subió de precio (contra `precio_antes`, el que tenía
    al empezar la transacción) y quedó con saldo: se le avisa al cliente una vez
    por cada total nuevo, aunque ya la hubiera liquidado."""
    _seguro('avisar el saldo nuevo', _avisar_saldo_nuevo, cotizacion_id, precio_antes)


def _avisar_saldo_nuevo(cotizacion_id, precio_antes):
    from comercial.models import Cotizacion
    from comercial.services_cobranza import Recordatorio, fecha_liquidacion
    cot = Cotizacion.objects.select_related('cliente').filter(pk=cotizacion_id).first()
    hoy = timezone.localdate()
    if cot is None or cot.estado != 'CONFIRMADA' or not cot.fecha_evento or cot.fecha_evento <= hoy:
        return
    if cot.precio_final <= precio_antes:
        return
    saldo = cot.saldo_pendiente()
    if saldo <= 0:
        return
    aviso = Recordatorio('AUMENTO', saldo, max(fecha_liquidacion(cot), hoy), saldo)
    notificar_recordatorio(cot, aviso, hoy=hoy, clave=f"saldo_nuevo:{cot.pk}:{precio_antes}:{cot.precio_final}")


def avisar_cobranza_vencida(cotizacion, recordatorio):
    """Saldo vencido: además del recordatorio al cliente, el encargado y
    Dirección lo cobran en persona. Un pendiente por rol y por total."""
    from .services_pendientes import registrar_pendiente
    folio = f'COT-{cotizacion.pk:03d}'
    for rol in ('ENCARGADO', 'DIRECCION'):
        registrar_pendiente(
            titulo=f'Cobrar el saldo de {folio}: venció la fecha para liquidar',
            rol=rol, tipo='ALERTA', severidad='NORMAL', objeto=cotizacion,
            detalle='\n'.join([
                f'Cliente: {cotizacion.cliente}',
                f'Servicio: {_fecha(cotizacion.fecha_evento)}',
                f'Fecha límite: {_fecha(recordatorio.fecha_limite)}',
                f'Saldo: ${_dinero(recordatorio.saldo)}',
                'El cliente ya recibe recordatorios cada 3 días hasta el servicio.',
            ]),
            clave_idempotencia=f'cobranza_vencida:{cotizacion.pk}:{cotizacion.precio_final}:{rol}',
        )


# ────────────────────────── Guía pre-evento (Issue #234) ────────────────────

# Domicilio único de Quinta Ko'ox Tanil (mismo texto que legal/documentos_iniciales/
# reglamento_v1.1.md §1), solo para referencia en el cuerpo del mensaje.
DOMICILIO_QKT = "Carretera Tanil – Ticimul KM 1.920, Umán, Yucatán"

# Ficha real de Google Maps del negocio (confirmada por el propietario), no un
# enlace de búsqueda genérico armado a partir del texto del domicilio: apunta
# directo a la ficha con reseñas/fotos en vez de a un resultado de búsqueda
# que podría no coincidir con el lugar exacto.
MAPS_URL_QKT = (
    "https://www.google.com/maps/place/Quinta+Ko%C2%B4ox+Tanil/"
    "@20.8889293,-89.7032089,17z/data=!3m1!4b1!4m6!3m5!"
    "1s0x8f5613ea09962ecf:0x3a487596f790346c!8m2!3d20.8889293!4d-89.7032089!16s%2Fg%2F11h8f9592m"
)


# La guía sale en cuanto la cotización confirmada entra a esta ventana antes de
# fecha_evento (check-in en Hospedaje), no en un solo día exacto: una venta
# confirmada con menos anticipación, o un día sin cron, antes se quedaba sin
# guía para siempre.
DIAS_ANTICIPACION_GUIA = 3

# Arrendamiento de Mobiliario no tiene un sitio físico al que llegar el día
# del evento, así que no le aplica ninguna guía.
TIPOS_CON_GUIA = ('EVENTO', 'PASADIA', 'HOSPEDAJE')


def cotizaciones_en_ventana_guia(hoy):
    """Confirmadas con guía cuyo evento cae entre `hoy` y hoy + la anticipación."""
    from datetime import timedelta

    from comercial.models import Cotizacion

    return Cotizacion.objects.filter(
        estado='CONFIRMADA',
        tipo_servicio__in=TIPOS_CON_GUIA,
        fecha_evento__range=(hoy, hoy + timedelta(days=DIAS_ANTICIPACION_GUIA)),
    )


def guia_ya_enviada(cotizacion) -> bool:
    """True si ya se intentó mandar la guía al cliente por algún canal.

    Evita releer el PDF del storage en cada corrida del cron o cada guardado de
    la cotización mientras siga en la ventana; la idempotencia real sigue
    siendo la clave de `notificar_guia_evento`.
    """
    from .models import ComunicacionCliente

    return ComunicacionCliente.objects.filter(
        clave_idempotencia__in=[f"guia:{cotizacion.pk}:email", f"guia:{cotizacion.pk}:whatsapp"],
    ).exists()


def notificar_guia_evento(cotizacion):
    """
    Guía informativa (PDF) antes de un Evento/Pasadía/Hospedaje confirmado.

    Se manda una sola vez por cotización —la clave de idempotencia no lleva
    fecha de ejecución, a diferencia de `notificar_recordatorio` que sí se
    repite en varios cortes— así que correr el cron varias veces no duplica
    ni reintenta un envío ya reservado.

    El email adjunta el PDF directamente (`enviar_email(..., adjuntos=...)`).
    El WhatsApp no lleva el PDF adjunto —requeriría una plantilla tipo
    "documento" aprobada por Meta, más lenta— sino un enlace a
    `portal_descargar_guia`, protegido por el token del portal igual que el
    resto de descargas.
    """
    from comercial.models import GuiaTipoServicio

    cliente = getattr(cotizacion, 'cliente', None)
    if cliente is None:
        return

    guia = GuiaTipoServicio.objects.filter(tipo_servicio=cotizacion.tipo_servicio).first()
    if guia is None or not guia.archivo_pdf:
        logger.warning(
            "COT-%s: no hay GuiaTipoServicio configurada para %s; la guía no se envía",
            cotizacion.pk, cotizacion.tipo_servicio,
        )
        _seguro(
            'avisar al equipo que falta la guía configurada',
            alertar_equipo_email,
            cotizacion,
            asunto=f"⚠️ Falta la guía de {cotizacion.get_tipo_servicio_display()} — COT-{cotizacion.pk:03d}",
            cuerpo=(
                f"La cotización COT-{cotizacion.pk:03d} ({cotizacion.get_tipo_servicio_display()}) "
                f"tiene fecha de evento el {cotizacion.fecha_evento} y le tocaba recibir "
                f"la guía automática, pero no hay un PDF configurado en Eventos → Guías. "
                f"Súbelo desde el admin para que el próximo caso sí se envíe."
            ),
            clave_idempotencia=f"guia:{cotizacion.pk}:falta_config",
        )
        return

    portal = url_portal(cotizacion)
    maps_url = MAPS_URL_QKT

    if cliente.email:
        try:
            contenido_pdf = guia.archivo_pdf.read()
        except Exception:
            logger.exception("COT-%s: no se pudo leer el PDF de la guía", cotizacion.pk)
            contenido_pdf = None

        adjuntos = []
        if contenido_pdf:
            nombre_archivo = f"Guia_{cotizacion.get_tipo_servicio_display()}.pdf"
            adjuntos = [(nombre_archivo, contenido_pdf, 'application/pdf')]

        _seguro(
            'enviar el email de guía pre-evento',
            enviar_email,
            cotizacion=cotizacion,
            tipo='EVENTO_PROXIMO',
            destinatario=cliente.email,
            asunto=f"Tu guía — {cotizacion.nombre_evento}",
            template='comunicacion/email/guia_evento.html',
            context={
                'cotizacion': cotizacion,
                'portal_url': portal,
                'maps_url': maps_url,
                'wa_numero': normalizar_telefono_wa(getattr(settings, 'META_WA_KOOXI_NUMERO', '')),
            },
            trigger='CRON',
            adjuntos=adjuntos,
            clave_idempotencia=f"guia:{cotizacion.pk}:email",
        )

    telefono = _telefono(cliente)
    if not telefono:
        return

    # Enlace a la descarga protegida del portal, no al PDF directo: la vista
    # resuelve el tipo de servicio de la cotización y sirve el archivo, sin
    # exponer la URL real del storage.
    url_guia = f"{portal}guia.pdf" if portal else ''
    _seguro(
        'enviar el WhatsApp de guía pre-evento',
        enviar_whatsapp_template,
        cotizacion=cotizacion,
        tipo='EVENTO_PROXIMO',
        telefono=telefono,
        template_name=_plantilla('META_WA_PLANTILLA_GUIA'),
        parametros=[
            _nombre_pila(cliente),
            _fecha(cotizacion.fecha_evento),
            url_guia,
        ],
        trigger='CRON',
        clave_idempotencia=f"guia:{cotizacion.pk}:whatsapp",
    )


def _leer_archivo(campo):
    """Bytes de un FileField, o None si no hay archivo o no se puede leer."""
    if not campo:
        return None
    try:
        with campo.open('rb') as f:
            return f.read()
    except Exception:
        logger.exception("No se pudo leer %s", campo.name)
        return None


def notificar_factura(solicitud):
    """
    Manda al cliente su factura (PDF + XML, o el ZIP) en cuanto el contador la
    sube y la solicitud pasa a FACTURADA.

    Una sola vez por solicitud: la clave de idempotencia no lleva fecha, así
    que reguardar la solicitud no reenvía. Solo email: WhatsApp no puede
    adjuntar archivos sin una plantilla tipo documento aprobada por Meta, y
    la factura también queda descargable desde el portal. Las facturas a
    Público en General no se envían: el cliente no puede deducirlas y no
    pidió factura.
    """
    from comunicacion.models import ComunicacionCliente
    from facturacion.models import RFC_PUBLICO_GENERAL

    cliente = solicitud.cliente
    if not cliente or not cliente.email or solicitud.rfc == RFC_PUBLICO_GENERAL:
        return None
    clave = f"factura:{solicitud.pk}:email"
    # Atajo antes de bajar los archivos del storage en cada reguardado; la
    # garantía real contra duplicados es la reserva de `enviar_email`.
    if ComunicacionCliente.objects.filter(clave_idempotencia=clave).exists():
        return None

    folio = solicitud.uuid_factura or f"SOL-{solicitud.pk:04d}"
    adjuntos = []
    for campo, extension, mime in (
        (solicitud.archivo_pdf, 'pdf', 'application/pdf'),
        (solicitud.archivo_xml, 'xml', 'application/xml'),
    ):
        contenido = _leer_archivo(campo)
        if contenido:
            adjuntos.append((f"Factura_{folio}.{extension}", contenido, mime))
    if not adjuntos:
        contenido = _leer_archivo(solicitud.archivo_zip)
        if contenido:
            adjuntos.append((f"Factura_{folio}.zip", contenido, 'application/zip'))
    if not adjuntos:
        logger.warning("SOL-%s FACTURADA sin archivos legibles; no se envía al cliente", solicitud.pk)
        return None

    cotizacion = solicitud.cotizacion
    nombre_doc = 'nota de crédito' if solicitud.es_nota_credito else 'factura'
    return _seguro(
        'enviar la factura al cliente',
        enviar_email,
        cotizacion=cotizacion,
        pago=solicitud.pago,
        tipo='FACTURA',
        destinatario=cliente.email,
        asunto=f"Tu {nombre_doc} — {cotizacion.nombre_evento}" if cotizacion else f"Tu {nombre_doc}",
        template='comunicacion/email/factura.html',
        context={
            'solicitud': solicitud,
            'cliente': cliente,
            'portal_url': url_portal(cotizacion) if cotizacion else '',
            'wa_numero': normalizar_telefono_wa(getattr(settings, 'META_WA_KOOXI_NUMERO', '')),
        },
        adjuntos=adjuntos,
        clave_idempotencia=clave,
    )


# ─────────────────────────────── Contrato ───────────────────────────────

def notificar_contrato_listo(contrato):
    """Avisa al cliente que su contrato ya está en el portal para firmarlo.

    Solo por correo: no hay plantilla de WhatsApp aprobada para este aviso y
    un texto libre fuera de la ventana de 24 h no llegaría.
    """
    cotizacion = contrato.cotizacion
    cliente = getattr(cotizacion, 'cliente', None)
    if cliente is None or not cliente.email:
        return
    _seguro(
        'enviar el aviso de contrato listo para firmar',
        enviar_email,
        cotizacion=cotizacion,
        tipo='CONTRATO',
        destinatario=cliente.email,
        asunto=f"Tu contrato {contrato.numero} está listo para firmar",
        template='comunicacion/email/contrato_listo.html',
        context={'cotizacion': cotizacion, 'contrato': contrato, 'portal_url': url_portal(cotizacion)},
        clave_idempotencia=f"contrato:{contrato.pk}:listo:email",
    )


def alertar_equipo_contrato_fallido(cotizacion):
    """El contrato automático no se pudo generar: alguien debe emitirlo a mano."""
    folio = f"COT-{cotizacion.pk:03d}"
    _seguro(
        'avisar al equipo que el contrato automático falló',
        alertar_equipo_email,
        cotizacion,
        asunto=f"No se pudo generar el contrato — {folio}",
        cuerpo=(
            f"La cotización {folio} quedó confirmada, pero el contrato no se pudo "
            "generar automáticamente. Emítelo desde el admin con «Generar contrato»; "
            "el detalle del error está en el log del servidor."
        ),
        clave_idempotencia=f"cotizacion:{cotizacion.pk}:contrato_fallido:email",
    )


# ─────────────────────────── Alerta interna al equipo ───────────────────────

def alertar_equipo_nueva_cotizacion(cotizacion):
    """
    Avisa al negocio de que entró una cotización por el cotizador público.

    Va a los números del directorio de responsables (`telefonos_aviso`) —sin
    números hardcodeados: eso hacía que estas alertas se perdieran— más
    una copia por correo, para que quede registro aunque WhatsApp falle.

    El destino es un número externo cualquiera, así que la ventana de 24 h le
    aplica igual: si se configura `META_WA_PLANTILLA_ALERTA_INTERNA` la alerta va por
    plantilla y llega siempre; si no, va como texto libre y solo llega mientras
    la ventana esté abierta.
    """
    portal = url_portal(cotizacion)
    tipo_evento = _tipo_evento(cotizacion)
    fecha = _fecha(cotizacion.fecha_evento)
    total = _dinero(cotizacion.precio_final)
    folio = f"COT-{cotizacion.pk:03d}"

    cuerpo = (
        f"🔔 Nueva cotización web ({folio})\n\n"
        f"Tipo de evento: {tipo_evento}\n"
        f"Fecha: {fecha}\n"
        f"Total a pagar: ${total}\n"
        f"URL: {portal}"
    )
    if cotizacion.como_nos_encontro:
        cuerpo += f"\nNos encontró por: {cotizacion.como_nos_encontro}"
    if cotizacion.notas_cliente:
        cuerpo += f"\nNotas del cliente: {cotizacion.notas_cliente}"
    atendido_por = cotizacion.vendedor.nombre if cotizacion.vendedor_id else ''
    if atendido_por:
        cuerpo += f"\nAtendido por: {atendido_por}"

    _seguro(
        'enviar la copia por email de la alerta interna',
        alertar_equipo_email,
        cotizacion,
        asunto=f"Nueva cotización web — {folio}",
        cuerpo=cuerpo,
        clave_idempotencia=f"cotizacion:{cotizacion.pk}:alerta_equipo:email",
    )

    mensaje = Aviso(
        titulo=f'Nueva cotización web ({folio})', categoria='Cotización',
        lineas=[f'Tipo de evento: {tipo_evento}', f'Fecha: {fecha}', f'Total a pagar: ${total}',
                *([f'Nos encontró por: {cotizacion.como_nos_encontro}'] if cotizacion.como_nos_encontro else []),
                *([f'Notas del cliente: {cotizacion.notas_cliente}'] if cotizacion.notas_cliente else []),
                *([f'Atendido por: {atendido_por}'] if atendido_por else [])],
        enlace=portal).texto()

    destinos = destinos_ventas()
    if not destinos:
        logger.error(
            "%s: %s; la alerta interna de "
            "WhatsApp no se envía (la cotización se creó correctamente)", folio, SIN_DESTINO,
        )
        return

    clave = f"cotizacion:{cotizacion.pk}:alerta_equipo:whatsapp"
    plantilla = _plantilla('META_WA_PLANTILLA_ALERTA_INTERNA')
    for destino in destinos:
        if plantilla:
            _seguro(
                'enviar la alerta interna por WhatsApp',
                enviar_whatsapp_template,
                cotizacion=cotizacion,
                tipo='OTRO',
                telefono=destino,
                template_name=plantilla,
                parametros=[tipo_evento, fecha, total, portal],
                clave_idempotencia=f"{clave}:{destino}",
            )
            continue
        _seguro(
            'enviar la alerta interna por WhatsApp',
            enviar_whatsapp,
            cotizacion=cotizacion,
            tipo='OTRO',
            telefono=destino,
            mensaje=mensaje,
            clave_idempotencia=f"{clave}:{destino}",
        )


def alertar_equipo_pago(pago):
    """
    Avisa al negocio de que se acreditó un pago (Openpay o registrado a mano).

    Mismo patrón que `alertar_equipo_nueva_cotizacion`: copia por email a
    `ALERTAS_INTERNAS_EMAIL` + WhatsApp a los números del directorio de
    responsables, sin números hardcodeados. No dispara para reembolsos —es otro tipo de evento, esta
    alerta es solo para pagos de ingreso ya acreditados.
    """
    cotizacion = getattr(pago, 'cotizacion', None)
    if cotizacion is None:
        return
    cliente = getattr(cotizacion, 'cliente', None)

    portal = url_portal(cotizacion)
    folio = f"COT-{cotizacion.pk:03d}"
    monto = _dinero(pago.monto)
    saldo = cotizacion.saldo_pendiente()
    saldo_texto = _dinero(saldo) if saldo > 0 else "0.00 — evento totalmente pagado"
    nombre_cliente = getattr(cliente, 'nombre', '') or 'Cliente sin nombre'
    metodo = pago.get_metodo_display()

    cuerpo = (
        f"💰 Pago acreditado ({folio})\n\n"
        f"Cliente: {nombre_cliente}\n"
        f"Evento: {cotizacion.nombre_evento}\n"
        f"Monto pagado: ${monto} — {metodo}\n"
        f"Saldo pendiente: ${saldo_texto}\n"
        f"URL: {portal}"
    )

    _seguro(
        'enviar la copia por email de la alerta de pago',
        alertar_equipo_email,
        cotizacion,
        pago=pago,
        asunto=f"Pago acreditado — {folio}",
        cuerpo=cuerpo,
        clave_idempotencia=f"pago:{pago.pk}:alerta_equipo:email",
    )

    mensaje = Aviso(
        titulo=f'Pago acreditado ({folio})', categoria='Pago',
        lineas=[f'Cliente: {nombre_cliente}', f'Evento: {cotizacion.nombre_evento}',
                f'Monto pagado: ${monto} — {metodo}', f'Saldo pendiente: ${saldo_texto}'],
        enlace=portal).texto()

    destinos = list(dict.fromkeys(telefonos_aviso('ENCARGADO') + telefonos_apoyo('PAGOS')))
    if not destinos:
        logger.error(
            "%s: %s; la alerta interna de "
            "pago no se envía por WhatsApp (el pago se registró correctamente)",
            folio, SIN_DESTINO,
        )
        return

    clave = f"pago:{pago.pk}:alerta_equipo:whatsapp"
    plantilla = _plantilla('META_WA_PLANTILLA_ALERTA_PAGO')
    for destino in destinos:
        if plantilla:
            _seguro(
                'enviar la alerta de pago por WhatsApp',
                enviar_whatsapp_template,
                cotizacion=cotizacion,
                pago=pago,
                tipo='OTRO',
                telefono=destino,
                template_name=plantilla,
                parametros=[folio, nombre_cliente, monto, saldo_texto],
                clave_idempotencia=f"{clave}:{destino}",
            )
            continue
        _seguro(
            'enviar la alerta de pago por WhatsApp',
            enviar_whatsapp,
            cotizacion=cotizacion,
            pago=pago,
            tipo='OTRO',
            telefono=destino,
            mensaje=mensaje,
            clave_idempotencia=f"{clave}:{destino}",
        )


# ────────────────────────── Contracargo (chargeback) ────────────────────────

ESTADOS_CONTRACARGO = {
    'EN_DISPUTA': 'Contracargo en disputa', 'GANADO': 'Contracargo ganado',
    'PERDIDO': 'Contracargo perdido',
}


def _pendiente_contracargo(contracargo, cotizacion, folio, monto, cliente):
    """Un pendiente URGENTE para Dirección por cada estado del contracargo."""
    from .services_pendientes import registrar_pendiente
    partes = [f"Monto ${monto}."]
    if cliente:
        partes.append(f"Cliente: {cliente}.")
    if contracargo.estado == 'EN_DISPUTA':
        limite = _fecha(contracargo.fecha_limite_evidencia) if contracargo.fecha_limite_evidencia else None
        if limite:
            partes.append(f"Fecha límite para responder: {limite}.")
    if getattr(contracargo, 'evidencia_enviada', False):
        partes.append("La evidencia ya se envió a Openpay (automática o manual).")
    if contracargo.requiere_vinculacion_manual:
        partes.append("Falta vincularlo a una cotización en el admin.")
    registrar_pendiente(
        titulo=f"{ESTADOS_CONTRACARGO.get(contracargo.estado, 'Evento de contracargo')} — {folio}",
        tipo='CONTRACARGO', severidad='URGENTE', rol='DIRECCION', objeto=cotizacion,
        detalle=' '.join(partes),
        clave_idempotencia=f"contracargo:{contracargo.pk}:{contracargo.estado}")


def alertar_equipo_contracargo(contracargo):
    """
    Avisa al negocio de un contracargo de Openpay — mismo patrón que
    `alertar_equipo_pago`/`alertar_equipo_nueva_cotizacion`. Se llama una vez
    por cada transición de estado real (nunca por un reintento del mismo
    evento — ver `services_openpay.py::procesar_webhook_contracargo`).

    El mensaje cambia según el estado: `EN_DISPUTA` es urgente y lleva el
    plazo límite para mandar evidencia a Openpay (3 días hábiles desde la
    notificación, confirmado con soporte — sin eso, no hay nada que disputar
    cuando se cumpla el plazo). `GANADO`/`PERDIDO` son el resultado final.
    """
    cotizacion = contracargo.cotizacion
    folio = f"COT-{cotizacion.pk:03d}" if cotizacion else "sin vincular"
    monto = _dinero(contracargo.monto) if contracargo.monto is not None else "—"
    cliente = getattr(getattr(cotizacion, 'cliente', None), 'nombre', '') if cotizacion else ''

    if contracargo.estado == 'EN_DISPUTA':
        titulo = "🚨 Contracargo recibido — acción requerida"
        limite = _fecha(contracargo.fecha_limite_evidencia) if contracargo.fecha_limite_evidencia else "—"
        cuerpo_estado = (
            f"Se abrió una disputa por ${monto}. Si quieren contestarla, hay que "
            f"reunir evidencia y mandarla a soporte@openpay.mx antes del {limite} "
            f"(3 días hábiles) — pasada esa fecha ya no se puede disputar."
        )
    elif contracargo.estado == 'GANADO':
        titulo = "✅ Contracargo ganado"
        cuerpo_estado = f"El banco falló a favor del comercio. Se regresaron ${monto}."
    elif contracargo.estado == 'PERDIDO':
        titulo = "❌ Contracargo perdido"
        cuerpo_estado = f"El banco falló a favor del cliente. Se descontaron ${monto} de la cuenta."
    else:
        titulo = "⚠️ Evento de contracargo sin reconocer"
        cuerpo_estado = (
            f"Openpay mandó un evento de contracargo ({contracargo.event_type!r}) que no "
            f"está en el catálogo conocido — revisar manualmente en el admin."
        )

    cuerpo = (
        f"{titulo} ({folio})\n\n"
        + (f"Cliente: {cliente}\n" if cliente else "")
        + cuerpo_estado
    )
    if contracargo.requiere_vinculacion_manual:
        cuerpo += (
            "\n\n⚠️ No se pudo vincular automáticamente a una cotización — "
            "revisar el payload crudo en /admin/comercial/contracargo/ y "
            "enlazarlo a mano."
        )

    _seguro('dejar el pendiente del contracargo', _pendiente_contracargo,
            contracargo, cotizacion, folio, monto, cliente)

    _seguro(
        'enviar la copia por email de la alerta de contracargo',
        alertar_equipo_email,
        cotizacion,
        pendiente=False,
        asunto=f"{titulo} — {folio}",
        cuerpo=cuerpo,
        clave_idempotencia=f"contracargo:{contracargo.pk}:{contracargo.estado}:email",
    )

    destino = telefono_de('DIRECCION')
    if not destino:
        logger.error(
            "Contracargo %s: %s; la alerta "
            "interna de WhatsApp no se envía (el contracargo se registró igual)",
            contracargo.openpay_id, SIN_DESTINO,
        )
        return

    clave = f"contracargo:{contracargo.pk}:{contracargo.estado}:whatsapp:{destino}"
    plantilla = _plantilla('META_WA_PLANTILLA_ALERTA_CONTRACARGO')
    if plantilla:
        _seguro(
            'enviar la alerta de contracargo por WhatsApp',
            enviar_whatsapp_template,
            cotizacion=cotizacion,
            tipo='OTRO',
            telefono=destino,
            template_name=plantilla,
            parametros=[folio, contracargo.get_estado_display(), monto],
            clave_idempotencia=clave,
        )
        return

    mensaje = Aviso(
        titulo=f'{titulo} ({folio})', categoria='Contracargo', urgente=contracargo.estado == 'EN_DISPUTA',
        lineas=[*([f'Cliente: {cliente}'] if cliente else []), cuerpo_estado,
                *(['No se pudo vincular a una cotización: enlázalo a mano en /admin/comercial/contracargo/']
                  if contracargo.requiere_vinculacion_manual else [])]).texto()
    _seguro(
        'enviar la alerta de contracargo por WhatsApp',
        enviar_whatsapp,
        cotizacion=cotizacion,
        tipo='OTRO',
        telefono=destino,
        mensaje=mensaje,
        clave_idempotencia=clave,
    )


def _anotar_evidencia_pendiente(contracargo):
    """El pendiente del contracargo en disputa registra que el ERP ya mandó la evidencia."""
    from .models import Pendiente
    pendiente = Pendiente.objects.filter(
        clave_idempotencia=f"contracargo:{contracargo.pk}:EN_DISPUTA", estado='ABIERTO').first()
    if pendiente is not None and 'evidencia' not in pendiente.detalle.lower():
        pendiente.detalle = (pendiente.detalle + ' El ERP ya envió la evidencia automática a Openpay.').strip()
        pendiente.save(update_fields=['detalle', 'updated_at'])


def alertar_equipo_evidencia_automatica(contracargo):
    """
    Avisa al negocio de que el ERP mandó solo la evidencia de un contracargo
    a Openpay — el envío automático de última instancia (Issue #305), disparado
    cuando faltan ≤24h para `fecha_limite_evidencia` y nadie lo había mandado a
    mano. El propietario debe enterarse de que el sistema actuó por él, no
    descubrirlo después. Solo email: es informativo, no urgente (la acción ya
    se ejecutó), a diferencia de `alertar_equipo_contracargo`.
    """
    cotizacion = contracargo.cotizacion
    folio = f"COT-{cotizacion.pk:03d}" if cotizacion else "sin vincular"
    monto = _dinero(contracargo.monto) if contracargo.monto is not None else "—"

    cuerpo = (
        f"🤖 Evidencia enviada automáticamente ({folio})\n\n"
        f"Nadie marcó como enviada la evidencia del contracargo {contracargo.openpay_id} "
        f"y se acercaba el plazo límite ({_fecha(contracargo.fecha_limite_evidencia)}), así "
        f"que el ERP la mandó solo a soporte@openpay.mx para no perder la disputa por no "
        f"reaccionar a tiempo. Monto en disputa: ${monto}."
    )

    _seguro('anotar la evidencia automática en el pendiente', _anotar_evidencia_pendiente, contracargo)
    _seguro(
        'enviar la alerta de evidencia automática de contracargo',
        alertar_equipo_email,
        cotizacion,
        asunto=f"🤖 Evidencia de contracargo enviada automáticamente — {folio}",
        cuerpo=cuerpo,
        clave_idempotencia=f"contracargo:{contracargo.pk}:evidencia_auto:email",
    )


# ──────────────────────── Seguimiento sin pago (#366, Fase 2a) ──────────────

# Margen para recuperar una corrida que no se hizo, sin escribirle a quien
# cotizó hace semanas cuando el cron se activa por primera vez.
SEGUIMIENTO_MARGEN_DIAS = 4

# Tres pasos, a lo más uno por cotización cada 20 h. DIA3 conserva su plantilla
# (`META_WA_PLANTILLA_SEGUIMIENTO`) y su clave histórica; los otros dos son
# plantillas nuevas y, sin ellas, ese paso no se manda.
PASO_DIA1 = 'DIA1'
PASO_DIA3 = 'DIA3'
PASO_FECHA = 'FECHA'
PASOS = (PASO_FECHA, PASO_DIA3, PASO_DIA1)  # prioridad: el más urgente primero
PLANTILLA_DEL_PASO = {
    PASO_DIA1: 'META_WA_PLANTILLA_SEGUIMIENTO_DIA1',
    PASO_DIA3: 'META_WA_PLANTILLA_SEGUIMIENTO',
    PASO_FECHA: 'META_WA_PLANTILLA_SEGUIMIENTO_FECHA',
}
SEGUIMIENTO_DIAS_DIA1 = 1
FECHA_CERCANA_DIAS = 14          # faltan ≤ 14 días para su fecha
FECHA_ANTIGUEDAD_MAX_DIAS = 45   # no reabrir cotizaciones viejas al activar el paso
SEGUIMIENTO_ENTRE_PASOS = timedelta(hours=20)


def clave_seguimiento(cotizacion, paso: str) -> str:
    if paso == PASO_DIA3:
        return f'seguimiento:{cotizacion.pk}:whatsapp'  # clave histórica del paso único
    return f'seguimiento:{cotizacion.pk}:{paso.lower()}:whatsapp'


def _fecha_por_ocuparse(cotizacion, hoy) -> bool:
    """Su fecha está por ocuparse: faltan ≤ 14 días, o otra cotización de la
    misma fecha ya avanzó (tiene pagos) sin haber apartado todavía la fecha."""
    from comercial.models import Cotizacion

    if cotizacion.fecha_evento <= hoy + timedelta(days=FECHA_CERCANA_DIAS):
        return True
    return (Cotizacion.objects
            .filter(fecha_evento=cotizacion.fecha_evento, estado__in=Cotizacion.ESTADOS_SIN_APARTAR,
                    pagos__isnull=False)
            .exclude(pk=cotizacion.pk).exists())


def cotizaciones_para_seguimiento(hoy, paso: str = PASO_DIA3):
    """Cotizaciones sin pago que están en la ventana de un paso del seguimiento.

    Solo BORRADOR/COTIZADA con fecha futura; el filtro de pagos, de
    consentimiento y de fecha libre se aplica en `notificar_seguimiento`, que
    es donde se decide si se manda. DIA1/DIA3 miran la antigüedad de la
    cotización; FECHA, que se cumpla `_fecha_por_ocuparse`.
    """
    from comercial.models import Cotizacion

    base = (Cotizacion.objects
            .filter(estado__in=Cotizacion.ESTADOS_SIN_APARTAR, fecha_evento__gt=hoy, pagos__isnull=True)
            .select_related('cliente').order_by('id'))
    if paso == PASO_FECHA:
        candidatas = base.filter(
            created_at__date__lte=hoy - timedelta(days=SEGUIMIENTO_DIAS_DIA1),
            created_at__date__gte=hoy - timedelta(days=FECHA_ANTIGUEDAD_MAX_DIAS))
        return [c for c in candidatas if _fecha_por_ocuparse(c, hoy)]
    dias = SEGUIMIENTO_DIAS_DIA1 if paso == PASO_DIA1 else getattr(settings, 'ERP_KOOXI_SEGUIMIENTO_DIAS', 3)
    hasta = hoy - timedelta(days=dias)
    desde = hasta - timedelta(days=SEGUIMIENTO_MARGEN_DIAS)
    return base.filter(created_at__date__gte=desde, created_at__date__lte=hasta)


def ventanas_de_seguimiento(hoy) -> dict:
    """{paso: ids de cotización en su ventana}, solo de los pasos con plantilla."""
    return {paso: {c.pk for c in cotizaciones_para_seguimiento(hoy, paso)}
            for paso in PASOS if _plantilla(PLANTILLA_DEL_PASO[paso])}


def paso_pendiente(cotizacion, ventanas, ahora=None):
    """El paso que toca mandarle hoy (o None): el más urgente cuya ventana se
    cumple, con plantilla, sin enviar antes y sin otro seguimiento en 20 h."""
    from .models import ComunicacionCliente

    ahora = ahora or timezone.now()
    if ComunicacionCliente.objects.filter(
            cotizacion=cotizacion, tipo='SEGUIMIENTO', fecha_envio__gte=ahora - SEGUIMIENTO_ENTRE_PASOS).exists():
        return None
    enviados = set(ComunicacionCliente.objects.filter(
        clave_idempotencia__in=[clave_seguimiento(cotizacion, p) for p in PASOS]
    ).values_list('clave_idempotencia', flat=True))
    for i, paso in enumerate(PASOS):
        if cotizacion.pk not in ventanas.get(paso, ()):
            continue
        # Nunca hacia atrás: ya mandado este paso o uno más urgente, no se manda.
        if any(clave_seguimiento(cotizacion, p) in enviados for p in PASOS[:i + 1]):
            continue
        return paso
    return None


def motivo_para_no_seguir(cotizacion) -> str:
    """'' si toca mandar el seguimiento; si no, por qué no."""
    from legal.services import LegalService

    from .services_bajas import dado_de_baja

    if cotizacion.venta_retirada:
        return 'el servicio ya no se ofrece'
    cliente = cotizacion.cliente
    if not _telefono(cliente):
        return 'sin teléfono'
    if not LegalService.cliente_acepto(cliente, 'MARKETING'):
        return 'no aceptó promociones (MARKETING)'
    if dado_de_baja(_telefono(cliente), cliente):
        return 'pidió no recibir más mensajes (BAJA)'
    if not cotizacion.fecha_disponible_detalle()[0]:
        return 'la fecha ya no está disponible'
    return ''


_RESUMEN_PASO = {
    PASO_DIA1: 'sigue disponible; se le invitó a escribir si tiene dudas o quiere apartar la fecha.',
    PASO_DIA3: 'sigue disponible; se le invitó a escribir si tiene dudas o quiere apartar la fecha.',
    PASO_FECHA: 'tiene la fecha por ocuparse; se le avisó que se aparta con el primer pago.',
}


def notificar_seguimiento(cotizacion, paso: str = PASO_DIA3):
    """Una plantilla al cliente según el paso del seguimiento. Idempotente.

    Si sale, queda también en la conversación de WhatsApp como mensaje
    automático, para que el agente sepa a qué está contestando el cliente.
    """
    plantilla = _plantilla(PLANTILLA_DEL_PASO[paso])
    if not plantilla or motivo_para_no_seguir(cotizacion):
        return None
    cliente = cotizacion.cliente
    parametros = [
        _nombre_pila(cliente),
        f'COT-{cotizacion.pk:03d}',
        _fecha(cotizacion.fecha_evento),
        _dinero(cotizacion.precio_final),
        url_portal(cotizacion),
    ]
    comm = _seguro(
        'enviar el WhatsApp de seguimiento', enviar_whatsapp_template,
        cotizacion=cotizacion, tipo='SEGUIMIENTO', telefono=_telefono(cliente),
        template_name=plantilla, parametros=parametros, trigger='CRON',
        clave_idempotencia=clave_seguimiento(cotizacion, paso),
    )
    if comm is not None and comm.estado != 'FALLIDO':
        from .services_agente import registrar_mensaje_automatico
        registrar_mensaje_automatico(
            telefono=_telefono(cliente), wamid=comm.proveedor_id,
            texto=(f'Seguimiento: la cotización {parametros[1]} para el {parametros[2]} '
                   f'(total ${parametros[3]}) {_RESUMEN_PASO[paso]}'),
        )
    return comm
