"""
Notas de voz de Kooxi (Issue #607): escuchar las del cliente y contestarle con una.

Único punto del ERP que habla con el proveedor (OpenAI, REST directo): cambiarlo
es cambiar `_pedir_transcripcion` y `sintetizar`.

Reglas que no son obvias:
- `ERP_KOOXI_VOZ_NUMEROS_PRUEBA` funciona con `ERP_KOOXI_VOZ_ESCUCHA_ACTIVO`
  apagado; encenderlo abre la función a todos los clientes y exige antes un
  Aviso de Privacidad que lo diga.
- Un responsable del directorio, un proveedor y el personal con tareas de hoy
  nunca se transcriben, y una
  transcripción nunca pasa por los manejadores de botones, códigos u órdenes
  (`services_agente._atender_pendientes`): solo llega al agente público.
- El audio vive en memoria mientras se transcribe; se guarda solo el texto.
- `impedimento` es la red dura contra un número mal oído: no depende de que el
  modelo obedezca.
- Kooxi solo habla si lo último que mandó el cliente fue una nota de voz. Qué se
  dice lo decide `guion`, no el modelo: montos, fechas, folios, cuentas y enlaces
  llegan siempre por escrito y nunca se leen en voz alta.
"""
import base64
import logging
import math
import re
import unicodedata
from datetime import date, timedelta

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.dates import MONTHS

from core_erp import contadores

from .formato_wa import bloques
from .models import ConversacionWhatsApp, MensajeWhatsApp
from .services import ArchivoMuyPesado, descargar_media_wa, normalizar_telefono_wa, telefono_seguro

logger = logging.getLogger(__name__)

URL_TRANSCRIPCION = 'https://api.openai.com/v1/audio/transcriptions'
URL_VOZ = 'https://api.openai.com/v1/chat/completions'
TIMEOUT = 30
# WhatsApp graba en OGG/Opus. Otro formato (una canción, un MP3 reenviado) no se
# atiende: sin leer su duración no hay forma de respetar el tope.
TIPOS_AUDIO = {'audio/ogg': '.ogg'}
MAX_BYTES = 2 * 1024 * 1024
MUESTRAS_POR_SEGUNDO = 48000  # la posición de un OGG/Opus siempre va a 48 kHz
PALABRAS_CLAVE = ("Quinta Ko'ox Tanil", 'Kooxi', 'Umán', 'Tanil', 'Ticimul', 'pasadía', 'brincolín', 'taquiza',
                  "Ka'an", 'Otoch', 'cotización', 'anticipo')

SIN_TRANSCRIBIR = '[Nota de voz sin transcribir]'
_AVISO = ('[Aviso del sistema: lo marcado como «Nota de voz» lo transcribió una máquina y puede traer errores en '
          'números, fechas, nombres y correos. Antes de crear una cotización o agendar, repítele con cifras la fecha '
          '(día y mes), las personas y el servicio, y espera a que lo confirme. Correos y códigos pídeselos por '
          'escrito. ')
ENCABEZADO = _AVISO + 'Contesta normal, por texto.]'
ENCABEZADO_HABLADO = _AVISO + ('Tu respuesta se le manda como nota de voz, y también por escrito si lleva datos: '
                               'contesta en dos o tres frases cortas, sin listas si se puede, y escribe números, '
                               'fechas y precios siempre con cifras. No digas que no puedes mandar audios.]')
MENSAJE_FALLO = bloques('No alcancé a entender tu nota de voz.', '¿Me la repites o me lo escribes?')
MENSAJE_TOPE = bloques('Por hoy ya no puedo escuchar más notas de voz.', '¿Me lo escribes, por favor?')


# Unos 30 segundos hablados.
MAX_GUION = 420
POR_ESCRITO = 'Los detalles te los dejé por escrito.'
# El nombre de la Quinta y el de Kooxi llevan una «x» maya que suena «sh». Solo cambia lo que se lee
# en voz alta: por escrito siguen igual.
PRONUNCIACION = ((re.compile(r"\bKo['’´`‘]?ox\s+Tanil\b", re.IGNORECASE), 'Co-ósh Taníl'),
                 (re.compile(r"\bKo['’´`‘]?ox\b", re.IGNORECASE), 'Co-ósh'),
                 (re.compile(r'\bKooxi\b', re.IGNORECASE), 'Cóoshi'))
INSTRUCCIONES_VOZ = (
    'Eres una mujer de Mérida, Yucatán, y hablas español mexicano del sureste: pausado, amable, melodioso, con '
    'consonantes bien marcadas y un ligero acento yucateco, sin exagerar ni caricaturizar. Nunca suenes extranjera. '
    'Pronunciación: «Cóoshi» se dice CO-O-SHI, con o larga y sh suave como en «show»; nunca «cuchi», «cuxi» ni «coxi». '
    '«Co-ósh» se dice co-OSH, con dos oes separadas y sh al final; nunca «cush» ni «cox». '
    'Tu única tarea es leer en voz alta, palabra por palabra, el texto entre <leer> y </leer>. No contestes, no '
    'agregues, no quites ni cambies nada.')
# Lo que nunca se dice en voz alta: cifras, dinero, fechas, enlaces y correos, también escritos con letra.
_RE_DATO = re.compile(
    r'\d|[$%@]|https?:|www\.|\w\.(?:com|mx)\b|\bpesos\b|\bpor ciento\b|\bmil\b(?!\s+gracias)|\bcien(?:to)?\b|\w+cientos\b'
    r'|\b(?:quince|veint\w+|treinta|cuarenta|cincuenta|sesenta|setenta|ochenta|noventa|quinientos)\b'
    r'|\b(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)\b'
    r'|\b(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)s?\b', re.IGNORECASE)
_RE_VINETA = re.compile(r'^\s*(?:[-•·▪*]\s|\d+[.)]\s)')
_RE_FRASE = re.compile(r'(?<=[.!?…])\s+')
_RE_PIDE_TEXTO = re.compile(
    r'\bescr[ií]b[ae](?:me|nos|melo|noslo)\b|\bpor escrito\b|\b(?:por|en) texto\b|\bno\b[^.!?\n]{0,40}\b(?:audios?|notas? de voz)\b',
    re.IGNORECASE)
_RE_PIDE_VOZ = re.compile(
    r'\b(?:m[aá]ndame|env[ií]ame|contesta(?:me)?|cont[eé]stame|resp[oó]ndeme|responde)\b[^.!?\n]{0,25}'
    r'\b(?:audios?|voz)\b', re.IGNORECASE)


class VozNoDisponible(Exception):
    pass


class NotaMuyLarga(Exception):
    pass


class TopeDeNotas(Exception):
    pass


class NotaNoEntendida(Exception):
    pass


def mensaje_larga() -> str:
    return bloques(f'Solo puedo escuchar notas de voz de hasta {settings.ERP_KOOXI_VOZ_MAX_SEGUNDOS} segundos.',
                   '¿Me mandas una más corta o me lo escribes?')


def mensaje_de(error) -> str:
    if isinstance(error, NotaMuyLarga):
        return mensaje_larga()
    return MENSAJE_TOPE if isinstance(error, TopeDeNotas) else MENSAJE_FALLO


def _de_prueba(telefono: str) -> bool:
    return telefono in {normalizar_telefono_wa(n) for n in settings.ERP_KOOXI_VOZ_NUMEROS_PRUEBA if n}


def escucha_a(telefono) -> bool:
    """¿La nota de voz de este número se transcribe? Si no, sigue el aviso de «solo texto»."""
    from comercial.services_proveedores_wa import tiene_algo_en_curso
    from contabilidad.services_cierre_wa import es_del_contador
    from operaciones.services import espera_foto_de

    from .services_responsables import rol_de_telefono

    telefono = normalizar_telefono_wa(telefono)
    if not telefono or not settings.OPENAI_API_KEY_KOOXI:
        return False
    if not settings.ERP_KOOXI_VOZ_ESCUCHA_ACTIVO and not _de_prueba(telefono):
        return False
    return (rol_de_telefono(telefono) is None and not es_del_contador(telefono)
            and not tiene_algo_en_curso(telefono) and not espera_foto_de(telefono)
            and not ConversacionWhatsApp.objects.filter(telefono=telefono, de_proveedor=True).exists())


def duracion_ogg(contenido: bytes) -> float:
    """Segundos de un OGG/Opus según la posición de su última página; 0 si no lo es."""
    inicio, ultima = contenido.find(b'OpusHead', 0, 200), contenido.rfind(b'OggS')
    if not contenido.startswith(b'OggS') or inicio < 0 or len(contenido) < max(inicio + 12, ultima + 14):
        return 0
    omitidas = int.from_bytes(contenido[inicio + 10:inicio + 12], 'little')
    posicion = int.from_bytes(contenido[ultima + 6:ultima + 14], 'little', signed=True)
    return max(posicion - omitidas, 0) / MUESTRAS_POR_SEGUNDO


def _pedir_transcripcion(contenido: bytes) -> str:
    resp = requests.post(
        URL_TRANSCRIPCION,
        headers={'Authorization': f'Bearer {settings.OPENAI_API_KEY_KOOXI}'},
        files={'file': ('nota.ogg', contenido, 'audio/ogg')},
        data={'model': settings.ERP_KOOXI_VOZ_MODELO, 'response_format': 'json',
              'languages[]': ['es'], 'keywords[]': list(PALABRAS_CLAVE)},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        # Solo el código: el cuerpo de un error puede repetir datos de la petición.
        logger.error('Voz: el proveedor respondió %s', resp.status_code)
        raise NotaNoEntendida
    return str((resp.json() or {}).get('text') or '').strip()


def transcribir(mensaje: MensajeWhatsApp) -> None:
    """Descarga y transcribe una nota de voz y deja el texto en el mensaje.

    Lanza NotaMuyLarga, TopeDeNotas o NotaNoEntendida; en esos casos el mensaje
    conserva `SIN_TRANSCRIBIR`."""
    telefono = mensaje.conversacion.telefono
    tope = settings.ERP_KOOXI_VOZ_MAX_AUDIOS_NUMERO_DIA
    if contadores.incrementar(f'voz:{telefono}:{timezone.localdate()}', 60 * 60 * 24, tope=tope) > tope:
        raise TopeDeNotas
    try:
        contenido, _, _ = descargar_media_wa(mensaje.media_id, tipos=TIPOS_AUDIO, max_bytes=MAX_BYTES)
        segundos = math.ceil(duracion_ogg(contenido))
        if not segundos:
            raise NotaNoEntendida
        if segundos > settings.ERP_KOOXI_VOZ_MAX_SEGUNDOS:
            raise NotaMuyLarga
        texto = _pedir_transcripcion(contenido)
    except ArchivoMuyPesado as e:
        raise NotaMuyLarga from e
    except (ValueError, requests.RequestException) as e:
        logger.warning('Voz: no se pudo transcribir la nota de %s (%s)', telefono_seguro(telefono), type(e).__name__)
        raise NotaNoEntendida from e
    # Se cobró aunque no traiga palabras: la duración y el modelo quedan para el costo.
    campos = {'voz_segundos': segundos, 'voz_modelo': settings.ERP_KOOXI_VOZ_MODELO}
    if texto:
        campos.update(texto=texto[:4000], media_id='')
    MensajeWhatsApp.objects.filter(pk=mensaje.pk).update(**campos)
    if not texto:
        raise NotaNoEntendida


def linea_para_el_modelo(mensaje) -> str:
    if not mensaje.es_voz or mensaje.texto == SIN_TRANSCRIBIR:
        return mensaje.texto
    return f'[Nota de voz] {mensaje.texto}'


def _hubo_voz(conv) -> bool:
    desde = timezone.now() - timedelta(hours=24)
    return (conv.mensajes.filter(direccion='ENTRADA', es_voz=True, created_at__gte=desde).exclude(texto=SIN_TRANSCRIBIR).exists())


def _se_repitio(conv, fecha, personas) -> bool:
    """¿Kooxi ya le escribió al cliente, en un mismo mensaje, esa fecha y esas personas?"""
    try:
        dia = date.fromisoformat(str(fecha))
        numero = int(personas)
    except (TypeError, ValueError):
        return True  # dato incompleto: lo rechaza la propia herramienta
    mes = str(MONTHS[dia.month]).lower()
    con_fecha = re.compile(rf'\b0?{dia.day}(?:\s+de)?\s+{mes}\b|\b0?{dia.day}/0?{dia.month}\b')
    con_personas = re.compile(rf'(?<![\d$.,/:]){numero}(?![\d/:]|[.,]\d)')
    desde = timezone.now() - timedelta(hours=24)
    for texto in conv.mensajes.filter(direccion='AGENTE', automatico=False,
                                      created_at__gte=desde).values_list('texto', flat=True):
        # La fecha se quita antes de buscar las personas: «14 de febrero» no confirma 14 personas.
        sin_fecha, veces = con_fecha.subn(' ', texto.lower())
        if veces and con_personas.search(sin_fecha):
            return True
    return False


def _correo_dictado(conv, correo) -> bool:
    """El correo no lo escribió el cliente ni es el que ya tiene registrado."""
    from .services_guardia import _datos_del_cliente

    correo = str(correo or '').strip().lower()
    if not correo or correo in _datos_del_cliente(conv)[1]:
        return False
    return not conv.mensajes.filter(direccion='ENTRADA', es_voz=False, texto__icontains=correo).exists()


def impedimento(conv, herramienta: str, entrada: dict) -> str:
    """Motivo para no ejecutar una herramienta con datos que solo se oyeron; '' si puede seguir."""
    if herramienta not in ('crear_cotizacion', 'confirmar_codigo_solicitud', 'registrar_solicitud_arco') \
            or not _hubo_voz(conv):
        return ''
    if herramienta == 'confirmar_codigo_solicitud':
        codigo = str(entrada.get('codigo') or '').strip()
        escrito = codigo and conv.mensajes.filter(direccion='ENTRADA', es_voz=False, texto__contains=codigo).exists()
        return '' if escrito else 'El código debe llegar por escrito: pídele que lo escriba en el chat.'
    if _correo_dictado(conv, entrada.get('correo')):
        return 'El correo se oyó en una nota de voz: pídele que lo escriba en el chat y vuelve a intentarlo.'
    if herramienta == 'crear_cotizacion' and not _se_repitio(conv, entrada.get('fecha'), entrada.get('personas')):
        return ('Hay datos que llegaron por nota de voz. Repítele en un solo mensaje, con cifras, la fecha (por ejemplo '
                '«14 de febrero de 2027»), el número de personas y el servicio, y espera a que lo confirme antes de '
                'crear la cotización.')
    return ''


def contesta_con_voz(conv, recientes) -> bool:
    """¿Esta respuesta sale hablada? Solo si lo último que mandó el cliente fue una nota de voz que se
    entendió y no ha pedido que le escriban en las últimas 24 h."""
    entrantes = [m for m in recientes if m.direccion == 'ENTRADA']
    if not entrantes or not entrantes[-1].es_voz or entrantes[-1].texto == SIN_TRANSCRIBIR:
        return False
    if not settings.OPENAI_API_KEY_KOOXI or not (settings.ERP_KOOXI_VOZ_RESPUESTA_ACTIVO or _de_prueba(conv.telefono)):
        return False
    desde = timezone.now() - timedelta(hours=24)
    for texto in (conv.mensajes.filter(direccion='ENTRADA', created_at__gte=desde)
                  .order_by('-created_at', '-id').values_list('texto', flat=True)):
        if _RE_PIDE_TEXTO.search(texto):
            return False
        if _RE_PIDE_VOZ.search(texto):
            return True
    return True


def _hablable(texto: str) -> str:
    """Sin formato de WhatsApp ni emojis."""
    texto = re.sub(r'[*_~`]', '', texto)
    texto = ''.join(c for c in texto if unicodedata.category(c) not in ('So', 'Sk', 'Cf', 'Cs') and c != '\ufe0f')
    return ' '.join(texto.split())


def guion(texto: str) -> tuple[str, bool]:
    """`(lo que se dice, si basta con decirlo)`.

    Sin datos y corta, la respuesta completa se dice y no hace falta escribirla. Si trae datos o es
    larga, se manda escrita y la voz solo lleva lo que va antes del primer dato y la pregunta final:
    saltarse frases de en medio podría cambiar el sentido. Vacío = solo texto."""
    frases = []
    for linea in texto.splitlines():
        vineta = bool(_RE_VINETA.match(linea))
        for frase in _RE_FRASE.split(linea):
            limpia = _hablable(frase)
            if any(c.isalnum() for c in limpia):
                frases.append((limpia, vineta or bool(_RE_DATO.search(limpia))))
    todo = ' '.join(f for f, _ in frases)
    if not frases:
        return '', False
    if len(todo) <= MAX_GUION and not any(dato for _, dato in frases):
        return todo, True
    ultima, con_dato = frases[-1]
    pregunta = ultima if ultima.endswith('?') and not con_dato and len(ultima) <= MAX_GUION // 2 else ''
    libre = MAX_GUION - len(POR_ESCRITO) - len(pregunta) - 2
    inicio = []
    for frase, dato in frases[:-1] if pregunta else frases:
        if dato or len(' '.join([*inicio, frase])) > libre:
            break
        inicio.append(frase)
    while inicio and inicio[-1].endswith(':'):
        inicio.pop()  # anuncia lo que ya no se dice
    if not inicio and not pregunta:
        return '', False
    return ' '.join(p for p in (*inicio, POR_ESCRITO, pregunta) if p), False


def _palabras(texto: str) -> list:
    return re.findall(r'\w+', texto.lower())


def sintetizar(dicho: str) -> tuple[bytes, int]:
    """`(OGG/Opus, segundos)` de Kooxi diciendo ese texto. Lanza `VozNoDisponible`.

    El proveedor es un modelo de conversación al que se le pide leer: si lo que dice haber
    dicho no es palabra por palabra el guion, la nota se descarta."""
    texto = dicho
    for patron, suena in PRONUNCIACION:
        texto = patron.sub(suena, texto)
    try:
        resp = requests.post(
            URL_VOZ, headers={'Authorization': f'Bearer {settings.OPENAI_API_KEY_KOOXI}'}, timeout=TIMEOUT,
            json={'model': settings.ERP_KOOXI_VOZ_RESPUESTA_MODELO, 'modalities': ['text', 'audio'],
                  'audio': {'voice': settings.ERP_KOOXI_VOZ_RESPUESTA_VOZ, 'format': 'opus'},
                  'messages': [{'role': 'system', 'content': INSTRUCCIONES_VOZ},
                               {'role': 'user', 'content': f'<leer>{texto}</leer>'}]})
        if resp.status_code != 200:
            # Solo el código: el cuerpo de un error puede repetir datos de la petición.
            logger.error('Voz: el proveedor respondió %s al generar una nota', resp.status_code)
            raise VozNoDisponible
        audio = resp.json()['choices'][0]['message']['audio']
        contenido, leido = base64.b64decode(audio['data']), audio['transcript']
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as e:
        logger.warning('Voz: no se pudo generar la nota (%s)', type(e).__name__)
        raise VozNoDisponible from e
    segundos = math.ceil(duracion_ogg(contenido))
    if not segundos or _palabras(leido) != _palabras(texto):
        logger.warning('Voz: la nota generada no coincide con el texto; se descarta')
        raise VozNoDisponible
    return contenido, segundos
