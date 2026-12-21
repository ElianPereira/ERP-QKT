"""
Correo mensual del contador a impuestos@quintakooxtanil.com: acuses y facturas
==============================================================================
Cloudflare Email Routing → Worker → webhook (`views_impuestos_correo`) → `registrar_correo()` guarda el
`.eml` en la bitácora (`CorreoImpuesto`) y `procesar_correo()` registra cada PDF adjunto con
`services_impuestos.registrar_documento()`, igual que la carga manual. Las facturas (XML sueltos o en ZIP)
entran con las reglas de la descarga del SAT (`services_sat.importar_cfdi_suelto`), sin duplicar por UUID.

Solo se aceptan correos de un remitente autorizado (el correo del contador activo o el de un superusuario,
p. ej. Dirección reenviando el acuse) con firma DKIM válida alineada con su dominio: la cabecera From sola
se falsifica con facilidad. Mismo patrón que el estado de cuenta por correo (`services_estados_correo`).
"""
import email
import hashlib
import logging
import re
from collections import Counter
from datetime import timedelta
from email import policy
from email.utils import parseaddr
from pathlib import PurePosixPath

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from core_erp import segundo_plano

from .models import CorreoImpuesto
from .services_acuses import LecturaNoDisponible, rfc_negocio
from .services_acuses import _texto as texto_pdf
from .services_estados_correo import CorreoIgnorado, ErrorCorreo, _adjuntos, _formato, _leer_zip, verificar_firma_dkim
from .services_impuestos import registrar_documento
from .services_sat import importar_cfdi_suelto

logger = logging.getLogger(__name__)

ABANDONO = timedelta(minutes=15)
MAX_PDF = 15 * 1024 * 1024
MAX_ZIP_FACTURAS = 500  # facturas del mes: XML + PDF de cada una
RE_UUID = re.compile(r'\b[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\b')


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


def _clasificar(mensaje):
    """(xmls, pdfs, avisos) de los adjuntos, abriendo los ZIP. `avisos` es lo que no se pudo usar."""
    xmls, pdfs, avisos = [], [], []

    def agregar(nombre, contenido):
        formato = _formato(nombre, contenido)
        if formato == 'XML':
            xmls.append((nombre, contenido))
        elif formato == 'PDF' and len(contenido) <= MAX_PDF:
            pdfs.append((nombre, contenido))
        elif formato == 'ZIP':
            avisos.append(f"{nombre}: es un ZIP dentro de otro ZIP; hay que mandarlo suelto.")
        elif formato == 'PDF':
            avisos.append(f"{nombre}: el PDF es demasiado grande.")

    for nombre, contenido in _adjuntos(mensaje):
        if nombre.lower().endswith(('.rar', '.7z')):
            avisos.append(f"{nombre}: solo se abren archivos ZIP.")
        elif _formato(nombre, contenido) == 'ZIP':
            try:
                miembros = _leer_zip(contenido, [], MAX_ZIP_FACTURAS, ('PDF', 'XML', 'ZIP'))
            except ErrorCorreo as e:
                cifrado = 'contraseña' in str(e)
                avisos.append(f"{nombre}: {'el ZIP trae contraseña; hay que mandarlo sin ella.' if cifrado else e}")
                continue
            miembros = [(n, c) for n, c in miembros if not n.startswith('__MACOSX/')]
            if not miembros:
                avisos.append(f"{nombre}: el ZIP no trae facturas (XML) ni acuses (PDF).")
            for miembro in miembros:
                agregar(*miembro)
        else:
            agregar(nombre, contenido)
    return xmls, pdfs, avisos


def _registrar_facturas(xmls, avisos):
    """Registra los CFDI (de ingreso → su solicitud de factura; de gasto → compra). Devuelve
    (resumen, uuids). Los que necesitan que alguien los vea se agregan a `avisos`."""
    cuenta, uuids = Counter(), set()
    for nombre, xml in xmls:
        registro, ya_estaba, motivo = importar_cfdi_suelto(xml, rfc_negocio())
        if registro is None:
            avisos.append(f"{nombre}: {motivo}.")
            continue
        if registro.uuid in uuids:
            continue
        uuids.add(registro.uuid)
        if ya_estaba:
            cuenta['que ya estaban registradas'] += 1
        elif registro.resultado == 'VINCULADO':
            cuenta['de ingreso ligadas a su solicitud'] += 1
        elif registro.resultado == 'IMPORTADO':
            cuenta['de gasto registradas como compra'] += 1
        elif registro.resultado == 'SIN_VINCULAR':  # se le pregunta al contador en la corrida diaria
            cuenta['de ingreso sin solicitud que coincida'] += 1
        else:
            avisos.append(f"{nombre}: {registro.detalle or registro.get_resultado_display()}")
    return [f"{n} factura(s) {que}." for que, n in cuenta.items()], uuids


def _pdf_de_factura(nombre, contenido, nombres_xml, uuids, avisos) -> bool:
    """True si el PDF es la representación impresa de una factura: no se lee como acuse (ni gasta IA)."""
    if PurePosixPath(nombre).stem.lower() in nombres_xml:
        return True
    texto = texto_pdf(contenido)
    encontrados = {u.upper() for u in RE_UUID.findall(texto)}
    if encontrados & uuids:
        return True
    if encontrados and re.search(r'folio\s+fiscal', texto, re.IGNORECASE):
        avisos.append(f"{nombre}: es una factura en PDF sin su XML; hace falta el XML para registrarla.")
        return True
    return False


def _procesar(bitacora) -> str:
    with bitacora.archivo_eml.open('rb') as f:
        raw = f.read()
    mensaje = email.message_from_bytes(raw, policy=policy.default)
    remitente = parseaddr(str(mensaje.get('From') or ''))[1].lower()
    if remitente not in remitentes_permitidos():
        raise CorreoIgnorado("El remitente no está autorizado para mandar acuses (contador activo o Dirección).")
    verificar_firma_dkim(raw, quien=remitente)
    xmls, pdfs, avisos = _clasificar(mensaje)
    if not (xmls or pdfs or avisos):
        raise CorreoIgnorado("El correo no trae ningún acuse (PDF) ni facturas (XML o ZIP).")
    resumen, uuids = _registrar_facturas(xmls, avisos)
    nombres_xml = {PurePosixPath(n).stem.lower() for n, _ in xmls}
    pendientes_de_leer = []
    for nombre, contenido in pdfs:
        if _pdf_de_factura(nombre, contenido, nombres_xml, uuids, avisos):
            continue
        try:
            resultado = registrar_documento(contenido, origen='CORREO', nombre=nombre)
        except LecturaNoDisponible as e:
            pendientes_de_leer.append(f"{nombre}: {e}")
            continue
        if resultado.declaracion is not None:
            bitacora.declaraciones.add(resultado.declaracion)
            resumen.append(f"{nombre}: {resultado.mensaje}")
        else:
            avisos.append(f"{nombre}: {resultado.mensaje}")
    hay_declaracion = bitacora.declaraciones.exists()
    if pendientes_de_leer and not hay_declaracion:  # las facturas ya registradas no se duplican al reintentar
        raise ErrorCorreo(' '.join(pendientes_de_leer + resumen + avisos)[:2000])
    if not hay_declaracion and not uuids:
        raise CorreoIgnorado(' '.join(avisos)[:2000] or "Ningún PDF era un acuse del SAT.")
    avisos += pendientes_de_leer
    if avisos:
        _pendiente(bitacora, "Revisar adjuntos del correo del contador", '\n'.join(avisos)[:2000], 'NORMAL',
                   f'impuesto_correo:{bitacora.pk}:adjuntos')
    return ' '.join(resumen + avisos)[:2000]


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
    _pendiente(bitacora, "Llegó un correo de impuestos que no se pudo registrar", bitacora.detalle, 'URGENTE',
               f'impuesto_correo:{bitacora.pk}')


def _pendiente(bitacora, titulo, detalle, severidad, clave):
    from comunicacion.services_pendientes import registrar_pendiente
    registrar_pendiente(titulo=titulo, rol='DIRECCION', tipo='OTRO', severidad=severidad, detalle=detalle,
                        objeto=bitacora, clave_idempotencia=clave)


def reprocesar_pendientes() -> int:
    libre = Q(resultado__in=('PENDIENTE', 'ERROR')) | Q(resultado='PROCESANDO', updated_at__lt=timezone.now() - ABANDONO)
    ok = 0
    for bitacora in CorreoImpuesto.objects.filter(libre, intentos__lt=CorreoImpuesto.MAX_INTENTOS).order_by('recibido_en'):
        if procesar_correo(bitacora).resultado == 'PROCESADO':
            ok += 1
    return ok
