"""
Acuses de impuestos que llegan por correo a impuestos@quintakooxtanil.com
=========================================================================
Cloudflare Email Routing → Worker → webhook (`views_impuestos_correo`) → `registrar_correo()` guarda el
`.eml` en la bitácora (`CorreoImpuesto`) y `procesar_correo()` registra cada PDF adjunto con
`services_impuestos.registrar_documento()`, igual que la carga manual.

Solo se aceptan correos de un remitente autorizado (el correo del contador activo o el de un superusuario,
p. ej. Dirección reenviando el acuse) con firma DKIM válida alineada con su dominio: la cabecera From sola
se falsifica con facilidad. Mismo patrón que el estado de cuenta por correo (`services_estados_correo`).
"""
import email
import hashlib
import logging
from datetime import timedelta
from email import policy
from email.utils import parseaddr

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from core_erp import segundo_plano

from .models import CorreoImpuesto
from .services_acuses import LecturaNoDisponible
from .services_estados_correo import CorreoIgnorado, ErrorCorreo, _adjuntos, verificar_firma_dkim
from .services_impuestos import registrar_documento

logger = logging.getLogger(__name__)

ABANDONO = timedelta(minutes=15)
MAX_PDF = 15 * 1024 * 1024


def remitentes_permitidos() -> set:
    from facturacion.models import ConfiguracionContador
    correos = {c.lower() for c in ConfiguracionContador.objects.filter(activo=True).values_list('email', flat=True) if c}
    correos |= {c.lower() for c in User.objects.filter(is_superuser=True, is_active=True)
                .exclude(email='').values_list('email', flat=True)}
    return correos


def registrar_correo(mime_bytes) -> CorreoImpuesto:
    """Guarda el correo antes de procesarlo. Un Message-ID ya visto se devuelve marcado DUPLICADO solo en
    memoria (en la base conserva su resultado)."""
    mensaje = email.message_from_bytes(mime_bytes, policy=policy.default)
    message_id = (str(mensaje.get('Message-ID') or '')).strip()[:255]
    if not message_id:
        message_id = f"sha256:{hashlib.sha256(mime_bytes).hexdigest()}"
    existente = CorreoImpuesto.objects.filter(message_id=message_id).first()
    if existente is None:
        try:
            with transaction.atomic():
                return CorreoImpuesto.objects.create(
                    message_id=message_id, remitente=str(mensaje.get('From') or '')[:255],
                    asunto=str(mensaje.get('Subject') or '')[:500],
                    archivo_eml=ContentFile(mime_bytes, name=f"{hashlib.sha256(mime_bytes).hexdigest()[:24]}.eml"))
        except IntegrityError:
            existente = CorreoImpuesto.objects.get(message_id=message_id)
    if existente.resultado == 'PENDIENTE':
        return existente
    existente.resultado = 'DUPLICADO'
    return existente


def lanzar_procesamiento(bitacora_id):
    segundo_plano.ejecutar('general', _procesar_bitacora, bitacora_id)


def _procesar_bitacora(bitacora_id):
    procesar_correo(CorreoImpuesto.objects.get(pk=bitacora_id))


def _procesar(bitacora) -> str:
    with bitacora.archivo_eml.open('rb') as f:
        raw = f.read()
    mensaje = email.message_from_bytes(raw, policy=policy.default)
    remitente = parseaddr(str(mensaje.get('From') or ''))[1].lower()
    if remitente not in remitentes_permitidos():
        raise CorreoIgnorado("El remitente no está autorizado para mandar acuses (contador activo o Dirección).")
    verificar_firma_dkim(raw, quien=remitente)
    pdfs = [(n, c) for n, c in _adjuntos(mensaje)
            if (n.lower().endswith('.pdf') or c[:5] == b'%PDF-') and len(c) <= MAX_PDF]
    if not pdfs:
        raise CorreoIgnorado("El correo no trae ningún PDF adjunto.")
    resumen, pendientes_de_leer = [], []
    for nombre, contenido in pdfs:
        try:
            resultado = registrar_documento(contenido, origen='CORREO', nombre=nombre)
        except LecturaNoDisponible as e:
            pendientes_de_leer.append(f"{nombre}: {e}")
            continue
        if resultado.declaracion is not None:
            bitacora.declaraciones.add(resultado.declaracion)
        resumen.append(f"{nombre}: {resultado.mensaje}")
    if pendientes_de_leer and not bitacora.declaraciones.exists():
        raise ErrorCorreo(' '.join(pendientes_de_leer)[:500])
    if not bitacora.declaraciones.exists():
        raise CorreoIgnorado(' '.join(resumen)[:500] or "Ningún PDF era un acuse del SAT.")
    return ' '.join(resumen + pendientes_de_leer)[:2000]


def procesar_correo(bitacora) -> CorreoImpuesto:
    ahora = timezone.now()
    libre = Q(resultado__in=('PENDIENTE', 'ERROR')) | Q(resultado='PROCESANDO', updated_at__lt=ahora - ABANDONO)
    if not CorreoImpuesto.objects.filter(libre, pk=bitacora.pk, intentos__lt=CorreoImpuesto.MAX_INTENTOS).update(
            resultado='PROCESANDO', intentos=F('intentos') + 1, updated_at=ahora):
        return bitacora
    bitacora.refresh_from_db()
    try:
        detalle = _procesar(bitacora)
    except ErrorCorreo as e:
        bitacora.resultado, bitacora.detalle = e.resultado, str(e)[:2000]
    except Exception:
        logger.exception("Impuestos por correo: error inesperado (bitácora %s)", bitacora.pk)
        bitacora.resultado, bitacora.detalle = 'ERROR', "Error inesperado al procesar el correo."
    else:
        bitacora.resultado, bitacora.detalle = 'PROCESADO', detalle
    bitacora.save()
    _avisar_falla(bitacora)
    return bitacora


def _avisar_falla(bitacora):
    """Un error definitivo (o un remitente autorizado cuyo correo no se pudo usar) deja un pendiente a
    Dirección. Un remitente no autorizado solo queda en la bitácora: no se le da eco a un extraño."""
    if bitacora.resultado not in ('ERROR', 'IGNORADO'):
        return
    if bitacora.resultado == 'ERROR' and bitacora.intentos < CorreoImpuesto.MAX_INTENTOS:
        return  # se reintenta en la corrida diaria
    if 'no está autorizado' in bitacora.detalle:
        return
    try:
        from comunicacion.services_pendientes import registrar_pendiente
        registrar_pendiente(titulo="Llegó un correo de impuestos que no se pudo registrar", rol='DIRECCION',
                            tipo='OTRO', severidad='URGENTE', detalle=bitacora.detalle, objeto=bitacora,
                            clave_idempotencia=f'impuesto_correo:{bitacora.pk}')
    except Exception:
        logger.exception("Impuestos por correo: no se pudo avisar")


def reprocesar_pendientes() -> int:
    libre = Q(resultado__in=('PENDIENTE', 'ERROR')) | Q(resultado='PROCESANDO', updated_at__lt=timezone.now() - ABANDONO)
    ok = 0
    for bitacora in CorreoImpuesto.objects.filter(libre, intentos__lt=CorreoImpuesto.MAX_INTENTOS).order_by('recibido_en'):
        if procesar_correo(bitacora).resultado == 'PROCESADO':
            ok += 1
    return ok
