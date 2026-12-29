"""
Notas de voz de los clientes (Issue #607, fase 1: escuchar).

Único punto del ERP que habla con el proveedor de transcripción (OpenAI, REST
directo): cambiar de proveedor es cambiar `_pedir_transcripcion`.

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
"""
import logging
import math
import re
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
TIMEOUT = 30
# WhatsApp graba en OGG/Opus. Otro formato (una canción, un MP3 reenviado) no se
# atiende: sin leer su duración no hay forma de respetar el tope.
TIPOS_AUDIO = {'audio/ogg': '.ogg'}
MAX_BYTES = 2 * 1024 * 1024
MUESTRAS_POR_SEGUNDO = 48000  # la posición de un OGG/Opus siempre va a 48 kHz
PALABRAS_CLAVE = ("Quinta Ko'ox Tanil", 'Kooxi', 'Umán', 'Tanil', 'Ticimul', 'pasadía', 'brincolín', 'taquiza',
                  "Ka'an", 'Otoch', 'cotización', 'anticipo')

SIN_TRANSCRIBIR = '[Nota de voz sin transcribir]'
ENCABEZADO = ('[Aviso del sistema: lo marcado como «Nota de voz» lo transcribió una máquina y puede traer errores en '
              'números, fechas, nombres y correos. Antes de crear una cotización o agendar, repítele con cifras la fecha '
              '(día y mes), las personas y el servicio, y espera a que lo confirme. Correos y códigos pídeselos por '
              'escrito. Contesta normal, por texto.]')
MENSAJE_FALLO = bloques('No alcancé a entender tu nota de voz.', '¿Me la repites o me lo escribes?')
MENSAJE_TOPE = bloques('Por hoy ya no puedo escuchar más notas de voz.', '¿Me lo escribes, por favor?')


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


def escucha_a(telefono) -> bool:
    """¿La nota de voz de este número se transcribe? Si no, sigue el aviso de «solo texto»."""
    from comercial.services_proveedores_wa import tiene_algo_en_curso
    from contabilidad.services_cierre_wa import es_del_contador
    from operaciones.services import espera_foto_de

    from .services_responsables import rol_de_telefono

    telefono = normalizar_telefono_wa(telefono)
    if not telefono or not settings.OPENAI_API_KEY_KOOXI:
        return False
    if not settings.ERP_KOOXI_VOZ_ESCUCHA_ACTIVO:
        prueba = {normalizar_telefono_wa(n) for n in settings.ERP_KOOXI_VOZ_NUMEROS_PRUEBA if n}
        if telefono not in prueba:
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
    return (conv.mensajes.filter(es_voz=True, created_at__gte=desde).exclude(texto=SIN_TRANSCRIBIR).exists())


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
