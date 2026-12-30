"""
Herramientas del agente de WhatsApp (Issue #346; Issue #366 agrega las del cliente).

Casi todas son consultas de solo lectura. Las que dependen de quién escribe
(`mi_reservacion`, `crear_cotizacion`) reciben la conversación desde
`ejecutar`, nunca un teléfono del modelo; `crear_cotizacion` es la única que
escribe, con la misma función que el cotizador web. Los precios salen de
`comercial.views_cotizador.estimar_total`, la misma función que exhibe el
total del cotizador web: el agente nunca calcula ni redondea importes.

El resultado de cada herramienta es un dict serializable que se le devuelve
al modelo como JSON. Los errores de captura (fecha mal escrita, servicio que
no existe) se devuelven como `{"error": ...}` para que el modelo le pida el
dato al cliente en vez de adivinarlo.
"""
import json
import logging
from datetime import date, datetime, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from comercial import datos_bancarios
from comercial.disponibilidad import verificar_disponibilidad_fecha
from comercial.forms_cotizador import TIPO_EVENTO_CHOICES
from comercial.models import Cotizacion, PreguntaFrecuente, Producto
from comercial.reglas_eventos import (
    MAX_PERSONAS_EVENTO,
    MAX_PERSONAS_PASADIA,
    MIN_PERSONAS_EVENTO,
    MIN_PERSONAS_PAQUETE_EVENTO,
)
from comercial.services_catalogo import NOMBRE_GRUPO, ORDEN_GRUPOS, precio_publico, unidad
from comercial.services_extras import extras_disponibles, requiere_refrescos, revisar_extras
from comercial.views_cotizador import (
    HORAS_BASE_EVENTO,
    HORAS_MAX_EVENTO,
    SolicitudInvalida,
    crear_cotizacion_solicitud,
    estimar_total,
)
from core_erp import impuestos

logger = logging.getLogger(__name__)

URL_COTIZADOR = 'https://quintakooxtanil.com/cotizar/'
# Catálogo público por servicio (Issue #563): página en vivo y su PDF.
URL_CATALOGO = 'https://quintakooxtanil.com/catalogo/'
SLUG_CATALOGO = {'EVENTO': 'eventos', 'PASADIA': 'pasadia'}


def _catalogo(servicio):
    slug = SLUG_CATALOGO[servicio]
    return {'pagina': f'{URL_CATALOGO}{slug}/', 'pdf': f'{URL_CATALOGO}descargar/{slug}/'}
# Entrada al portal con código + 4 dígitos: la salida de un enlace vencido.
URL_PORTAL_ACCESO = 'https://quintakooxtanil.com/mi-evento/'
SERVICIOS = ('EVENTO', 'PASADIA')  # Hospedaje se retiró (Issue #567)
SERVICIO_NO_VALIDO = (
    'Servicio no válido: solo EVENTO o PASADIA. La Quinta no ofrece hospedaje ni quedarse a dormir.')

_EXTRAS_IDS = {
    'type': 'array', 'items': {'type': 'integer'},
    'description': 'Ids de los productos adicionales que eligió el cliente (salen de ver_extras). '
                   'La cantidad se calcula sola según las personas.',
}

HERRAMIENTAS = [
    {
        'name': 'consultar_disponibilidad',
        'description': (
            'Revisa si una fecha está libre. Úsala siempre antes de decir que una fecha está disponible. '
            'Una fecha libre NO queda apartada: se aparta al pagar el anticipo.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'fecha': {'type': 'string', 'description': 'Fecha, formato AAAA-MM-DD.'},
            },
            'required': ['fecha'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'ver_opciones',
        'description': (
            'Lista lo que se puede contratar de un servicio, con precio total IVA incluido '
            'y lo que incluye cada opción, tal como lo ofrece la Quinta: paquetes de '
            'evento y la renta del lugar sola, o niveles de pasadía (Básico/Premium). '
            'Trae también el enlace a su catálogo («catalogo»: página y PDF).'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'servicio': {'type': 'string', 'enum': list(SERVICIOS)},
                'personas': {
                    'type': 'integer',
                    'description': 'Número de personas, si el cliente ya lo dijo (cambia el precio de paquetes).',
                },
            },
            'required': ['servicio'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'ver_extras',
        'description': (
            'Productos adicionales que se pueden agregar a un evento o pasadía (mobiliario, alimentos, '
            'bebidas, servicios, extras), con su precio IVA incluido y con qué se combinan. Úsala '
            'cuando el cliente pida o pregunte por algo así, o quiera armar su evento a la medida. Con '
            'paquete_id quita lo que ese paquete ya incluye.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'servicio': {'type': 'string', 'enum': list(SERVICIOS)},
                'personas': {'type': 'integer', 'description': 'Si ya lo dijo: calcula el precio para su grupo.'},
                'paquete_id': {'type': 'integer', 'description': 'Evento: id del paquete elegido, si hay.'},
            },
            'required': ['servicio'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'cotizar_estimado',
        'description': (
            'Calcula el total estimado (IVA incluido, con promociones automáticas vigentes) '
            'de una selección concreta, con el mismo cálculo del cotizador web. Úsala para '
            'cualquier precio que vayas a decir. Para Evento, con paquete_id cotiza ese paquete '
            '(sale de ver_opciones); sin paquete_id cotiza solo la renta del lugar, que se '
            f'contrata a partir de {MIN_PERSONAS_EVENTO} personas; los paquetes, desde {MIN_PERSONAS_PAQUETE_EVENTO}.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'servicio': {'type': 'string', 'enum': list(SERVICIOS)},
                'personas': {'type': 'integer'},
                'fecha': {'type': 'string', 'description': 'AAAA-MM-DD, si el cliente la dio.'},
                'paquete_id': {
                    'type': 'integer',
                    'description': 'Evento: id del paquete. Omitir para cotizar solo la renta del lugar.',
                },
                'horas': {
                    'type': 'integer',
                    'description': f'Evento: duración total en horas ({HORAS_BASE_EVENTO} incluidas, '
                                   f'máximo {HORAS_MAX_EVENTO}).',
                },
                'nivel_pasadia': {'type': 'string', 'enum': ['BASICO', 'PREMIUM']},
                'extras_ids': _EXTRAS_IDS,
            },
            'required': ['servicio', 'personas'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'condiciones_de_pago',
        'description': (
            'Reglas de pago de la Quinta: cuánto se paga para apartar, cuándo se liquida y cómo se '
            'paga. Úsala para cualquier pregunta de anticipo, liquidación o formas de pago. '
            'Con la fecha del cliente da también su fecha límite para liquidar. El servicio es '
            'opcional: si no lo dijo, llámala sin él y recibes las condiciones de ambos.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'servicio': {'type': 'string', 'enum': list(SERVICIOS)},
                'fecha': {'type': 'string', 'description': 'AAAA-MM-DD, si el cliente la dio.'},
            },
            'required': [],
            'additionalProperties': False,
        },
    },
    {
        'name': 'preguntas_frecuentes',
        'description': (
            'Devuelve las preguntas frecuentes vigentes del negocio con su respuesta oficial '
            '(reglas, qué se permite, políticas). Consúltala antes de responder cualquier duda '
            'que no sea de precio o fecha.'
        ),
        'input_schema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },
    {
        'name': 'mi_reservacion',
        'description': (
            'Las cotizaciones y reservaciones vigentes del cliente que escribe, identificado '
            'por su número de WhatsApp: estado, fecha, total, lo pagado, el saldo, el mínimo '
            'a pagar y la fecha límite para liquidar. Úsala cuando pregunte por su reservación, '
            'su saldo o cuánto le falta. Solo ve las de este número: no puede consultar otras.'
        ),
        'input_schema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },
    {
        'name': 'crear_cotizacion',
        'description': (
            'Crea la cotización formal, igual que el cotizador web, y le manda al cliente '
            'por WhatsApp y correo el enlace a su portal para pagar. Úsala solo cuando el cliente '
            'pida que le prepares la cotización y ya tengas servicio, fecha libre, personas, la '
            'opción elegida (paquete o nivel, y sus productos adicionales en extras_ids), su nombre y su correo. La primera vez '
            'el sistema le manda un mensaje con botones para aceptar el aviso de privacidad: si la '
            'herramienta responde que falta la autorización, díselo y espera su respuesta.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'servicio': {'type': 'string', 'enum': list(SERVICIOS)},
                'fecha': {'type': 'string', 'description': 'AAAA-MM-DD.'},
                'personas': {'type': 'integer'},
                'nombre': {'type': 'string', 'description': 'Nombre completo del cliente.'},
                'correo': {'type': 'string', 'description': 'Correo del cliente. Déjalo vacío solo si, tras pedírselo dos veces, no quiso darlo.'},
                'paquete_id': {'type': 'integer', 'description': 'Evento: id del paquete; omitir para solo la renta.'},
                'hora_inicio': {'type': 'string', 'description': 'Evento: HH:MM en 24 h.'},
                'hora_fin': {'type': 'string', 'description': 'Evento: HH:MM en 24 h.'},
                'tipo_evento': {'type': 'string', 'enum': [v for v, _ in TIPO_EVENTO_CHOICES]},
                'nivel_pasadia': {'type': 'string', 'enum': ['BASICO', 'PREMIUM']},
                'extras_ids': _EXTRAS_IDS,
                'notas': {'type': 'string', 'description': 'Lo que el cliente pidió anotar (máx. 300). '
                          'Nunca datos de salud ni otros datos sensibles.'},
                'quien_recomendo': {'type': 'string', 'description': 'Solo si el cliente lo dijo por sí mismo: nombre o '
                                    'celular de quien lo recomendó, tal como lo escribió. No lo preguntes, no confirmes '
                                    'si esa persona existe ni digas nada de ella.'},
            },
            'required': ['servicio', 'fecha', 'personas', 'nombre'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'dar_de_baja_promociones',
        'description': (
            'Registra que el cliente que escribe ya no quiere recibir promociones ni seguimientos de '
            'su cotización por WhatsApp. Úsala solo cuando él lo pida.'
        ),
        'input_schema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },
    {
        'name': 'registrar_pregunta_sin_respuesta',
        'description': (
            'Anota para el equipo una duda del cliente que tus herramientas no contestan (por '
            'ejemplo, algo que no viene en preguntas_frecuentes ni en ver_opciones). Úsala antes '
            'de decirle al cliente que no tienes ese dato. No la uses para preguntas que no '
            'corresponden (información interna, datos de otras personas).'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'pregunta': {
                    'type': 'string',
                    'description': 'La duda redactada en general, sin nombres, teléfonos ni datos '
                                   'personales. Ej.: «¿La renta del lugar incluye la alberca?»',
                },
            },
            'required': ['pregunta'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'horarios_de_visita',
        'description': (
            'Horarios en que el equipo puede recibir una visita para conocer la Quinta. Úsala cuando el '
            'cliente quiera visitarla. Solo ofrece los que devuelve; si la lista viene vacía, usa '
            'pasar_a_humano. Sin fecha trae un resumen de varios días; si el cliente pide un día '
            'concreto, vuelve a llamarla con `fecha` para ver todas las horas de ese día.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {'fecha': {'type': 'string', 'description': 'Día pedido, AAAA-MM-DD (opcional).'}},
            'additionalProperties': False,
        },
    },
    {
        'name': 'agendar_visita',
        'description': (
            'Agenda una visita en uno de los horarios de horarios_de_visita. La visita queda POR '
            'CONFIRMAR: una persona del equipo la confirma y el cliente recibe el aviso por este chat. '
            'Pide antes el nombre de quien visita y el horario que elige.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'inicio': {'type': 'string', 'description': 'El campo «inicio» exacto del horario elegido '
                                                            '(AAAA-MM-DDTHH:MM).'},
                'nombre': {'type': 'string', 'description': 'Nombre de quien visita.'},
                'personas': {'type': 'integer', 'description': 'Cuántas personas asisten, si lo dijo.'},
            },
            'required': ['inicio', 'nombre'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'avisar_llegada',
        'description': (
            'Avisa al equipo, al momento, que el cliente que escribe ya llegó a la Quinta o va en camino, '
            'para que alguien lo reciba en la entrada. Úsala cuando diga que ya llegó, que está afuera, en '
            'la puerta o en el portón, que le abran, cómo entrar o «cómo tengo acceso» estando aquí, o que va '
            'en camino; tenga o no cita o reservación (la herramienta la busca por su número). No le des la '
            'ubicación ni le ofrezcas agendar en su lugar.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'situacion': {'type': 'string', 'enum': ['ya_llego', 'en_camino']},
                'minutos': {'type': 'integer', 'description': 'Solo en_camino: en cuántos minutos llega, si lo dijo.'},
            },
            'required': ['situacion'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'solicitar_cambio_o_cancelacion',
        'description': (
            'Registra una solicitud de cambio de fecha o de cancelación de una reservación del número que '
            'escribe y le manda un código de verificación a su correo registrado. NO cambia ni cancela nada: '
            'Dirección decide después. Antes de usar tipo=cancelacion, ofrece SIEMPRE cambiar la fecha '
            '(revisa una nueva con consultar_disponibilidad) y úsala solo si el cliente la rechaza.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'folio': {'type': 'string', 'description': 'Folio de la reservación, ej. COT-145 (de mi_reservacion).'},
                'tipo': {'type': 'string', 'enum': ['cambio_fecha', 'cancelacion']},
                'fecha_nueva': {'type': 'string', 'description': 'Solo cambio_fecha: AAAA-MM-DD, ya revisada con '
                                                                 'consultar_disponibilidad.'},
                'motivo': {'type': 'string', 'description': 'Opcional: motivo que dio el cliente, en pocas palabras.'},
            },
            'required': ['folio', 'tipo'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'confirmar_codigo_solicitud',
        'description': (
            'Verifica el código de 6 dígitos que el cliente recibió en su correo para su solicitud de cambio o '
            'cancelación. Solo pásale el código que el cliente escribió; nunca lo inventes ni lo adivines.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {'codigo': {'type': 'string', 'description': 'Los 6 dígitos que escribió el cliente.'}},
            'required': ['codigo'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'registrar_solicitud_arco',
        'description': (
            'Registra una solicitud de derechos ARCO (acceso, rectificación, cancelación, oposición o revocación '
            'del consentimiento) de quien escribe. Pide antes su nombre completo y correo. No entregas ningún '
            'dato personal por el chat: el equipo responde por correo y verifica su identidad.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'tipo': {'type': 'string', 'enum': ['ACCESO', 'RECTIFICACION', 'CANCELACION', 'OPOSICION', 'REVOCACION']},
                'nombre': {'type': 'string', 'description': 'Nombre completo del titular.'},
                'correo': {'type': 'string', 'description': 'Correo donde quiere recibir la respuesta.'},
                'descripcion': {'type': 'string', 'description': 'Qué pide, en una o dos líneas.'},
            },
            'required': ['tipo', 'nombre', 'correo'],
            'additionalProperties': False,
        },
    },
    {
        'name': 'pasar_a_humano',
        'description': (
            'Pasa la conversación a una persona del equipo y deja de contestar. Úsala si el '
            'cliente lo pide, si hay una queja, una negociación de precio, un caso que tus '
            'herramientas no cubren, o si ya quiere reservar con algo fuera del cotizador web.'
        ),
        'input_schema': {
            'type': 'object',
            'properties': {
                'motivo': {'type': 'string', 'description': 'Una línea para el equipo: qué necesita el cliente.'},
                'categoria': {
                    'type': 'string', 'enum': ['queja', 'venta', 'otro'],
                    'description': 'queja si el cliente está inconforme o reclama algo; venta si quiere contratar '
                                   'o negociar; otro en los demás casos.',
                },
            },
            'required': ['motivo'],
            'additionalProperties': False,
        },
    },
]


def _fecha(valor):
    """Fecha AAAA-MM-DD a `date`, o un mensaje de error para el modelo."""
    try:
        f = datetime.strptime(str(valor or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None, 'Fecha no válida: pídesela al cliente y usa el formato AAAA-MM-DD.'
    if f < timezone.localdate():
        return None, 'La fecha ya pasó: confirma con el cliente la fecha correcta.'
    return f, None


def _entero(valor, defecto=None):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def _formato(monto):
    return f"${monto:,.2f}"


def _incluye(producto) -> dict:
    """Lo que trae un paquete o nivel según el ERP: su descripción y los
    productos capturados en «Productos incluidos». Van sin cantidad a
    propósito: en los paquetes por persona la cantidad es por invitado y
    leída suelta («1 x Silla») engañaría al cliente."""
    componentes = list(
        producto.productos_incluidos.select_related('producto_hijo')
        .order_by('producto_hijo__nombre').values_list('producto_hijo__nombre', flat=True)
    )
    return {
        'descripcion': producto.descripcion or producto.descripcion_corta or '',
        'productos_incluidos': componentes,
    }


def requiere_confirmacion_del_equipo(inicio: date) -> bool:
    """Un servicio para hoy: la fecha puede estar libre en el calendario sin
    que la Quinta esté lista para recibirlo, así que lo confirma una persona."""
    return inicio <= timezone.localdate()


def _disponibilidad(inicio: date) -> dict:
    libre, _ = verificar_disponibilidad_fecha(inicio)
    # El mensaje de disponibilidad del ERP menciona el folio y el servicio de
    # la otra reservación: al cliente solo le importa si está libre o no.
    if libre and requiere_confirmacion_del_equipo(inicio):
        return {
            'fecha': inicio.isoformat(),
            'disponible': False,
            'requiere_confirmacion_del_equipo': True,
            'nota': ('Es para hoy: no digas que está disponible. Contratar el mismo día solo es '
                     'posible si el equipo confirma que la Quinta puede estar lista; usa '
                     'pasar_a_humano con el servicio, la hora y las personas, y dile al cliente '
                     'que alguien le confirmará por este chat.'),
        }
    return {
        'fecha': inicio.isoformat(),
        'disponible': libre,
        'nota': ('Libre por ahora; se aparta al pagar el anticipo.' if libre
                 else 'Ocupada: sugiere otra fecha.'),
    }


def consultar_disponibilidad(fecha=None):
    inicio, error = _fecha(fecha)
    if error:
        return {'error': error}
    return _disponibilidad(inicio)


def _solo_renta(personas):
    """La renta del lugar sin paquete: la línea base que el cotizador web cobra
    en «Arma tu propio evento», con su mismo aforo mínimo."""
    base = Producto.objects.filter(rol_cotizador='BASE_EVENTO').first()
    if not base:
        return None
    return {
        'nombre': base.nombre,
        'precio_total': _formato(estimar_total(
            servicio='EVENTO', num_personas=max(personas, MIN_PERSONAS_EVENTO),
            horas_evento=HORAS_BASE_EVENTO)['total']),
        'incluye': _incluye(base),
        'minimo_personas': MIN_PERSONAS_EVENTO,
    }


def ver_opciones(servicio=None, personas=None):
    servicio = str(servicio or '').upper()
    personas = _entero(personas)

    if servicio == 'EVENTO':
        n = min(max(personas or 50, 1), MAX_PERSONAS_EVENTO)
        paquetes = Producto.objects.filter(
            es_paquete=True, visible_cotizador=True, cotizador_evento=True,
        ).order_by('orden_cotizador', 'nombre')
        return {
            'servicio': 'EVENTO',
            'personas_cotizadas': n,
            'paquetes': [{
                'paquete_id': p.id,
                'nombre': p.nombre,
                'precio_total': _formato(estimar_total(
                    servicio='EVENTO', paquete_id=p.id, num_personas=n,
                    horas_evento=HORAS_BASE_EVENTO)['total']),
                'incluye': _incluye(p),
            } for p in (paquetes if n >= MIN_PERSONAS_PAQUETE_EVENTO else [])],
            'solo_renta': _solo_renta(n),
            'reglas': (
                f'{HORAS_BASE_EVENTO} horas incluidas y hasta {HORAS_MAX_EVENTO - HORAS_BASE_EVENTO} '
                f'horas extra con costo. Aforo máximo {MAX_PERSONAS_EVENTO} personas. '
                f'La renta sola (y armar el evento a la medida) es desde '
                f'{MIN_PERSONAS_EVENTO} personas; los paquetes son desde {MIN_PERSONAS_PAQUETE_EVENTO} personas y '
                f'de 10 en 10.'
            ),
            'cotizador_web': f'{URL_COTIZADOR}?servicio=EVENTO',
            'catalogo': _catalogo('EVENTO'),
        }

    if servicio == 'PASADIA':
        n = min(max(personas or 20, 1), MAX_PERSONAS_PASADIA)
        niveles = []
        for nivel, rol in (('BASICO', 'BASE_PASADIA_BASICO'), ('PREMIUM', 'BASE_PASADIA_PREMIUM')):
            prod = Producto.objects.filter(rol_cotizador=rol).first()
            if not prod:
                continue
            niveles.append({
                'nivel': nivel,
                'nombre': prod.nombre,
                'precio_total': _formato(estimar_total(
                    servicio='PASADIA', nivel_pasadia=nivel, num_personas=n)['total']),
                'incluye': _incluye(prod),
            })
        return {
            'servicio': 'PASADIA',
            'personas_cotizadas': n,
            'niveles': niveles,
            'reglas': (
                'Horario 11:00 a.m. a 7:00 p.m. 20 personas incluidas en ambos niveles; de 21 a '
                f'{MAX_PERSONAS_PASADIA} con cargo por persona. No incluye pernocta. Se puede '
                'agregar una habitación de uso de día como extra (en Básico, una; en Premium, '
                'una segunda); su precio sale de ver_extras.'
            ),
            'cotizador_web': f'{URL_COTIZADOR}?servicio=PASADIA',
            'catalogo': _catalogo('PASADIA'),
        }

    return {'error': SERVICIO_NO_VALIDO}


def _con_que_se_combina(producto, disponibles):
    reglas = []
    if producto.requiere_licor:
        reglas.append('Necesita licores nacionales o premium.')
    if requiere_refrescos(producto) and any(p.componente_barra == 'REFRESCOS' for p in disponibles):
        reglas.append('Necesita refrescos y mezcladores.')
    otros = [p.nombre for p in disponibles
             if producto.grupo_exclusion and p.grupo_exclusion == producto.grupo_exclusion and p != producto]
    if otros:
        reglas.append(f'Solo se elige uno entre este y: {", ".join(otros)}.')
    return ' '.join(reglas)


def ver_extras(servicio=None, personas=None, paquete_id=None):
    """Lo mismo que ofrece el cotizador web en su paso de productos, con precios al público."""
    servicio = str(servicio or '').upper()
    if servicio not in SERVICIOS:
        return {'error': SERVICIO_NO_VALIDO}
    personas = _entero(personas)
    if personas and personas > 0:
        # El mismo aforo que se cobra: en Evento sube al siguiente bloque de 10.
        personas = estimar_total(servicio=servicio, num_personas=personas)['personas']
    else:
        personas = None

    disponibles = [p for p in extras_disponibles(servicio, paquete_id) if precio_publico(p) > 0]
    grupos = {}
    for p in disponibles:
        extra = {
            'extra_id': p.id,
            'nombre': p.nombre,
            'descripcion': p.descripcion_corta,
            'precio': f'{_formato(precio_publico(p))} {unidad(p, servicio)}',
        }
        if p.descripcion.strip():
            extra['incluye'] = p.descripcion.strip()
        if personas and p.cantidad_por_persona:
            extra['precio_para_su_grupo'] = _formato(
                impuestos.con_iva(p.sugerencia_precio() * p.cantidad_para(personas)))
        if p.cantidad_por_persona and p.minimo_personas:
            extra['minimo'] = f'Se cobra como mínimo por {p.minimo_personas} personas, aunque asistan menos.'
        reglas = _con_que_se_combina(p, disponibles)
        if reglas:
            extra['regla'] = reglas
        grupos.setdefault(p.grupo_cotizador or 'OTRO', []).append(extra)
    orden = sorted(grupos, key=lambda c: ORDEN_GRUPOS.index(c) if c in ORDEN_GRUPOS else len(ORDEN_GRUPOS))
    return {
        'servicio': servicio,
        'personas_cotizadas': personas,
        'categorias': [{'categoria': NOMBRE_GRUPO.get(c, c.title()), 'productos': grupos[c]} for c in orden],
        'nota': ('No sumes estos precios: para el total usa cotizar_estimado con los extras_ids elegidos. '
                 'Lo que no esté en esta lista no se puede cotizar por aquí.'),
        'catalogo': _catalogo(servicio),
    }


def cotizar_estimado(servicio=None, personas=None, fecha=None, paquete_id=None, horas=None,
                     nivel_pasadia=None, extras_ids=None):
    """Mismas validaciones de aforo que `cotizador_enviar`, y el total de `estimar_total`."""
    servicio = str(servicio or '').upper()
    if servicio not in SERVICIOS:
        return {'error': SERVICIO_NO_VALIDO}
    personas = _entero(personas)
    if not personas or personas < 1:
        return {'error': 'Falta el número de personas: pídeselo al cliente.'}

    inicio = None
    if fecha:
        inicio, error = _fecha(fecha)
        if error:
            return {'error': error}

    horas_ev = _entero(horas, HORAS_BASE_EVENTO) or HORAS_BASE_EVENTO

    if servicio == 'EVENTO':
        if personas > MAX_PERSONAS_EVENTO:
            return {'error': f'No hay eventos de más de {MAX_PERSONAS_EVENTO} personas.'}
        if horas_ev > HORAS_MAX_EVENTO:
            return {'error': f'Un evento dura como máximo {HORAS_MAX_EVENTO} horas.'}
        if personas < MIN_PERSONAS_EVENTO:
            return {'error': f'Los eventos son a partir de {MIN_PERSONAS_EVENTO} personas; con menos, '
                             'ofrece la pasadía.'}
        if paquete_id not in (None, '') and personas < MIN_PERSONAS_PAQUETE_EVENTO:
            return {'error': f'Los paquetes son a partir de {MIN_PERSONAS_PAQUETE_EVENTO} personas; con menos, '
                             'ofrece la renta del lugar (solo_renta) y lo que quiera agregar del catálogo.'}
        if paquete_id not in (None, '') and not Producto.objects.filter(
            id=_entero(paquete_id) or 0, es_paquete=True, visible_cotizador=True,
        ).exists():
            return {'error': 'Ese paquete no existe: usa ver_opciones.'}
    elif servicio == 'PASADIA':
        if personas > MAX_PERSONAS_PASADIA:
            return {'error': f'La pasadía admite como máximo {MAX_PERSONAS_PASADIA} personas; '
                             'para más, ofrece un evento.'}

    extras, error = revisar_extras(servicio, extras_ids, paquete_id)
    if error:
        return {'error': f'{error} Los productos y sus reglas salen de ver_extras.'}

    r = estimar_total(
        servicio=servicio,
        num_personas=personas,
        horas_evento=horas_ev,
        paquete_id=paquete_id,
        extras_ids=extras,
        nivel_pasadia=nivel_pasadia or 'BASICO',
        fecha=inicio,
    )
    resultado = {
        'servicio': servicio,
        'personas': r['personas'],
        'conceptos': r['conceptos'],
        'total': _formato(r['total']),
        'leyenda': r['leyenda'],
        'es_estimado': True,
        'cotizador_web': f'{URL_COTIZADOR}?servicio={servicio}',
    }
    if r['descuentos']:
        resultado['promociones'] = r['descuentos']
        resultado['precio_regular'] = _formato(r['total_sin_descuento'])
    if inicio:
        resultado['disponibilidad'] = _disponibilidad(inicio)
    return resultado


def condiciones_de_pago(conv=None, servicio=None, fecha=None):
    """Reglas de anticipo y liquidación tal como las aplica el portal de pago.

    Si quien escribe tiene reservaciones con saldo, trae además los datos para
    transferir con el folio de cada una (`datos_transferencia`). Sin reservación
    no se da ninguna cuenta: el folio en el concepto es lo que identifica el pago."""
    servicio = str(servicio or '').upper()
    if servicio and servicio not in SERVICIOS:
        return {'error': SERVICIO_NO_VALIDO}
    inicio = None
    if fecha:
        inicio, error = _fecha(fecha)
        if error:
            return {'error': error}
    if servicio:
        resultado = _condiciones_de_servicio(servicio, inicio)
    else:
        resultado = {'por_servicio': [_condiciones_de_servicio(sv, inicio) for sv in SERVICIOS]}
    transferencias = [datos_bancarios.datos_transferencia(c)
                      for c in cotizaciones_del_telefono(getattr(conv, 'telefono', ''))
                      if c.saldo_pendiente() > 0 and not c.venta_retirada]
    if transferencias:
        resultado['datos_transferencia'] = transferencias
    return resultado


def _condiciones_de_servicio(servicio, inicio=None):
    dias = Cotizacion.DIAS_PAGO_TOTAL[servicio]
    primer_pago = Cotizacion.PORCENTAJE_PRIMER_PAGO
    resultado = {
        'servicio': servicio,
        'primer_pago_minimo': f'{primer_pago:.0f}% del total',
        'aparta_la_fecha': 'Con el primer pago.',
        'liquidar': f'El saldo completo a más tardar {dias} días antes de la fecha.',
        'si_faltan_menos_dias': f'Con menos de {dias} días de anticipación se paga el total en un solo pago.',
        'como_se_paga': ('En línea desde el portal del cliente, que recibe al cotizar en el cotizador web: '
                         'tarjeta de crédito o débito, transferencia SPEI o efectivo en tiendas.'),
    }
    if inicio:
        limite = inicio - timedelta(days=dias)
        resultado['fecha_limite_para_liquidar'] = limite.isoformat()
        resultado['paga_total_desde_el_inicio'] = limite <= timezone.localdate()
    return resultado


def preguntas_frecuentes():
    return {'preguntas': [
        {'pregunta': p.pregunta, 'respuesta': p.respuesta}
        for p in PreguntaFrecuente.objects.filter(activo=True)
        .exclude(respuesta__contains=PreguntaFrecuente.MARCADOR_COMPLETAR).order_by('orden', 'id')
    ]}


def cotizaciones_del_telefono(telefono: str):
    """Cotizaciones vigentes de los clientes con este número (últimos 10 dígitos,
    mismo criterio que liga la conversación con su cliente). Sin número válido,
    ninguna: nunca se buscan por un dato que dicte el modelo o el cliente."""
    digitos = ''.join(filter(str.isdigit, telefono or ''))
    if len(digitos) < 10:
        return Cotizacion.objects.none()
    return (Cotizacion.objects
            .filter(cliente__telefono__endswith=digitos[-10:])
            .exclude(estado__in=Cotizacion.ESTADOS_SIN_COBRO)
            .filter(fecha_evento__gte=timezone.localdate() - timedelta(days=1))
            .order_by('fecha_evento', 'id'))


def mi_reservacion(conv=None):
    """Saldo y estado de las reservaciones del número que escribe.

    La conversación la pone `ejecutar`, nunca el modelo: el esquema de la
    herramienta no tiene parámetros, así que el cliente no puede pedir las de
    otro número. No se manda el enlace con token del portal: se entra por el
    acceso con código y 4 dígitos.
    """
    reservaciones = []
    for c in cotizaciones_del_telefono(getattr(conv, 'telefono', '')):
        saldo = c.saldo_pendiente()
        minimo, motivo = c.monto_minimo_pago_detalle()
        dias = Cotizacion.DIAS_PAGO_TOTAL.get(c.tipo_servicio)
        datos = {
            'folio': f'COT-{c.id:03d}',
            'servicio': c.get_tipo_servicio_display(),
            'fecha': c.fecha_evento.isoformat(),
            'estado': c.get_estado_display(),
            'fecha_apartada': c.estado not in Cotizacion.ESTADOS_SIN_APARTAR,
            'total': _formato(c.precio_final),
            'pagado': _formato(c.total_pagado()),
            'saldo': _formato(saldo),
        }
        if c.fecha_salida:
            datos['fecha_salida'] = c.fecha_salida.isoformat()
        if c.venta_retirada:
            datos['nota'] = ('La Quinta ya no ofrece hospedaje: esta cotización no se puede pagar ni '
                             'apartar. Dilo y, si ya había pagado algo, usa pasar_a_humano.')
        elif saldo > 0:
            datos['datos_transferencia'] = datos_bancarios.datos_transferencia(c)
            datos['minimo_a_pagar_hoy'] = _formato(minimo)
            if motivo:
                datos['motivo_minimo'] = motivo
            if dias is not None:
                datos['fecha_limite_para_liquidar'] = (c.fecha_evento - timedelta(days=dias)).isoformat()
        reservaciones.append(datos)
    if not reservaciones:
        return {'reservaciones': [],
                'nota': 'No hay reservaciones vigentes con este número de WhatsApp. Si cotizó con '
                        'otro número, ofrece pasar con una persona.'}
    return {
        'reservaciones': reservaciones,
        'para_pagar_o_ver_contrato': f'{URL_PORTAL_ACCESO} con su folio y los últimos 4 dígitos de su teléfono.',
    }


# Cotizaciones que un mismo número puede crear por día en el chat: más que eso
# es un abuso o un caso para una persona.
MAX_COTIZACIONES_CHAT_DIA = 3


def crear_cotizacion(conv=None, servicio=None, fecha=None, personas=None, nombre=None, correo=None,
                     paquete_id=None, hora_inicio=None, hora_fin=None, tipo_evento=None,
                     nivel_pasadia=None, notas=None, quien_recomendo=None, extras_ids=None):
    """Crea la cotización con la misma función que el cotizador web.

    El teléfono sale de la conversación (nunca del modelo) y la evidencia del
    consentimiento es el botón que tocó el cliente en este chat.
    """
    from comunicacion import services_agente  # importa este módulo: va aquí

    if conv is None:
        return {'error': 'Sin conversación.'}
    if not services_agente.consentimiento_vigente(conv):
        enviado = services_agente.pedir_consentimiento(conv)
        return {'requiere_autorizacion': True, 'nota': (
            'Se le acaba de mandar al cliente un mensaje con botones para aceptar el Aviso de '
            'Privacidad y los Términos. Pídele que toque «Acepto» y, cuando lo haga, vuelve a '
            'llamar crear_cotizacion.' if enviado else
            'Ya tiene en el chat el mensaje con botones para aceptar el Aviso de Privacidad; pídele '
            'que toque «Acepto». Sin eso no se puede crear la cotización.')}

    # El correo es opcional: sin él, el número de WhatsApp es el medio de contacto.
    correo = str(correo or '').strip().lower()
    if correo:
        try:
            validate_email(correo)
        except ValidationError:
            return {'error': 'El correo no parece válido: confírmalo con el cliente.'}
    inicio, error = _fecha(fecha)
    if error:
        return {'error': error}
    servicio = str(servicio or '').upper()
    # Mismos topes de aforo y paquete que el estimado: el
    # cotizador web los aplica en su formulario, no en la función compartida.
    horas = None
    if hora_inicio and hora_fin:
        try:
            h_i = datetime.strptime(hora_inicio, '%H:%M')
            h_f = datetime.strptime(hora_fin, '%H:%M')
        except ValueError:
            return {'error': 'Horario no válido: usa HH:MM en 24 h.'}
        horas = int(((h_f - h_i).total_seconds() % 86400) / 3600) or 24
    estimado = cotizar_estimado(servicio=servicio, personas=personas, fecha=inicio.isoformat(),
                                paquete_id=paquete_id, horas=horas, nivel_pasadia=nivel_pasadia,
                                extras_ids=extras_ids)
    if 'error' in estimado:
        return estimado
    if estimado['disponibilidad'].get('requiere_confirmacion_del_equipo'):
        return {'error': estimado['disponibilidad']['nota']}
    if not estimado['disponibilidad']['disponible']:
        return {'error': 'Esa fecha ya está ocupada: sugiere otra con consultar_disponibilidad.'}

    hoy = timezone.localdate()
    creadas_hoy = Cotizacion.objects.filter(
        cliente__telefono__endswith=conv.telefono[-10:], created_at__date=hoy).count()
    if creadas_hoy >= MAX_COTIZACIONES_CHAT_DIA:
        return {'error': 'Este número ya creó varias cotizaciones hoy: ofrece pasar con una persona.'}

    datos = {
        'nombre': str(nombre or '').strip(), 'telefono': conv.telefono, 'email': correo,
        'servicio': servicio, 'fecha': inicio.isoformat(), 'personas': str(_entero(personas, '') or ''),
        'hora_inicio': hora_inicio or '', 'hora_fin': hora_fin or '',
        'tipo_evento': tipo_evento or '', 'notas': str(notas or '')[:300], 'acepta_legales': True,
        'paquete_id': paquete_id or '',
        'extras_ids': revisar_extras(servicio, extras_ids, paquete_id)[0],
        'nivel_pasadia': nivel_pasadia or 'BASICO', 'quien_recomendo': str(quien_recomendo or '')[:120],
        'finalidades': ['MARKETING'] if conv.consentimiento_marketing else [],
    }

    def _consentimiento_whatsapp(cliente, email, finalidades):
        from legal.models import OrigenAceptacion
        from legal.services import LegalService
        LegalService.registrar_aceptacion(
            request=None, correo=email or f'{conv.telefono}@sin-correo.whatsapp.invalid',
            origen=OrigenAceptacion.WHATSAPP, cliente=cliente,
            finalidades_aceptadas=finalidades, referencia_externa=conv.consentimiento_wamid,
            aceptado_en=conv.consentimiento_en,
        )

    try:
        r = crear_cotizacion_solicitud(datos, origen_cliente='WhatsApp',
                                       registrar_consentimiento=_consentimiento_whatsapp,
                                       notificar_whatsapp=False)
    except SolicitudInvalida as e:
        return {'error': ' '.join(e.errores)}
    cot = r['cotizacion']
    if conv.cliente_id != cot.cliente_id:
        conv.cliente = cot.cliente
        conv.save(update_fields=['cliente', 'updated_at'])
    # El enlace con token no pasa por el modelo: el ERP lo agrega al final de
    # la respuesta de Kooxi (después del filtro) y el correo lo lleva también.
    conv.enlace_portal_pendiente = (cot.pk, r['portal_url'])
    registrado = (cot.cliente.email or '').lower()
    aviso_correo = ''
    if correo and registrado and registrado != correo:
        # El registrado no se cambia desde el chat: ahí llegan los códigos para firmar o cancelar.
        aviso_correo = (f' Avísale también que por correo salió a {_enmascarar(registrado)}, el que ya tenía registrado, '
                        'y no al que acaba de dar; si ya no lo usa, ofrécele pasar con una persona para cambiarlo.')
    return {
        'folio': f'COT-{cot.id:03d}',
        'total': _formato(cot.precio_final),
        'primer_pago_minimo': _formato(cot.monto_minimo_pago()),
        'conceptos': [i.descripcion for i in cot.items.all()],
        'nota': ('La cotización quedó creada. El sistema pega solo, al final de tu mensaje, el enlace a su '
                 'portal (para pagar y ver el contrato): no lo escribas ni digas que llega en otro '
                 'mensaje. Dile solo el folio, el total y que la fecha se aparta con el primer pago, de '
                 'primer_pago_minimo como mínimo.' + aviso_correo),
    }


def registrar_pregunta_sin_respuesta(conv=None, pregunta=None):
    from comunicacion.models import PreguntaSinRespuesta
    pregunta = str(pregunta or '').strip()[:300]
    if conv is None or not pregunta:
        return {'error': 'Falta la pregunta.'}
    PreguntaSinRespuesta.objects.create(conversacion=conv, pregunta=pregunta)
    return {'ok': True, 'nota': 'Quedó anotada para el equipo. Dile al cliente que no tienes ese dato y '
                                'ofrécele pasar con una persona.'}


def _destino_del_codigo(destino: str) -> str:
    if '@' in (destino or ''):
        return f'al correo registrado ({_enmascarar(destino)})'
    return 'este mismo WhatsApp (es el número registrado en la reservación)'


def _enmascarar(correo: str) -> str:
    usuario, _, dominio = (correo or '').partition('@')
    return f'{usuario[:1]}***@{dominio}' if dominio else '***'


def solicitar_cambio_o_cancelacion(conv=None, folio=None, tipo=None, fecha_nueva=None, motivo=None):
    """La reservación se busca solo entre las del número que escribe: un folio
    ajeno no se distingue de uno inexistente."""
    from comercial.services_cancelacion import CancelacionError, iniciar

    if conv is None:
        return {'error': 'Falta la conversación.'}
    digitos = ''.join(filter(str.isdigit, str(folio or '')))
    cot = cotizaciones_del_telefono(conv.telefono).filter(pk=int(digitos)).first() if digitos else None
    if cot is None:
        return {'error': 'No encuentro esa reservación en este número de WhatsApp. No des más datos de otra '
                         'persona ni ofrezcas pasar con una persona para eso.'}
    tipo_solicitud = {'cambio_fecha': 'CAMBIO_FECHA', 'cancelacion': 'CANCELACION'}.get(tipo)
    nueva = None
    if tipo_solicitud == 'CAMBIO_FECHA':
        nueva, error = _fecha(fecha_nueva)
        if error:
            return {'error': error}
    try:
        solicitud = iniciar(cot, canal='WHATSAPP', tipo=tipo_solicitud or '', telefono=conv.telefono,
                            motivo=str(motivo or ''), fecha_nueva=nueva)
    except CancelacionError as e:
        return {'error': str(e)}
    return {
        'ok': True, 'folio': f'COT-{cot.pk:03d}',
        'nota': (f'Se mandó un código de 6 dígitos a {_destino_del_codigo(solicitud.codigo_destino)}. '
                 'Pídele que lo escriba aquí para continuar. Aclara que todavía NO se cambió ni se canceló nada: '
                 'Dirección revisa y decide, y cualquier reembolso se hace solo al medio con que pagó. '
                 'Nunca le pidas ni aceptes datos bancarios por este chat.'),
    }


def confirmar_codigo_solicitud(conv=None, codigo=None):
    from comercial.models import SolicitudCancelacion
    from comercial.services_cancelacion import CancelacionError, verificar

    if conv is None:
        return {'error': 'Falta la conversación.'}
    solicitud = (SolicitudCancelacion.objects
                 .filter(cotizacion__in=cotizaciones_del_telefono(conv.telefono), estado='VERIFICANDO',
                         canal='WHATSAPP').order_by('-id').first())
    if solicitud is None:
        return {'error': 'No hay una solicitud esperando código en este número.'}
    try:
        verificar(solicitud.pk, str(codigo or ''))
    except CancelacionError as e:
        return {'error': str(e)}
    return {'ok': True, 'nota': 'Código correcto. La solicitud quedó con Dirección; el cliente recibirá la '
                                'respuesta por este medio y por correo. Todavía no se cambió ni se canceló nada.'}


def registrar_solicitud_arco(conv=None, tipo=None, nombre=None, correo=None, descripcion=None):
    from comunicacion.services_arco import ArcoError, registrar

    if conv is None:
        return {'error': 'Falta la conversación.'}
    try:
        solicitud = registrar(telefono=conv.telefono, tipo=str(tipo or ''), nombre=str(nombre or ''),
                              correo=str(correo or ''), descripcion=str(descripcion or ''))
    except ArcoError as e:
        return {'error': str(e)}
    return {'ok': True, 'folio': solicitud.folio,
            'nota': (f'Quedó registrada con el folio {solicitud.folio}. La respuesta llega por correo en un máximo '
                     f'de 20 días hábiles (a más tardar el {solicitud.fecha_limite:%d/%m/%Y}) y se le pedirá una '
                     'copia de su identificación oficial por ese medio. No entregues datos por el chat.')}


def dar_de_baja_promociones(conv=None):
    from comunicacion.services_bajas import registrar_baja
    if conv is None or registrar_baja(telefono=conv.telefono, origen='AGENTE') is None:
        return {'error': 'No se pudo registrar la baja.'}
    return {'ok': True, 'nota': 'Ya no recibirá promociones ni seguimientos. Los avisos de su reservación '
                                '(pagos, detalles del evento) sí le siguen llegando.'}


def horarios_de_visita(fecha=None):
    from datetime import date

    from django.utils import timezone

    from comunicacion import services_visitas
    libres = services_visitas.horarios_disponibles()
    if fecha:
        try:
            dia = date.fromisoformat(str(fecha).strip())
        except ValueError:
            return {'error': 'Fecha no válida: usa AAAA-MM-DD.'}
        libres = [h for h in services_visitas.horarios_disponibles(limite=None)
                  if timezone.localtime(h).date() == dia]
    if not libres:
        return {'horarios': [], 'nota': 'No hay horarios de visita abiertos: usa pasar_a_humano con el día y la '
                                        'hora que pide el cliente.'}
    return {
        'horarios': [{'inicio': h.strftime('%Y-%m-%dT%H:%M'), 'texto': services_visitas.etiqueta(h)}
                     for h in libres],
        'nota': 'Ofrece solo estos horarios. La visita no queda confirmada hasta que el equipo la acepte.',
    }


def agendar_visita(conv=None, inicio=None, nombre=None, personas=None):
    from comunicacion import services_visitas
    return services_visitas.agendar(conv, inicio, nombre, personas)


def avisar_llegada(conv=None, situacion=None, minutos=None):
    from comunicacion import services_llegada
    return services_llegada.avisar_llegada(conv, situacion, minutos)


_EJECUTORES = {
    'consultar_disponibilidad': consultar_disponibilidad,
    'ver_opciones': ver_opciones,
    'ver_extras': ver_extras,
    'cotizar_estimado': cotizar_estimado,
    'preguntas_frecuentes': preguntas_frecuentes,
    'horarios_de_visita': horarios_de_visita,
}
# Herramientas que dependen de quién escribe: reciben la conversación, nunca
# un teléfono que pueda dictar el modelo.
_EJECUTORES_DEL_CLIENTE = {
    'mi_reservacion': mi_reservacion,
    'condiciones_de_pago': condiciones_de_pago,
    'agendar_visita': agendar_visita,
    'avisar_llegada': avisar_llegada,
    'crear_cotizacion': crear_cotizacion,
    'registrar_pregunta_sin_respuesta': registrar_pregunta_sin_respuesta,
    'dar_de_baja_promociones': dar_de_baja_promociones,
    'solicitar_cambio_o_cancelacion': solicitar_cambio_o_cancelacion,
    'confirmar_codigo_solicitud': confirmar_codigo_solicitud,
    'registrar_solicitud_arco': registrar_solicitud_arco,
}


def ejecutar(nombre: str, entrada: dict, conv=None) -> tuple[str, bool]:
    """Ejecuta una herramienta de consulta. Devuelve (json, es_error).

    `pasar_a_humano` no vive aquí: cambia el estado de la conversación y lo
    resuelve `services_agente`, que sí la conoce.
    """
    entrada = dict(entrada or {})
    funcion = _EJECUTORES.get(nombre)
    if nombre in _EJECUTORES_DEL_CLIENTE:
        funcion = _EJECUTORES_DEL_CLIENTE[nombre]
        entrada['conv'] = conv
    if funcion is None:
        return json.dumps({'error': f'Herramienta desconocida: {nombre}'}), True
    try:
        resultado = funcion(**entrada)
    except TypeError:
        return json.dumps({'error': 'Parámetros no válidos para la herramienta.'}), True
    except Exception:
        logger.exception("Agente WhatsApp: falló la herramienta %s", nombre)
        return json.dumps({'error': 'No se pudo consultar la información; ofrece pasar con una persona.'}), True
    return json.dumps(resultado, ensure_ascii=False, default=str), 'error' in resultado
