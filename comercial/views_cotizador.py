"""
Cotizador Público — comercial/views_cotizador.py
=================================================
Flujo:
- Crea Cliente (reutiliza si ya existe por teléfono)
- Crea Cotización BORRADOR con items reales del catálogo
- Crea PortalCliente automáticamente
- Alerta al negocio y notifica al cliente (email + WhatsApp) vía
  comunicacion.services_notificaciones
- Retorna URL del portal para redirigir al cliente

Rutas:
  GET  /cotizar/         → Formulario multi-paso
  POST /cotizar/enviar/  → Procesa y crea en ERP → JSON
  GET  /cotizar/gracias/ → Fallback de confirmación
"""

import json
import logging
import math
import re
import uuid
from datetime import datetime, timedelta
from datetime import time as dt_time
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core_erp import impuestos
from core_erp.horarios import formato_hora_ampm
from core_erp.ratelimit import rate_limit
from facturacion.choices import uso_cfdi_compatible

from .forms_cotizador import TIPO_EVENTO_CHOICES, CotizadorEnviarForm
from .models import (
    Cliente,
    Cotizacion,
    ImagenLanding,
    ItemCotizacion,
    PortalCliente,
    Producto,
    TipoEvento,
)
from .reglas_eventos import (
    DESCRIPCION_NIVEL_PASADIA,
    MAX_PERSONAS_EVENTO,
    MAX_PERSONAS_EXTRA_POR_HABITACION,
    MAX_PERSONAS_PASADIA,
    MIN_PERSONAS_PERSONALIZADO_EVENTO,
)
from .roles_cotizador import normalizar as _normalizar
from .services_descuentos import ContextoDescuento, DescuentoService

logger = logging.getLogger(__name__)

# Duración de los servicios, en un solo sitio: la usan el cálculo de horas
# extra, el horario que se guarda en la cotización y el texto que ve el
# cliente. El JS de la plantilla replica estos mismos valores.
HORAS_BASE_EVENTO = 6          # incluidas en el paquete; a partir de aquí se cobra hora extra
MAX_HORAS_EXTRA_EVENTO = 3     # tope de horas extra que el cliente puede agregar sobre las base
HORAS_MAX_EVENTO = HORAS_BASE_EVENTO + MAX_HORAS_EXTRA_EVENTO
HORA_INICIO_PASADIA = dt_time(11, 0)
HORA_FIN_PASADIA = dt_time(19, 0)
HORAS_PASADIA = 8

# Check-in/check-out de Hospedaje: coincide con lo ya publicado y vigente en
# el Reglamento y los Términos y Condiciones (sección de hospedaje) — no
# cambiar sin actualizar esos documentos también.
HORA_INICIO_HOSPEDAJE = dt_time(14, 0)
HORA_FIN_HOSPEDAJE = dt_time(10, 0)
NOCHES_HOSPEDAJE_MIN = 1
NOCHES_HOSPEDAJE_MAX = 30


# ─── Helpers (reutilizados del webhook) ─────────────────────────────────────────────────────

def _buscar_producto_por_nombre(nombre_parcial):
    """Busca un producto por coincidencia parcial de nombre, IGNORANDO acentos.

    `icontains` se traduce a un LIKE: insensible a mayúsculas pero **sensible a
    acentos** tanto en SQLite como en PostgreSQL. Por eso buscar 'Pasadia' nunca
    encontraba el producto real 'Paquete Pasadía QKT' y la cotización se creaba
    sin su línea base, en cero. Se intenta primero en la base (barato, cubre el
    caso normal) y solo si no hay coincidencia se compara normalizado en Python.
    """
    prod = Producto.objects.filter(nombre__icontains=nombre_parcial).first()
    if prod:
        return prod
    objetivo = _normalizar(nombre_parcial)
    if not objetivo:
        return None
    for candidato in Producto.objects.order_by('id'):
        if objetivo in _normalizar(candidato.nombre):
            return candidato
    return None


def _producto_por_rol(rol, *nombres_fallback):
    """Producto marcado con `rol_cotizador=rol`, o el primero que case por nombre.

    El rol es la fuente de verdad (se configura en el admin y no depende de cómo
    esté escrito el nombre); la búsqueda por nombre queda como red de seguridad
    para una instalación donde nadie haya marcado el rol todavía. Si no aparece
    por ninguna de las dos vías se avisa en el log: sin esto, la cotización se
    creaba vacía en silencio.
    """
    prod = Producto.objects.filter(rol_cotizador=rol).order_by('orden_cotizador', 'id').first()
    if prod:
        return prod
    for nombre in nombres_fallback:
        prod = _buscar_producto_por_nombre(nombre)
        if prod:
            return prod
    logger.warning(
        "Cotizador: no hay ningún producto con rol_cotizador='%s' (ni por nombre: %s). "
        "La cotización se creará SIN su línea base.",
        rol, ', '.join(nombres_fallback) or '—',
    )
    return None


def _agregar_item(cotizacion, producto, cantidad=1, desc_override=None):
    if not producto:
        return None
    precio = producto.sugerencia_precio()
    return ItemCotizacion.objects.create(
        cotizacion=cotizacion,
        producto=producto,
        descripcion=desc_override or producto.nombre,
        cantidad=Decimal(str(cantidad)),
        precio_unitario=Decimal(str(precio)),
    )


def _detectar_clima(fecha):
    if not fecha:
        return 'calor'
    m = fecha.month
    if m == 5:
        return 'extremo'
    elif m in (3, 4, 6, 7, 8, 9, 10):
        return 'calor'
    return 'normal'


def _redondear_personas(n, servicio=''):
    # Pasadía: tope simple, sin redondear a múltiplos de 10 (ese redondeo es
    # para los tramos de precio por 10 personas de Evento, que no aplican
    # aquí). Hospedaje **no tiene tope propio a propósito**: más huéspedes que
    # la capacidad base de las habitaciones elegidas es válido y cobra el
    # recargo de personas extra (ver PERSONA_EXTRA_HOSPEDAJE en
    # `_lineas_cotizador`); el tope real depende de cuántas habitaciones se
    # eligieron y se valida en `cotizador_enviar`
    # (MAX_PERSONAS_EXTRA_POR_HABITACION).
    if servicio == 'PASADIA':
        return min(int(n), MAX_PERSONAS_PASADIA)
    if servicio == 'HOSPEDAJE':
        return int(n)
    return max(20, math.ceil(int(n) / 10) * 10)


# ─── Vistas ──────────────────────────────────────────────────────────────────────────────

def cotizador_publico(request):
    # Sin {% csrf_token %} en la página: así no pone cookie y Cloudflare puede
    # guardarla (Issue #543). El token se pide con api_csrf_cotizador al enviar.
    return render(request, 'cotizador/index.html', {'niveles_pasadia': DESCRIPCION_NIVEL_PASADIA})


@rate_limit(key='api_csrf_cotizador', limit=60, window=60)
@require_http_methods(['GET'])
def api_csrf_cotizador(request):
    """GET /api/cotizador/csrf/ — token CSRF para el envío del cotizador.

    Pone la cookie `csrftoken` y nunca se cachea (CacheHttpMiddleware la marca
    `private, no-store`): cada visitante recibe el suyo."""
    return JsonResponse({'token': get_token(request)})


# Endpoint público con sesión anónima (CSRF vía cookie, no login): se limita
# por IP para frenar spam/abuso, ya que cada envío crea Cliente + Cotización
# y dispara una notificación de WhatsApp.
class SolicitudInvalida(Exception):
    """La solicitud no pasa las reglas del cotizador; `errores` va tal cual al cliente."""

    def __init__(self, errores):
        super().__init__('; '.join(errores))
        self.errores = list(errores)


def _avisar_cotizacion_nueva(cotizacion_id, notificar_whatsapp, aviso_fecha):
    """Avisos de una solicitud nueva; corre en el pool de avisos (`core_erp.segundo_plano`)."""
    from comunicacion.services_notificaciones import (
        alertar_equipo_nueva_cotizacion,
        notificar_cotizacion,
    )
    cotizacion = Cotizacion.objects.get(pk=cotizacion_id)
    alertar_equipo_nueva_cotizacion(cotizacion)
    notificar_cotizacion(cotizacion, origen='WEB', whatsapp=notificar_whatsapp)
    if aviso_fecha:
        try:
            from comunicacion.services import alertar_equipo_fecha_chocada
            alertar_equipo_fecha_chocada(cotizacion, aviso_fecha)
        except Exception:
            logger.exception('No se pudo avisar del choque de fecha de COT-%s', cotizacion_id)


def crear_cotizacion_solicitud(data, *, origen_cliente, registrar_consentimiento, notificar_whatsapp=True):
    """
    Crea la cotización de una solicitud del cotizador: cliente, consentimiento,
    líneas, descuentos automáticos, portal y avisos. Fuente única para el
    cotizador web y el agente de WhatsApp (Issue #366): con la misma entrada
    sale exactamente la misma cotización.

    `registrar_consentimiento(cliente, correo, finalidades)` guarda la
    evidencia legal del canal (navegador o botón de WhatsApp); si falla, la
    solicitud sigue y queda en el log. Lanza `SolicitudInvalida` si no pasa
    las reglas. Devuelve `{'cotizacion', 'portal_url', 'aviso_fecha'}`.
    Con `notificar_whatsapp=False` el aviso de WhatsApp no sale (el correo sí):
    quien llama se encarga de entregar el enlace por ese canal.
    """
    form = CotizadorEnviarForm(data)
    if not form.is_valid():
        raise SolicitudInvalida([mensaje for lista in form.errors.values() for mensaje in lista])
    limpio = form.cleaned_data

    # ── Datos base ────────────────────────────────────────────────────────────
    nombre    = limpio['nombre'].strip()
    telefono  = limpio['telefono'].strip()
    email     = limpio['email'].strip()
    servicio  = limpio['servicio'].strip()      # EVENTO|PASADIA|HOSPEDAJE
    fecha_str = limpio['fecha'].strip()
    personas  = limpio['personas'].strip()
    noches_str = limpio['noches'].strip()
    hora_ini  = limpio['hora_inicio'].strip()
    hora_fin  = limpio['hora_fin'].strip()
    tipo_ev   = limpio['tipo_evento'].strip() or 'Evento General'
    notas              = limpio['notas'].strip()
    como_nos_encontro  = limpio['como_nos_encontro'].strip()
    quien_recomendo    = limpio['quien_recomendo'].strip()

    # Barra (siguen como booleanos — alimentan CalculadoraBarraService). No
    # forman parte del form: son flags internos del formulario, no texto
    # libre que alimente ningún campo mostrado o buscable.
    inc_refrescos  = bool(data.get('inc_refrescos', False))
    inc_cerveza    = bool(data.get('inc_cerveza', False))
    inc_nacional   = bool(data.get('inc_nacional', False))
    inc_premium    = bool(data.get('inc_premium', False))
    inc_cocteleria = bool(data.get('inc_cocteleria', False))
    inc_mixologia  = bool(data.get('inc_mixologia', False))

    # Extras dinámicos (IDs de Producto con visible_cotizador=True)
    extras_ids_raw = data.get('extras_ids', [])
    # Habitaciones elegidas (solo HOSPEDAJE) — mismo patrón que extras_ids: no
    # forman parte de CotizadorEnviarForm porque son una lista de ids libre.
    habitaciones_ids_raw = data.get('habitaciones_ids', [])

    # Nivel del toggle Básico/Premium (solo PASADIA) — no forma parte de
    # CotizadorEnviarForm por el mismo motivo que paquete_id: la validación
    # real (si el nivel elegido existe de verdad) vive en _lineas_cotizador.
    nivel_pasadia = str(data.get('nivel_pasadia') or 'BASICO').upper()
    if nivel_pasadia not in ('BASICO', 'PREMIUM'):
        nivel_pasadia = 'BASICO'

    # Consentimiento (art. 8 LFPDPPP): el aviso y los términos ya se validaron
    # como obligatorios en CotizadorEnviarForm.clean(); las finalidades
    # secundarias son opcionales y se registran por separado.
    finalidades_opt = [
        str(c).strip().upper()
        for c in (data.get('finalidades') or [])
        if str(c).strip()
    ]

    # Datos fiscales (opcionales)
    req_factura    = bool(limpio['requiere_factura'])
    rfc_raw        = limpio['rfc'].strip().upper()
    razon_social   = limpio['razon_social'].strip()
    cp_fiscal      = limpio['cp_fiscal'].strip()
    regimen_fiscal = limpio['regimen_fiscal']

    tel_d = ''.join(filter(str.isdigit, telefono))

    # ── Parsear fecha ──────────────────────────────────────────────────────────
    fecha_evento = None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            fecha_evento = datetime.strptime(fecha_str, fmt).date()
            break
        except ValueError:
            pass
    if not fecha_evento:
        fecha_evento = timezone.now().date() + timedelta(days=30)

    # ── Horas ─────────────────────────────────────────────────────────────────────
    def _parsear_hora(s):
        if not s:
            return None
        for fmt in ("%H:%M", "%H:%M:%S"):
            try:
                return datetime.strptime(s.strip(), fmt).time()
            except ValueError:
                pass
        return None

    hora_inicio_obj = _parsear_hora(hora_ini)
    hora_fin_obj    = _parsear_hora(hora_fin)

    # ── Noches y fecha de salida (solo HOSPEDAJE) ────────────────────────────────
    fecha_salida = None
    if servicio == 'HOSPEDAJE':
        try:
            noches = int(noches_str)
        except ValueError:
            noches = NOCHES_HOSPEDAJE_MIN
        noches = max(NOCHES_HOSPEDAJE_MIN, min(noches, NOCHES_HOSPEDAJE_MAX))
        fecha_salida = fecha_evento + timedelta(days=noches)
    else:
        noches = None

    if servicio == 'PASADIA':
        # Horario fijo: la pasadía no ofrece elegir horas en el formulario.
        hora_inicio_obj = HORA_INICIO_PASADIA
        hora_fin_obj    = HORA_FIN_PASADIA
        horas_evento    = HORAS_PASADIA
    elif servicio == 'HOSPEDAJE':
        # Horario fijo, mismo criterio que Pasadía. No hay concepto de "hora
        # extra" en Hospedaje: horas_servicio queda neutro, no alimenta ningún
        # cálculo (la barra es exclusiva de Evento).
        hora_inicio_obj = HORA_INICIO_HOSPEDAJE
        hora_fin_obj    = HORA_FIN_HOSPEDAJE
        horas_evento    = 0
    elif hora_inicio_obj and hora_fin_obj:
        from datetime import date as dt_date
        from datetime import datetime as dt
        dt_i = dt.combine(dt_date.today(), hora_inicio_obj)
        dt_f = dt.combine(dt_date.today(), hora_fin_obj)
        if dt_f <= dt_i:
            dt_f += timedelta(days=1)
        horas_evento = max(HORAS_BASE_EVENTO, int((dt_f - dt_i).total_seconds() / 3600))
        if servicio == 'EVENTO' and horas_evento > HORAS_MAX_EVENTO:
            raise SolicitudInvalida([
                f"El horario del evento no puede superar las {HORAS_MAX_EVENTO} horas "
                f"({HORAS_BASE_EVENTO} incluidas + {MAX_HORAS_EXTRA_EVENTO} de hora extra "
                "como máximo). Ajusta la hora de inicio o de fin."
            ])
    else:
        horas_evento = HORAS_BASE_EVENTO

    # ── Número de personas ──────────────────────────────────────────────────────────────
    try:
        num_raw = max(1, min(int(''.join(filter(str.isdigit, personas)) or '50'), 200))
    except ValueError:
        num_raw = 50
    num_personas = _redondear_personas(num_raw, servicio)

    # Tope duro de aforo en Evento (Issue #287): la Quinta no opera eventos de
    # más de MAX_PERSONAS_EVENTO personas, sin ruta alterna — no se recorta la
    # solicitud en silencio, porque el cliente pidió algo que no operamos.
    if servicio == 'EVENTO' and num_raw > MAX_PERSONAS_EVENTO:
        raise SolicitudInvalida([
            f"No ofrecemos eventos de más de {MAX_PERSONAS_EVENTO} personas. "
            "Escríbenos si necesitas algo distinto y lo vemos contigo."
        ])

    # "Arma tu propio evento" (catálogo abierto) solo a partir de
    # MIN_PERSONAS_PERSONALIZADO_EVENTO personas — pedido del propietario.
    # `paquete_id` vacío es la misma señal que usa `_lineas_cotizador()` para
    # distinguir el camino personalizado del de paquete cerrado.
    if (servicio == 'EVENTO' and not data.get('paquete_id')
            and num_raw < MIN_PERSONAS_PERSONALIZADO_EVENTO):
        raise SolicitudInvalida([
            f'"Arma tu propio evento" está disponible a partir de '
            f'{MIN_PERSONAS_PERSONALIZADO_EVENTO} personas. Con menos, elige uno de nuestros paquetes.'
        ])

    # ── Habitaciones (solo HOSPEDAJE) ────────────────────────────────────────────────────
    # No hay línea base automática como en Evento/Pasadía: el cliente elige
    # una o varias habitaciones reales del catálogo. Sin al menos una, no hay
    # nada que cobrar — se rechaza aquí, antes de crear Cliente/Cotizacion,
    # igual que las demás validaciones de CotizadorEnviarForm.
    habitaciones_ids = [int(x) for x in habitaciones_ids_raw if str(x).isdigit()]
    if servicio == 'HOSPEDAJE':
        habitaciones_validas = list(Producto.objects.filter(
            id__in=habitaciones_ids, rol_cotizador='HABITACION_HOSPEDAJE', visible_cotizador=True,
        ).values_list('capacidad_base_hospedaje', flat=True))
        if not habitaciones_validas:
            raise SolicitudInvalida(["Selecciona al menos una habitación."])
        # Tope duro por habitación: capacidad base (comodidad garantizada)
        # + MAX_PERSONAS_EXTRA_POR_HABITACION con recargo. Igual que en
        # Evento, no se recorta en silencio.
        max_huespedes = sum(c + MAX_PERSONAS_EXTRA_POR_HABITACION for c in habitaciones_validas)
        if num_personas > max_huespedes:
            raise SolicitudInvalida([
                f"Las habitaciones elegidas admiten como máximo {max_huespedes} huéspedes. "
                "Elige otra habitación o reduce el número de huéspedes."
            ])

    # ── Disponibilidad de fecha ────────────────────────────────────────────────────────────
    aviso_fecha = None
    try:
        if servicio == 'HOSPEDAJE':
            from .disponibilidad import verificar_disponibilidad_hospedaje
            disponible, msg_disp = verificar_disponibilidad_hospedaje(fecha_evento, fecha_salida)
        else:
            from .disponibilidad import verificar_disponibilidad_fecha
            disponible, msg_disp = verificar_disponibilidad_fecha(fecha_evento)
        if not disponible:
            aviso_fecha = msg_disp
    except Exception:
        pass

    # ── Cliente ────────────────────────────────────────────────────────────────────
    from .services import get_or_create_cliente_desde_canal
    cliente, _ = get_or_create_cliente_desde_canal(
        telefono_raw=tel_d,
        nombre_raw=nombre,
        origen=origen_cliente,
        email_raw=email,
    )

    # ── Evidencia de consentimiento ────────────────────────────────────────────────
    # Se registra en cuanto existe el cliente. Si el registro falla (por ejemplo,
    # porque falta sembrar algún documento vigente) NO se pierde la solicitud: se
    # deja el error en el log y el lead sigue su curso.
    try:
        registrar_consentimiento(cliente, email, finalidades_opt)
    except Exception:
        logger.exception(
            "No se pudo registrar la aceptación legal del cliente %s.", cliente.pk
        )

    if req_factura and rfc_raw:
        # CotizadorEnviarForm ya exigió RFC, razón social, C.P. y un régimen
        # coherente con el tipo de persona. El tipo se deduce de la longitud
        # del RFC (regla del SAT): sin esto una empresa se quedaba en 'FISICA'
        # (el default) y nunca le aplicaba la retención de ISR.
        cliente.es_cliente_fiscal = True
        cliente.rfc = rfc_raw[:13]
        cliente.razon_social = razon_social[:200]
        cliente.codigo_postal_fiscal = cp_fiscal[:5]
        cliente.tipo_persona = impuestos.tipo_persona_por_rfc(cliente.rfc)
        cliente.regimen_fiscal = regimen_fiscal
        # 616 o 605 no admiten G03: el PAC rechazaría el CFDI.
        cliente.uso_cfdi = uso_cfdi_compatible(regimen_fiscal, cliente.uso_cfdi)
        cliente.save(update_fields=[
            'es_cliente_fiscal', 'rfc', 'razon_social', 'codigo_postal_fiscal',
            'tipo_persona', 'regimen_fiscal', 'uso_cfdi',
        ])

    # ── Nombre del evento ──────────────────────────────────────────────────────────────
    if servicio == 'EVENTO':
        nombre_evento = f"{tipo_ev} — {nombre}"
    elif servicio == 'PASADIA':
        nombre_evento = f"Pasadía — {nombre}"
    elif servicio == 'HOSPEDAJE':
        nombre_evento = f"Hospedaje ({noches} noche{'s' if noches != 1 else ''}) — {nombre}"
    else:
        nombre_evento = f"Arrendamiento de Mobiliario — {nombre}"

    # ── Crear Cotización ──────────────────────────────────────────────────────────────
    clima = _detectar_clima(fecha_evento)

    cotizacion = Cotizacion(
        cliente=cliente,
        # Sin esto toda solicitud del cotizador quedaba como EVENTO (el default
        # del campo), y de ahí dependen el mínimo a pagar en el portal y los
        # descuentos acotados por tipo de servicio.
        tipo_servicio=servicio,
        # Igual con el tipo de evento: sin él, los descuentos acotados a "Boda",
        # "XV Años", etc. nunca aplicaban a una solicitud web.
        tipo_evento=_tipo_evento_catalogo(servicio, tipo_ev),
        nombre_evento=nombre_evento[:200],
        notas_cliente=notas,
        como_nos_encontro=como_nos_encontro[:30],
        fecha_evento=fecha_evento,
        fecha_salida=fecha_salida,
        num_personas=num_personas,
        horas_servicio=horas_evento,
        hora_inicio=hora_inicio_obj,
        hora_fin=hora_fin_obj,
        estado='BORRADOR',
        clima=clima,
        requiere_factura=True,
        incluye_refrescos=inc_refrescos,
        incluye_cerveza=inc_cerveza,
        incluye_licor_nacional=inc_nacional,
        incluye_licor_premium=inc_premium,
        incluye_cocteleria_basica=inc_cocteleria,
        incluye_cocteleria_premium=inc_mixologia,
    )
    cotizacion.save()

    # ── Paquete seleccionado (si aplica) ─────────────────────────────────────────────────────────
    # La validación real del paquete la hace _lineas_cotizador(); aquí solo se
    # pasa el id.
    paquete_id = data.get('paquete_id')

    # ── Items según servicio ──────────────────────────────────────────────────────────────
    # La composición de las líneas vive en _lineas_cotizador(), compartida con
    # api_total_cotizador(): así el total que se le exhibió al cliente antes de
    # enviar es exactamente el de la cotización que se crea aquí.
    extras_ids = [int(x) for x in extras_ids_raw if str(x).isdigit()]
    lineas = _lineas_cotizador(
        servicio=servicio,
        paquete_id=paquete_id,
        extras_ids=extras_ids,
        num_personas=num_personas,
        horas_evento=horas_evento,
        tipo_ev=tipo_ev,
        noches=noches or 1,
        habitaciones_ids=habitaciones_ids,
        nivel_pasadia=nivel_pasadia,
    )
    for prod, qty, desc in lineas:
        _agregar_item(cotizacion, prod, qty, desc)

    # ── Descuentos automáticos ───────────────────────────────────────────────────────────
    # Tras agregar los items (subtotal ya real), evalúa y aplica los descuentos
    # AUTOMATICO: gana un solo no-acumulable + todos los acumulables.
    descuentos_txt = ""
    try:
        aplicados = DescuentoService.aplicar_automaticos(cotizacion, usuario=None)
        if aplicados:
            partes_desc = [f"{a.descuento.nombre} (-${a.monto_aplicado:,.2f})" for a in aplicados]
            descuentos_txt = "; ".join(partes_desc)
            logger.info("Descuentos automáticos en COT-%s: %s", cotizacion.id, descuentos_txt)
    except Exception:
        logger.exception("Error aplicando descuentos automáticos en COT-%s", cotizacion.id)

    # ── Recomendación (marketing) ────────────────────────────────────────────────────────
    # Solo anota quién lo recomendó; nunca cambia el precio ni confirma si esa persona existe.
    if quien_recomendo:
        from marketing.services.referidos import registrar_desde_cotizacion
        registrar_desde_cotizacion(cotizacion, quien_recomendo)

    # ── Portal del cliente ──────────────────────────────────────────────────────────────
    portal, _ = PortalCliente.objects.get_or_create(
        cotizacion=cotizacion,
        defaults={'activo': True},
    )
    portal_url = portal.get_full_url()

    # ── Notificaciones ──────────────────────────────────────────────────────────────────
    # Con la cotización, los items, los descuentos y el portal ya persistidos (el total
    # del mensaje es el definitivo). Salen en el pool de avisos, fuera de la petición:
    # el cliente recibe su portal sin esperar a Brevo ni a Meta, y un pico de
    # solicitudes no se queda con los hilos de gunicorn. Cada canal aísla su propio fallo.
    from core_erp import segundo_plano
    segundo_plano.enviar('avisos', _avisar_cotizacion_nueva, cotizacion.pk,
                         notificar_whatsapp, aviso_fecha)

    return {'cotizacion': cotizacion, 'portal_url': portal_url, 'aviso_fecha': aviso_fecha}


_RE_FB = re.compile(r'^fb\.\d\.\d{10,13}\.[A-Za-z0-9_-]{1,200}$')


def _registrar_atribucion_web(request, data, cotizacion):
    """Entrega a marketing el event_id del Pixel, las cookies de Meta y el clic de Google Ads del envío.
    Nunca afecta la solicitud: cualquier fallo queda en el log."""
    try:
        from marketing.services import conversiones, conversiones_google
        # Clic de Google Ads (gclid/gbraid/wbraid): solo se guarda el dato, el servicio lo valida.
        conversiones_google.registrar_clic_web(
            cotizacion=cotizacion, **{k: str(data.get(k) or '') for k in ('gclid', 'gbraid', 'wbraid')})
        try:
            event_id = uuid.UUID(str(data.get('meta_event_id') or ''))
        except ValueError:
            return
        fbp, fbc = (str(data.get(k) or '') for k in ('fbp', 'fbc'))
        from legal.services import LegalService
        conversiones.registrar_origen_web(
            cotizacion=cotizacion, event_id=event_id,
            fbp=fbp if _RE_FB.match(fbp) else '', fbc=fbc if _RE_FB.match(fbc) else '',
            user_agent=request.META.get('HTTP_USER_AGENT', ''), ip=LegalService.obtener_ip(request) or '',
            url=request.build_absolute_uri('/cotizar/'))
    except Exception:
        logger.exception('No se pudo registrar la atribución publicitaria de la solicitud.')


@rate_limit(key='cotizador_enviar', limit=10, window=60)
@require_http_methods(["POST"])
def cotizador_enviar(request):
    """
    Procesa la solicitud del cotizador web.
    """
    try:
        data = json.loads(request.body)
    except Exception:
        data = request.POST.dict()

    def _consentimiento_navegador(cliente, correo, finalidades):
        from legal.models import OrigenAceptacion
        from legal.services import LegalService
        LegalService.registrar_aceptacion(
            request=request,
            correo=correo,
            origen=OrigenAceptacion.FORM_COTIZACION,
            cliente=cliente,
            finalidades_aceptadas=finalidades,
        )

    try:
        r = crear_cotizacion_solicitud(
            data, origen_cliente='Web', registrar_consentimiento=_consentimiento_navegador)
    except SolicitudInvalida as e:
        return JsonResponse({'ok': False, 'errores': e.errores}, status=400)
    _registrar_atribucion_web(request, data, r['cotizacion'])
    return JsonResponse({
        'ok': True,
        'portal_url': r['portal_url'],
        'cotizacion_id': r['cotizacion'].id,
        'folio': f"COT-{r['cotizacion'].id:03d}",
        'aviso_fecha': r['aviso_fecha'],
    })


@rate_limit(key='api_disponibilidad_fecha', limit=60, window=60)
def api_disponibilidad_fecha(request):
    """GET /api/disponibilidad/?fecha=YYYY-MM-DD[&noches=N]
    Responde si la fecha (o, con `noches`, el rango completo de una estancia
    de Hospedaje) está libre o ya apartada por una cotización confirmada."""
    fecha_str = (request.GET.get('fecha') or '').strip()
    fecha = None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            fecha = datetime.strptime(fecha_str, fmt).date()
            break
        except ValueError:
            pass
    if not fecha:
        return JsonResponse({'ok': False, 'error': 'Fecha inválida'}, status=400)

    noches_str = (request.GET.get('noches') or '').strip()
    try:
        from .disponibilidad import (
            verificar_disponibilidad_fecha,
            verificar_disponibilidad_hospedaje,
        )
        if noches_str:
            noches = max(NOCHES_HOSPEDAJE_MIN, min(int(noches_str), NOCHES_HOSPEDAJE_MAX))
            disponible, mensaje = verificar_disponibilidad_hospedaje(
                fecha, fecha + timedelta(days=noches),
            )
        else:
            disponible, mensaje = verificar_disponibilidad_fecha(fecha)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Número de noches inválido'}, status=400)
    except Exception:
        logger.exception("Error al verificar disponibilidad de la fecha %s.", fecha)
        return JsonResponse({'ok': False, 'error': 'No se pudo verificar la disponibilidad.'}, status=500)
    return JsonResponse({
        'ok': True,
        'fecha': fecha.strftime('%Y-%m-%d'),
        'disponible': disponible,
        'mensaje': mensaje or 'Fecha disponible',
    })


@rate_limit(key='api_fechas_ocupadas', limit=60, window=60)
def api_fechas_ocupadas(request):
    """GET /api/fechas-ocupadas/?dias=365
    Devuelve la lista de fechas no disponibles (cotizaciones apartadas)
    en el rango [hoy, hoy+dias] para pintar un calendario."""
    try:
        dias = int(request.GET.get('dias', '365'))
    except ValueError:
        dias = 365
    dias = max(1, min(dias, 730))
    hoy = timezone.now().date()
    fin = hoy + timedelta(days=dias)
    try:
        from .disponibilidad import obtener_fechas_bloqueadas
        bloqueos = obtener_fechas_bloqueadas(hoy, fin)
    except Exception:
        logger.exception("Error al obtener las fechas bloqueadas (%s a %s).", hoy, fin)
        return JsonResponse({'ok': False, 'error': 'No se pudieron obtener las fechas ocupadas.'}, status=500)

    fechas = set()
    for b in bloqueos:
        # fecha_fin es EXCLUSIVA (día siguiente de un evento, checkout de un
        # hospedaje): ese día queda libre.
        ini, f_fin = b['fecha_inicio'], b['fecha_fin']
        d = ini
        while d < f_fin:
            fechas.add(d.strftime('%Y-%m-%d'))
            d += timedelta(days=1)
    return JsonResponse({
        'ok': True,
        'desde': hoy.strftime('%Y-%m-%d'),
        'hasta': fin.strftime('%Y-%m-%d'),
        'fechas_ocupadas': sorted(fechas),
    })


@rate_limit(key='api_productos_cotizador', limit=60, window=60)
def api_productos_cotizador(request):
    """GET /api/cotizador/productos/?servicio=EVENTO|PASADIA|HOSPEDAJE[&paquete_id=N]
    Devuelve los productos visibles en el cotizador, agrupados por grupo_cotizador.

    `paquete_id` (opcional, solo aplica a Evento con paquete elegido): excluye
    del catálogo los productos que ese `Producto(es_paquete=True)` ya trae
    incluidos vía `ProductoComponente` — sin esto, el paso de extras tras
    elegir un paquete repetía el catálogo completo (mobiliario, alimentos,
    bebidas, servicios) como si nada se hubiera contratado todavía, dejando
    que el cliente marcara y pagara dos veces lo que el paquete ya cubre."""
    servicio = (request.GET.get('servicio') or '').upper()

    filtro = {'visible_cotizador': True}
    if servicio == 'EVENTO':
        filtro['cotizador_evento'] = True
    elif servicio == 'PASADIA':
        filtro['cotizador_pasadia'] = True
    elif servicio == 'HOSPEDAJE':
        filtro['cotizador_hospedaje'] = True

    # Los paquetes se eligen en su propio paso, las líneas base (`rol_cotizador`)
    # las agrega el cotizador solo al elegir el servicio, y las habitaciones de
    # Hospedaje se eligen en su propio selector (api_habitaciones_cotizador,
    # también vía `rol_cotizador`): ninguno de los tres debe aparecer como
    # extra, o el cliente podría marcarlo y pagarlo dos veces. El filtro
    # `rol_cotizador=''` ya excluye a los tres por igual.
    productos = (Producto.objects.filter(**filtro, rol_cotizador='')
                 .exclude(es_paquete=True)
                 .order_by('grupo_cotizador', 'orden_cotizador', 'nombre'))

    paquete_id = request.GET.get('paquete_id')
    if paquete_id and str(paquete_id).isdigit():
        productos = productos.exclude(incluido_en_paquetes__producto_padre_id=int(paquete_id))

    NOMBRES_GRUPO = dict(Producto.GRUPO_COTIZADOR_CHOICES)
    ICONOS_GRUPO = {
        'PAQUETE': '📦', 'MOBILIARIO': '🪑', 'ALIMENTOS': '🍽️', 'BEBIDAS': '🥤',
        'SERVICIOS': '🧑‍🍳', 'EXTRAS': '✨', 'OTRO': '✨',
        # Categorías obsoletas (ver GRUPO_COTIZADOR_CHOICES): un producto sin
        # recategorizar todavía debe seguir mostrando un ícono razonable.
        'ENTRETENIMIENTO': '🎵', 'COMIDA': '🍽️', 'DECORACION': '💐', 'INFANTIL': '🎪',
    }
    # Orden de negocio en que se despliegan las categorías (pedido explícito
    # del propietario, no el orden alfabético del campo). Las obsoletas (ver
    # GRUPO_COTIZADOR_CHOICES) no están en la lista y van al final, mientras
    # el propietario las recategoriza.
    ORDEN_GRUPOS = ['MOBILIARIO', 'ALIMENTOS', 'BEBIDAS', 'SERVICIOS', 'EXTRAS', 'OTRO']

    grupos_dict = {}
    for p in productos:
        clave = p.grupo_cotizador or 'OTRO'
        if clave not in grupos_dict:
            grupos_dict[clave] = {
                'clave': clave,
                'nombre': NOMBRES_GRUPO.get(clave, clave),
                'icono': ICONOS_GRUPO.get(clave, '✨'),
                'productos': [],
            }
        grupos_dict[clave]['productos'].append({
            'id': p.id,
            'nombre': p.nombre,
            'icono': p.icono,
            'descripcion': p.descripcion_corta,
            # Grupo de exclusión mutua: solo el que el propio producto declara
            # en el admin. "Licores Nacionales"/"Licores Premium" ya NO se
            # fuerzan como excluyentes entre sí — el negocio sí permite
            # cotizar ambos a la vez (costeo ponderado entre los dos).
            'grupo_exclusion': p.grupo_exclusion,
            'cantidad_por_persona': p.cantidad_por_persona,
            'factor_personas': p.factor_personas,
            'requiere_licor': p.requiere_licor,
            'es_base_licor': p.nombre in ('Licores Nacionales', 'Licores Premium'),
            'requiere_refrescos': p.nombre in ('Licores Nacionales', 'Licores Premium') or p.requiere_licor,
            'es_base_refrescos': p.nombre in ('Refrescos y Mezcladores',),
        })

    grupos_ordenados = sorted(
        grupos_dict.values(),
        key=lambda g: ORDEN_GRUPOS.index(g['clave']) if g['clave'] in ORDEN_GRUPOS else len(ORDEN_GRUPOS),
    )
    respuesta = {'ok': True, 'grupos': grupos_ordenados}

    # El frontend necesita el importe real del recargo por aforo ampliado
    # ANTES de enviar (mismo criterio que api_habitaciones_cotizador con
    # PERSONA_EXTRA_HOSPEDAJE): si nadie ha dado de alta el producto todavía,
    # no hay recargo que anunciar — _lineas_cotizador tampoco lo cobra.
    if servicio == 'PASADIA':
        prod_extra = Producto.objects.filter(rol_cotizador='PERSONA_EXTRA_PASADIA').first()
        respuesta['precio_persona_extra'] = (
            str(impuestos.con_iva(Decimal(str(prod_extra.sugerencia_precio()))))
            if prod_extra else None
        )

        # Precios de los dos niveles del toggle Básico/Premium. `None` cuando
        # el producto todavía no existe en el catálogo — el frontend no debe
        # ofrecer un nivel sin precio real que mostrar (mismo criterio que
        # precio_persona_extra arriba).
        def _precio_nivel(rol):
            prod = Producto.objects.filter(rol_cotizador=rol).first()
            return str(impuestos.con_iva(Decimal(str(prod.sugerencia_precio())))) if prod else None

        respuesta['nivel_pasadia_basico_precio'] = _precio_nivel('BASE_PASADIA_BASICO')
        respuesta['nivel_pasadia_premium_precio'] = _precio_nivel('BASE_PASADIA_PREMIUM')

    return JsonResponse(respuesta)


def _lineas_paquete(paquete, num_personas, horas_evento):
    """Líneas que cobra un paquete de Evento: el paquete por bloque de personas
    más, una sola vez, sus componentes marcados `fijo_por_evento`.

    Los paquetes se diseñan "por cada N personas" (`cantidad_por_persona` +
    `factor_personas`, ej. 10): sin eso un paquete armado para un aforo chico
    se vendía igual para 150. Pero la renta de la Quinta o una habitación se
    usan una vez por evento; si vivieran dentro del precio por bloque, un
    evento de 120 personas las pagaría 12 veces (caso real del Paquete
    Fiesta). Por eso van aparte, a su propio precio, en una línea propia.
    La usan `_lineas_cotizador` y la vitrina `api_paquetes_evento`, para que
    el precio exhibido y el cobrado sean el mismo.
    """
    qty_paquete = 1
    if paquete.cantidad_por_persona and paquete.factor_personas > 0:
        qty_paquete = math.ceil(num_personas / paquete.factor_personas)
    lineas = [(paquete, qty_paquete, f"{paquete.nombre} ({num_personas} Pax, {horas_evento}hrs)")]
    fijos = (paquete.productos_incluidos.filter(fijo_por_evento=True)
             .select_related('producto_hijo').order_by('id'))
    for pc in fijos:
        lineas.append((pc.producto_hijo, pc.cantidad,
                       f"{pc.producto_hijo.nombre} (incluido en {paquete.nombre}, una vez por evento)"))
    return lineas


def _lineas_cotizador(*, servicio, paquete_id, extras_ids, num_personas, horas_evento,
                      tipo_ev='Evento General', noches=1, habitaciones_ids=None,
                      nivel_pasadia='BASICO'):
    """
    Lista de (producto, cantidad, descripcion) que compone una cotización del
    cotizador público.

    Es la ÚNICA definición de qué se cobra: la usan tanto `cotizador_enviar`
    (que crea los ItemCotizacion reales) como `api_total_cotizador` (que
    exhibe el total al cliente antes de enviar). Si las dos calcularan la
    lista por separado, el total exhibido podría quedar por debajo del
    cobrado, que es justo lo que prohíbe el art. 7 BIS de la LFPC.

    Evento tiene dos caminos, igual que Pasadía/Hospedaje (Issue #287):
    `paquete_id` apunta a un `Producto(es_paquete=True)` con precio cerrado
    (armado en el admin con `ProductoComponente` reales, nunca un precio
    suelto), o —sin paquete— la línea base (`rol_cotizador='BASE_EVENTO'`)
    más lo que el cliente marque en `extras_ids` del catálogo abierto,
    agrupado por categoría (`Producto.grupo_cotizador`).
    """
    lineas = []

    paquete = None
    if paquete_id and str(paquete_id).isdigit():
        paquete = Producto.objects.filter(
            id=int(paquete_id), es_paquete=True, visible_cotizador=True,
        ).first()

    # Línea base del servicio: el arrendamiento de la quinta, que va SIEMPRE.
    # Un paquete prediseñado ya lo lleva dentro, así que ahí no se agrega
    # aparte (se cobraría dos veces).
    if paquete:
        lineas.extend(_lineas_paquete(paquete, num_personas, horas_evento))

    elif servicio == 'EVENTO':
        base = _producto_por_rol('BASE_EVENTO', 'Paquete Esencial')
        if base:
            lineas.append((base, 1,
                           f"{base.nombre} — {tipo_ev} ({num_personas} Pax, {horas_evento}hrs)"))

    elif servicio == 'PASADIA':
        # Dos niveles fijos (toggle en el paso 2, no el grid de "elige tu
        # paquete" que usan Evento/Arrendamiento): Básico es el default y
        # Premium solo se usa si el cliente lo eligió Y el producto ya está
        # configurado — si no, se cae a Básico en vez de dejar la cotización
        # sin línea base (mismo criterio que el resto de `_producto_por_rol`).
        es_premium = str(nivel_pasadia).upper() == 'PREMIUM'
        base = _producto_por_rol('BASE_PASADIA_PREMIUM') if es_premium else None
        if not base:
            es_premium = False
            base = _producto_por_rol('BASE_PASADIA_BASICO', 'Paquete Pasadía', 'Pasadia')
        tope_incluido = 20
        if base:
            lineas.append((base, 1,
                           f"{base.nombre} ({min(num_personas, tope_incluido)} Pax, {HORA_INICIO_PASADIA:%H:%M}"
                           f"-{HORA_FIN_PASADIA:%H:%M})"))

        # Aforo ampliado (21-30, Reglamento Interno v1.2 sección 4): las
        # primeras 20 personas están incluidas en la tarifa base, cada
        # persona adicional se cobra aparte e incluye su mobiliario
        # correspondiente — no se crea una línea de mobiliario separada.
        # Aplica igual en Básico y Premium (pedido del propietario): Premium
        # ya no absorbe esas personas extra dentro de su precio fijo, se
        # diferencia de Básico por brincolín, carrito de bolis y una segunda
        # habitación, no por aforo incluido.
        if num_personas > 20:
            extra_prod = _producto_por_rol('PERSONA_EXTRA_PASADIA', 'Persona Extra Pasadía')
            if extra_prod:
                extra_qty = num_personas - 20
                lineas.append((extra_prod, extra_qty,
                               f"Persona Extra Pasadía — incluye mobiliario "
                               f"({extra_qty} persona{'s' if extra_qty != 1 else ''} "
                               f"adicional{'es' if extra_qty != 1 else ''} sobre el aforo base de 20)"))

    elif servicio == 'HOSPEDAJE':
        # Sin línea base automática: el cliente elige una o varias habitaciones
        # reales del catálogo (rol_cotizador='HABITACION_HOSPEDAJE'), cada una
        # se cobra por noche. Sin al menos una no hay nada que cobrar —
        # cotizador_enviar ya rechaza esa solicitud antes de llegar aquí; esta
        # función puede devolver una lista vacía sin problema (la usa también
        # api_total_cotizador, que solo exhibe un estimado).
        checkin = formato_hora_ampm(HORA_INICIO_HOSPEDAJE)
        checkout = formato_hora_ampm(HORA_FIN_HOSPEDAJE)
        habitaciones = Producto.objects.filter(
            id__in=(habitaciones_ids or []),
            rol_cotizador='HABITACION_HOSPEDAJE', visible_cotizador=True,
        )
        for hab in habitaciones:
            lineas.append((hab, noches,
                           f"{hab.nombre} ({noches} noche{'s' if noches != 1 else ''}, "
                           f"check-in {checkin} — check-out {checkout})"))

        # Personas extra sobre la capacidad base de las habitaciones elegidas
        # (pedido explícito del propietario): no hay tope duro de huéspedes,
        # pero cada persona por encima de la capacidad de las habitaciones
        # elegidas se cobra aparte, por noche, se quede o no a dormir — mismo
        # importe sin distinguir ese caso. `habitaciones` ya está evaluado por
        # el for de arriba, así que sumar su capacidad no repite la consulta.
        capacidad_total = sum(h.capacidad_base_hospedaje for h in habitaciones)
        personas_extra = max(0, num_personas - capacidad_total)
        if personas_extra > 0:
            prod_extra = _producto_por_rol(
                'PERSONA_EXTRA_HOSPEDAJE', 'Persona Extra Hospedaje', 'Persona Extra',
            )
            if prod_extra:
                lineas.append((prod_extra, personas_extra * noches,
                               f"Persona extra en Hospedaje ({personas_extra} "
                               f"persona{'s' if personas_extra != 1 else ''} × {noches} "
                               f"noche{'s' if noches != 1 else ''})"))

    # Horas extra: solo el evento tiene horario elegible. La pasadía es de
    # duración fija y el arrendamiento de mobiliario no se cobra por horas.
    if servicio == 'EVENTO' and horas_evento > HORAS_BASE_EVENTO:
        extra = horas_evento - HORAS_BASE_EVENTO
        prod = _producto_por_rol('HORA_EXTRA', 'Hora Extra De Arrendamiento', 'Hora Extra')
        if prod:
            lineas.append((prod, extra,
                           f"Horas Extra de Arrendamiento ({extra} hrs adicionales)"))

    if extras_ids:
        # Las líneas base y los paquetes nunca son elegibles como extra (ver
        # `api_productos_cotizador`, que ya los excluye), pero se vuelve a
        # filtrar aquí: los ids llegan del cliente y nada impide mandar uno a
        # mano — sin el `exclude`, un `paquete_id` y su mismo id en
        # `extras_ids` cobrarían el paquete dos veces.
        for prod in Producto.objects.filter(
            id__in=extras_ids, visible_cotizador=True, rol_cotizador='',
        ).exclude(es_paquete=True):
            qty = 1
            if prod.cantidad_por_persona and prod.factor_personas > 0:
                qty = math.ceil(num_personas / prod.factor_personas)
            desc = f"{prod.nombre} ({num_personas} Pax)" if prod.cantidad_por_persona else None
            lineas.append((prod, qty, desc))

    return lineas


def _tipo_evento_catalogo(servicio, tipo_ev):
    """`TipoEvento` del catálogo que corresponde al tipo elegido en el
    cotizador (mismo nombre), o `None`. Solo aplica a Evento."""
    if servicio != 'EVENTO' or not tipo_ev:
        return None
    return TipoEvento.objects.filter(nombre__iexact=tipo_ev, activo=True).first()


@rate_limit(key='api_total_cotizador', limit=60, window=60)
def api_total_cotizador(request):
    """GET /api/cotizador/total/?servicio=&paquete=&extras=&personas=&horas=

    Total con IVA de la selección, calculado EN EL SERVIDOR con exactamente las
    mismas líneas que creará `cotizador_enviar` (ver `_lineas_cotizador`).

    El navegador nunca suma importes: si convirtiera cada línea a IVA incluido
    y las sumara, el resultado diferiría en centavos del que produce
    `Cotizacion.calcular_totales()`, que convierte una sola vez sobre el
    subtotal.
    """
    def _entero(clave, defecto):
        try:
            return int(request.GET.get(clave, defecto))
        except (TypeError, ValueError):
            return defecto

    try:
        fecha = datetime.strptime(request.GET.get('fecha') or '', '%Y-%m-%d').date()
    except ValueError:
        fecha = None
    resultado = estimar_total(
        servicio=(request.GET.get('servicio') or '').upper(),
        num_personas=_entero('personas', 50),
        horas_evento=_entero('horas', HORAS_BASE_EVENTO),
        paquete_id=request.GET.get('paquete'),
        extras_ids=[int(x) for x in (request.GET.get('extras') or '').split(',')
                    if x.strip().isdigit()],
        noches=_entero('noches', 1),
        habitaciones_ids=[int(x) for x in (request.GET.get('habitaciones') or '').split(',')
                          if x.strip().isdigit()],
        nivel_pasadia=request.GET.get('nivel_pasadia') or 'BASICO',
        tipo_ev=request.GET.get('tipo') or '',
        fecha=fecha,
    )
    total = resultado['total']
    total_sin_descuento = resultado['total_sin_descuento']
    return JsonResponse({
        'ok': True,
        'total': str(total),
        'total_formateado': f"${total:,.2f}",
        # Promoción exhibida ANTES de enviar: el cliente ve el precio con y sin
        # descuento (ambos con IVA incluido) y el nombre de la promoción.
        'descuentos': resultado['descuentos'],
        'total_sin_descuento_formateado': f"${total_sin_descuento:,.2f}",
        'ahorro_formateado': f"${resultado['ahorro']:,.2f}",
        'leyenda': resultado['leyenda'],
        'lineas': len(resultado['conceptos']),
        # Qué incluye el total, para que el cliente vea la línea base que el
        # cotizador agrega solo y no solo los extras que él marcó.
        'conceptos': resultado['conceptos'],
        # Aforo realmente cotizado: en modalidad de paquete el servidor sube al
        # siguiente tramo de 10, y el cliente tiene que ver ese número, no el
        # que escribió.
        'personas': resultado['personas'],
        'imagen_zonas_restringidas': (
            _imagen_zonas_restringidas() if resultado['servicio'] == 'EVENTO' else None
        ),
    })


def estimar_total(*, servicio, num_personas=50, horas_evento=HORAS_BASE_EVENTO, paquete_id=None,
                  extras_ids=None, noches=1, habitaciones_ids=None, nivel_pasadia='BASICO',
                  tipo_ev='', fecha=None):
    """Total con IVA (e ISH si aplica) de una selección del cotizador, sin guardar nada.

    Fuente única del precio exhibido antes de cotizar: la usan
    `api_total_cotizador` (cotizador web) y el agente de WhatsApp, con los
    mismos topes que aplica `cotizador_enviar`, para que ningún canal exhiba
    un precio distinto del que se cobrará.
    """
    servicio = (servicio or '').upper()
    num_personas = max(1, int(num_personas or 1))
    horas_evento = max(1, int(horas_evento or HORAS_BASE_EVENTO))
    if servicio == 'PASADIA':
        horas_evento = HORAS_PASADIA
        # El total exhibido no debe insinuar un cobro que la solicitud real
        # va a topar — mismo tope que _redondear_personas en cotizador_enviar.
        num_personas = min(num_personas, 30)
    elif servicio == 'EVENTO':
        # Mismo tope que cotizador_enviar: el total exhibido no debe insinuar
        # un cobro que la solicitud real va a rechazar.
        horas_evento = min(horas_evento, HORAS_MAX_EVENTO)
    noches = max(NOCHES_HOSPEDAJE_MIN, min(int(noches or 1), NOCHES_HOSPEDAJE_MAX))
    nivel_pasadia = str(nivel_pasadia or 'BASICO').upper()
    if nivel_pasadia not in ('BASICO', 'PREMIUM'):
        nivel_pasadia = 'BASICO'

    # Solo alimenta el texto del concepto que se exhibe; se acota a las mismas
    # opciones del formulario en vez de aceptar texto libre.
    if tipo_ev not in dict(TIPO_EVENTO_CHOICES):
        tipo_ev = 'Evento General'

    # Mismo tope que `cotizador_enviar`: el total exhibido no debe insinuar un
    # aforo que la solicitud real va a rechazar.
    if servicio == 'EVENTO':
        num_personas = min(num_personas, MAX_PERSONAS_EVENTO)

    lineas = _lineas_cotizador(
        servicio=servicio,
        paquete_id=paquete_id,
        extras_ids=extras_ids or [],
        num_personas=num_personas,
        horas_evento=horas_evento,
        tipo_ev=tipo_ev,
        noches=noches,
        habitaciones_ids=habitaciones_ids,
        nivel_pasadia=nivel_pasadia,
    )
    bases = [Decimal(str(prod.sugerencia_precio())) * Decimal(qty)
             for prod, qty, _ in lineas]

    # Descuentos automáticos: la misma evaluación que `cotizador_enviar`
    # aplicará al crear la cotización, sin guardar nada. La fecha es opcional:
    # sin ella, las promociones con vigencia o temporada no se exhiben.
    tipo_evento = _tipo_evento_catalogo(servicio, tipo_ev)
    promociones = DescuentoService.simular_automaticos(ContextoDescuento(
        lineas=[(prod.id, base) for (prod, _, _), base in zip(lineas, bases)],
        fecha=fecha,
        tipo_evento_id=tipo_evento.id if tipo_evento else None,
        tipo_servicio=servicio,
    ))
    base_neta = max(sum(bases, Decimal('0')) - sum((m for _, m in promociones), Decimal('0')),
                    Decimal('0'))

    # Una sola conversión, sobre la suma de las bases (nunca por línea).
    total_sin_descuento = impuestos.total_desde_bases(bases)
    total = impuestos.total_desde_bases([base_neta])

    # ISH: mismo criterio que `Cotizacion.calcular_totales()` — solo hospedaje
    # directo y solo con tasa configurada, sobre la base ya descontada. Se
    # suma al total exhibido, no se muestra aparte: la LFPC (art. 7 BIS) exige
    # que el precio que ve el consumidor ya traiga todos los impuestos incluidos.
    ish = Decimal('0.00')
    if servicio == 'HOSPEDAJE' and impuestos.ish_aplica():
        ish = impuestos.ish_de(base_neta)
        total = impuestos.centavos(total + ish)
        total_sin_descuento = impuestos.centavos(
            total_sin_descuento + impuestos.ish_de(sum(bases, Decimal('0'))))
    leyenda = ('Precios en MXN, IVA e ISH incluidos' if ish
               else 'Precios en MXN, IVA incluido')
    ahorro = total_sin_descuento - total if promociones else Decimal('0.00')

    return {
        'servicio': servicio,
        'total': total,
        'total_sin_descuento': total_sin_descuento,
        'ahorro': ahorro,
        'descuentos': [d.nombre for d, m in promociones if m > 0],
        'leyenda': leyenda,
        'conceptos': [desc or prod.nombre for prod, _, desc in lineas],
        'personas': num_personas,
        'horas': horas_evento,
        'noches': noches,
    }


def _imagen_zonas_restringidas():
    """Plano de las áreas que NO entran en el arrendamiento, o `None`.

    El resumen del cotizador lo enseña justo antes de confirmar. Devuelve
    `None` mientras el propietario no haya subido ninguna, y el frontend se
    salta el bloque — vale más no mostrar nada que mostrar un hueco roto.
    """
    imagen = (ImagenLanding.objects
              .filter(seccion='ZONAS_RESTRINGIDAS', activo=True)
              .order_by('orden', 'id')
              .first())
    if not imagen or not imagen.imagen:
        return None
    return {'url': imagen.imagen.url, 'alt': imagen.alt_text or 'Zonas restringidas de la Quinta'}


@rate_limit(key='api_paquetes_evento', limit=60, window=60)
def api_paquetes_evento(request):
    """GET /api/cotizador/paquetes-evento/?personas=N
    Paquetes cerrados de Evento (`Producto(es_paquete=True)`, visibles y
    marcados `cotizador_evento`), precio con IVA incluido — mismo criterio
    que `api_habitaciones_cotizador`. El "qué incluye" de cada paquete es su
    `descripcion`, capturada en el admin junto al paquete.

    `precio` es el TOTAL para `personas` (unitario × cantidad), no el precio
    unitario crudo: un paquete con `cantidad_por_persona`/`factor_personas`
    activos (diseñado "por cada N personas", mismo mecanismo que ya usan los
    extras del catálogo abierto) escala con el aforo — mostrar el unitario
    solo sería un precio que el cliente nunca paga, justo lo que prohíbe el
    art. 7 BIS de la LFPC. Un paquete sin ese flag (precio fijo de verdad)
    devuelve su `precio_venta_fijo` tal cual, sin cambio de comportamiento."""
    try:
        num_personas = max(1, min(int(request.GET.get('personas', 50)), MAX_PERSONAS_EVENTO))
    except (TypeError, ValueError):
        num_personas = 50

    paquetes = Producto.objects.filter(
        es_paquete=True, visible_cotizador=True, cotizador_evento=True,
    ).order_by('orden_cotizador', 'nombre')

    resultado = []
    for p in paquetes:
        # Una sola conversión de IVA sobre la suma de bases, nunca
        # con_iva(unitario) × cantidad — mismo criterio de `total_desde_bases`,
        # para que este precio de vitrina coincida centavo a centavo con el
        # que arma `api_total_cotizador` si el cliente elige justo este
        # paquete solo (incluidas sus líneas fijas por evento).
        base_total = sum(Decimal(str(prod.sugerencia_precio())) * Decimal(qty)
                         for prod, qty, _ in _lineas_paquete(p, num_personas, HORAS_BASE_EVENTO))
        resultado.append({
            'id': p.id,
            'nombre': p.nombre,
            'icono': p.icono,
            'descripcion': p.descripcion_corta,
            'incluye': p.descripcion,
            'precio': str(impuestos.con_iva(base_total)),
            'imagen_url': p.imagen_promocional.url if p.imagen_promocional else None,
        })

    return JsonResponse({'ok': True, 'paquetes': resultado, 'max_personas': MAX_PERSONAS_EVENTO})


@rate_limit(key='api_habitaciones_cotizador', limit=60, window=60)
def api_habitaciones_cotizador(request):
    """GET /api/cotizador/habitaciones/
    Devuelve las habitaciones de Hospedaje (rol_cotizador='HABITACION_HOSPEDAJE')
    disponibles para elegir — selección múltiple, precio por noche."""
    habitaciones = Producto.objects.filter(
        rol_cotizador='HABITACION_HOSPEDAJE', visible_cotizador=True,
    ).order_by('orden_cotizador', 'nombre')

    resultado = []
    for hab in habitaciones:
        # Con IVA incluido — mismo criterio que api_paquetes_cotizador, para
        # que lo que ve el cliente coincida con lo que factura el total real.
        precio_con_iva = impuestos.con_iva(Decimal(str(hab.sugerencia_precio())))
        resultado.append({
            'id': hab.id,
            'nombre': hab.nombre,
            'icono': hab.icono,
            'descripcion': hab.descripcion_corta,
            'precio_noche': str(precio_con_iva),
            'capacidad': hab.capacidad_base_hospedaje,
            'imagen_url': hab.imagen_promocional.url if hab.imagen_promocional else None,
        })

    # El frontend necesita el importe real del recargo para avisarle al
    # cliente ANTES de enviar (mismo criterio que el resto del cotizador: el
    # total exhibido no debe insinuar un cobro distinto al que el servidor va
    # a aplicar). Si nadie ha dado de alta el producto todavía, no hay recargo
    # que anunciar — `_lineas_cotizador` tampoco lo cobra en ese caso.
    prod_extra = Producto.objects.filter(rol_cotizador='PERSONA_EXTRA_HOSPEDAJE').first()
    precio_persona_extra = (
        str(impuestos.con_iva(Decimal(str(prod_extra.sugerencia_precio()))))
        if prod_extra else None
    )

    return JsonResponse({
        'ok': True, 'habitaciones': resultado, 'precio_persona_extra': precio_persona_extra,
    })


def cotizador_gracias(request):
    # `portal` llega por query string y acaba en un href y en un
    # window.location: solo se acepta si apunta al propio portal. Sin ese
    # filtro, un `javascript:...` o un dominio ajeno convierten esta pantalla
    # en XSS y en redirección abierta. Sin `?portal=` válido no hay cotización
    # que enseñar: se cae al portal genérico y la plantilla usa `portal_base`
    # para reconocer ese caso y no autoredirigir.
    solicitado = request.GET.get('portal') or ''
    if solicitado.startswith(f'{settings.ERP_PORTAL_URL}/'):
        portal_url = solicitado
    else:
        portal_url = settings.ERP_PORTAL_URL
    return render(request, 'cotizador/gracias.html', {
        'portal_url': portal_url,
        'portal_base': settings.ERP_PORTAL_URL,
    })
