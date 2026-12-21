"""
Estado de cuenta BBVA que llega por correo (Issue #401).

Cloudflare Email Routing → Worker → webhook (`views_estados_correo`) →
`registrar_correo()` guarda el `.eml` en la bitácora (`CorreoEstadoCuenta`) y
`procesar_correo()` hace lo mismo que la carga manual del admin: crea el
`EstadoCuentaBancario` y llama a `procesar_estado_cuenta()`, sin tocarla.

Este módulo no lee estados de cuenta: los parsers de
`services_estados_cuenta` siguen siendo los únicos que lo hacen. Solo cambia
*cómo llega el archivo*.

Avisos: éxito → WhatsApp a Dirección con copia al contador (solo conteos,
nunca montos, saldos ni contrapartes). Error, «ignorado por liga» y «no llegó»
→ `Pendiente` URGENTE para Dirección. Nada de esto lanza hacia quien llama.
"""
import email
import hashlib
import io
import logging
import zlib
from datetime import timedelta
from email import policy
from email.utils import parseaddr

import pyzipper
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from core_erp import segundo_plano
from core_erp.documentos import CANDADO_PDFIUM

from .models import CorreoEstadoCuenta, CuentaBancaria, EstadoCuentaBancario
from .services_estados_cuenta import _parsear_pdf_bbva, _parsear_xml_bbva, procesar_estado_cuenta

logger = logging.getLogger(__name__)

MAX_ZIP_MIEMBROS = 20
MAX_BYTES_DESCOMPRIMIDOS = 40 * 1024 * 1024
ABANDONO = timedelta(minutes=15)
DIA_AVISO_NO_LLEGO = 7
# Dominios cuya firma DKIM se acepta. BBVA firma con d=bbva.mx (s=s1, simple/simple) y la firma
# sobrevive al reenvío de Gmail: el cuerpo y las cabeceras firmadas no cambian.
DOMINIOS_BANCO = ('bbva.mx',)
MESES = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
         'noviembre', 'diciembre')


class ErrorCorreo(Exception):
    """Falla esperada: el mensaje es corto, sin datos bancarios, y se avisa tal cual."""

    resultado = 'ERROR'


class CorreoIgnorado(ErrorCorreo):
    resultado = 'IGNORADO'


# ─── Contraseña del estado de cuenta (cifrada en CuentaBancaria) ───────────

def guardar_password_estado(cuenta, password):
    """Cifra con la misma llave Fernet que la e.firma. Vacío no cambia nada."""
    if not password:
        return
    from .services_sat import _fernet
    cuenta.password_estado_cifrada = _fernet().encrypt(password.encode())


def password_estado(cuenta):
    if not cuenta.password_estado_cifrada:
        return ''
    from cryptography.fernet import InvalidToken

    from .services_sat import _fernet
    try:
        return _fernet().decrypt(bytes(cuenta.password_estado_cifrada)).decode()
    except InvalidToken as e:
        raise ErrorCorreo("La llave de cifrado no coincide con la que guardó la contraseña del estado de cuenta.") from e


def _contrasenas():
    """Contraseñas de las cuentas activas: el ZIP se abre antes de saber de qué
    cuenta es (el número viene dentro del propio estado de cuenta)."""
    candidatas = []
    for cuenta in CuentaBancaria.objects.filter(activa=True).exclude(password_estado_cifrada__isnull=True):
        valor = password_estado(cuenta)
        if valor and valor not in candidatas:
            candidatas.append(valor)
    return candidatas


# ─── Registro (síncrono, en el request) ────────────────────────────────────

def registrar_correo(mime_bytes):
    """Guarda el correo en la bitácora antes de procesarlo, así no se pierde.

    Un `Message-ID` ya visto devuelve el registro existente **marcado
    DUPLICADO solo en memoria**: en la base conserva su resultado real (si ya
    se procesó, sigue PROCESADO). Si seguía PENDIENTE (un reintento del Worker
    tras morir el hilo) se devuelve tal cual para que se vuelva a lanzar.
    """
    mensaje = email.message_from_bytes(mime_bytes, policy=policy.default)
    message_id = (str(mensaje.get('Message-ID') or '')).strip()[:255]
    if not message_id:
        message_id = f"sha256:{hashlib.sha256(mime_bytes).hexdigest()}"
    existente = CorreoEstadoCuenta.objects.filter(message_id=message_id).first()
    if existente is None:
        try:
            with transaction.atomic():
                return CorreoEstadoCuenta.objects.create(
                    message_id=message_id, remitente=str(mensaje.get('From') or '')[:255],
                    asunto=str(mensaje.get('Subject') or '')[:500],
                    archivo_eml=ContentFile(mime_bytes, name=f"{hashlib.sha256(mime_bytes).hexdigest()[:24]}.eml"))
        except IntegrityError:
            existente = CorreoEstadoCuenta.objects.get(message_id=message_id)
    if existente.resultado == 'PENDIENTE':
        return existente  # el hilo pudo morir: quien llama lo vuelve a lanzar (la reserva evita el doble proceso)
    existente.resultado = 'DUPLICADO'
    return existente


def lanzar_procesamiento(bitacora_id):
    """Procesa en segundo plano (pool acotado): el Worker espera un 2xx rápido."""
    segundo_plano.ejecutar('general', _procesar_bitacora, bitacora_id)


def _procesar_bitacora(bitacora_id):
    procesar_correo(CorreoEstadoCuenta.objects.get(pk=bitacora_id))


# ─── Remitente (DKIM) ──────────────────────────────────────────────────────

def _txt_dkim(nombre, timeout=5):
    from dkim.dnsplug import get_txt
    return get_txt(nombre, timeout=timeout)


# Cabeceras que no pueden repetirse: si hubiera dos, la firma y el lector de MIME podrían
# tomar cada uno una distinta (dkimpy busca desde abajo; `email` devuelve la de arriba).
CABECERAS_UNICAS = (b'from', b'content-type', b'content-transfer-encoding', b'mime-version')


def _verificar_remitente(raw):
    """Exige una firma DKIM válida de BBVA alineada con el From (ver `verificar_firma_dkim`)."""
    verificar_firma_dkim(raw, dominios=DOMINIOS_BANCO, quien='BBVA')


def verificar_firma_dkim(raw, *, dominios=None, quien='el remitente'):
    """Exige una firma DKIM válida alineada con el dominio del From (y, si se dan, que ese dominio
    esté en `dominios`).

    El Worker ya filtra por remitente, pero la cabecera `Authentication-Results`
    que revisa se puede falsificar en un correo enviado directo a la ruta; la
    firma no. Además se cierra todo lo que haría que la firma y el lector de
    MIME vean correos distintos: CR suelto, cabeceras clave repetidas, firmas
    con `l=` o que no cubren el From. Si la llave no se pudo consultar
    (DNS caído) es ERROR y se reintenta; lo demás es IGNORADO con pendiente.
    """
    import re

    import dkim
    rechazo = CorreoIgnorado(f"El correo no trae una firma DKIM válida de {quien}; no se procesó.")
    if re.search(rb'\r(?!\n)', raw):
        raise rechazo  # dkimpy y `email` cortarían las líneas distinto
    mensaje = email.message_from_bytes(raw, policy=policy.default)
    dominio = parseaddr(str(mensaje.get('From') or ''))[1].rpartition('@')[2].lower()
    if not dominio or (dominios is not None and dominio not in dominios):
        raise CorreoIgnorado(f"El correo no viene de {quien}; no se procesó.")
    try:
        verificador = dkim.DKIM(raw)
    except dkim.DKIMException as e:
        raise rechazo from e
    nombres = [k.lower() for k, _ in verificador.headers]
    if any(nombres.count(c) > 1 or len(mensaje.get_all(c.decode()) or []) > 1 for c in CABECERAS_UNICAS):
        raise rechazo
    sufijo = f'._domainkey.{dominio}.'
    sin_llave = []

    def dns(nombre, timeout=5):
        try:
            valor = _txt_dkim(nombre, timeout=timeout)
        except Exception:
            valor = None
        texto = nombre.decode() if isinstance(nombre, bytes) else nombre
        if not valor and texto.lower().endswith(sufijo):
            sin_llave.append(texto)  # solo cuenta la llave del banco, no la de una firma ajena
        return valor

    for idx in range(nombres.count(b'dkim-signature')):
        try:
            valida = verificador.verify(idx=idx, dnsfunc=dns)
        except dkim.DKIMException:
            continue
        firmante = verificador.domain or b''
        firmante = (firmante.decode() if isinstance(firmante, bytes) else firmante).lower()
        campos = verificador.signature_fields or {}
        if (valida and firmante == dominio and b'l' not in campos
                and b'from' in [h.lower() for h in verificador.include_headers]):
            return
    if sin_llave:
        raise ErrorCorreo(f"No se pudo consultar la llave DKIM de {quien}; se reintentará.")
    raise rechazo


# ─── Adjuntos ──────────────────────────────────────────────────────────────

def _adjuntos(mensaje):
    """[(nombre, bytes)] de los adjuntos reales del correo."""
    salida = []
    for parte in mensaje.walk():
        if parte.is_multipart():
            continue
        nombre = parte.get_filename() or ''
        tipo = parte.get_content_type()
        if not nombre and tipo not in ('application/pdf', 'application/zip', 'text/xml', 'application/xml'):
            continue
        contenido = parte.get_payload(decode=True)
        if contenido:
            salida.append((nombre, contenido))
    return salida


def _formato(nombre, contenido):
    n = nombre.lower()
    if n.endswith('.zip') or contenido[:4] == b'PK\x03\x04':
        return 'ZIP'
    if n.endswith('.pdf') or contenido[:5] == b'%PDF-':
        return 'PDF'
    if n.endswith('.xml') or contenido.lstrip()[:5] == b'<?xml':
        return 'XML'
    return None


def _leer_zip(contenido, contrasenas, max_miembros=MAX_ZIP_MIEMBROS, formatos=('PDF', 'XML')):
    """Archivos PDF/XML del ZIP. Prueba sin contraseña y luego con cada una."""
    try:
        zf = pyzipper.AESZipFile(io.BytesIO(contenido))
        miembros = [i for i in zf.infolist() if not i.is_dir()]
    except (pyzipper.BadZipFile, NotImplementedError, EOFError) as e:
        raise ErrorCorreo("El ZIP adjunto no se pudo abrir.") from e
    if len(miembros) > max_miembros or sum(i.file_size for i in miembros) > MAX_BYTES_DESCOMPRIMIDOS:
        raise ErrorCorreo("El ZIP adjunto es demasiado grande.")
    cifrado = any(i.flag_bits & 0x1 for i in miembros)
    if cifrado and not contrasenas:
        raise ErrorCorreo("El ZIP trae contraseña y la cuenta bancaria no tiene una capturada.")
    intentos = contrasenas if cifrado else [None]
    for clave in intentos:
        zf.setpassword(clave.encode() if clave else None)
        try:
            return _leer_miembros(zf, miembros, formatos)
        except RuntimeError:  # contraseña incorrecta (o archivo inválido)
            continue
        except (pyzipper.BadZipFile, NotImplementedError, EOFError, zlib.error) as e:
            raise ErrorCorreo("El ZIP adjunto está dañado.") from e
    raise ErrorCorreo("Contraseña incorrecta del ZIP.")


def _leer_miembros(zf, miembros, formatos):
    """PDF/XML del ZIP leyendo con tope: el tamaño declarado en el encabezado puede mentir."""
    restante, salida = MAX_BYTES_DESCOMPRIMIDOS, []
    for i in miembros:
        with zf.open(i) as fh:
            contenido = fh.read(restante + 1)
        restante -= len(contenido)
        if restante < 0:
            raise ErrorCorreo("El ZIP adjunto es demasiado grande.")
        if _formato(i.filename, contenido) in formatos:
            salida.append((i.filename, contenido))
    return salida


def _descifrar_pdf(contenido, contrasenas):
    """Si el PDF trae contraseña lo guarda sin ella (los parsers no abren PDF cifrados)."""
    with CANDADO_PDFIUM:
        return _descifrar_pdf_sin_candado(contenido, contrasenas)


def _descifrar_pdf_sin_candado(contenido, contrasenas):
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_raw
    try:
        pdfium.PdfDocument(contenido).close()
        return contenido
    except pdfium.PdfiumError as e:
        if e.err_code != pdfium_raw.FPDF_ERR_PASSWORD:
            raise ErrorCorreo("El PDF adjunto no se pudo abrir.") from e
    if not contrasenas:
        raise ErrorCorreo("El PDF trae contraseña y la cuenta bancaria no tiene una capturada.")
    for clave in contrasenas:
        try:
            doc = pdfium.PdfDocument(contenido, password=clave)
        except pdfium.PdfiumError:
            continue
        salida = io.BytesIO()
        doc.save(salida, flags=pdfium_raw.FPDF_REMOVE_SECURITY)
        doc.close()
        return salida.getvalue()
    raise ErrorCorreo("Contraseña incorrecta del PDF.")


def _elegir_archivo(mensaje, contrasenas):
    """(formato, bytes, datos_del_parser). El XML gana si su parser lo lee; si no, el PDF."""
    por_formato = {'XML': [], 'PDF': []}
    hubo_adjunto = False
    for nombre, contenido in _adjuntos(mensaje):
        formato = _formato(nombre, contenido)
        if formato == 'ZIP':
            hubo_adjunto = True
            for n, c in _leer_zip(contenido, contrasenas):
                por_formato[_formato(n, c)].append(c)
        elif formato in por_formato:
            hubo_adjunto = True
            por_formato[formato].append(contenido)
    if not hubo_adjunto:
        raise CorreoIgnorado("El correo no trae adjunto (solo una liga): hay que descargar el estado de cuenta "
                             "desde BBVA y subirlo a mano.")
    parsers = {'XML': _parsear_xml_bbva, 'PDF': _parsear_pdf_bbva}
    fallo = None
    for formato in ('XML', 'PDF'):
        for contenido in por_formato[formato]:
            try:
                if formato == 'PDF':
                    contenido = _descifrar_pdf(contenido, contrasenas)
                return formato, contenido, parsers[formato](io.BytesIO(contenido))
            except NotImplementedError:
                continue
            except ErrorCorreo as e:
                fallo = fallo or e
            except Exception as e:
                logger.error("Estado de cuenta por correo: no se pudo leer el %s adjunto (%s)", formato, type(e).__name__)
                fallo = fallo or ErrorCorreo("El archivo adjunto no tiene el formato de un estado de cuenta BBVA.")
    raise fallo or ErrorCorreo("El correo no trae un PDF o XML de estado de cuenta que se pueda leer.")


# ─── Procesamiento ─────────────────────────────────────────────────────────

def _mes_texto(mes, anio):
    return f"{MESES[mes - 1]} {anio}"


def _procesar(bitacora):
    with bitacora.archivo_eml.open('rb') as fh:
        raw = fh.read()
    _verificar_remitente(raw)
    mensaje = email.message_from_bytes(raw, policy=policy.default)
    formato, contenido, datos = _elegir_archivo(mensaje, _contrasenas())
    _movs, _saldo_ini, _saldo_fin, numero_cuenta, fecha_corte = datos
    numero_cuenta = (numero_cuenta or '').strip()
    cuentas = list(CuentaBancaria.objects.filter(activa=True, numero_cuenta=numero_cuenta)) if numero_cuenta else []
    if len(cuentas) != 1:
        raise ErrorCorreo("El número de cuenta del estado de cuenta no corresponde a una cuenta bancaria activa.")
    cuenta = cuentas[0]
    if not fecha_corte:
        raise ErrorCorreo("No se pudo leer la fecha de corte del estado de cuenta.")
    # Mismo criterio que la carga manual de una cuenta que corta a fin de mes
    # (Maestra PYME): el periodo es el mes de la fecha de corte.
    mes, anio = fecha_corte.month, fecha_corte.year

    existente = EstadoCuentaBancario.objects.filter(
        cuenta_bancaria=cuenta, periodo_mes=mes, periodo_anio=anio).first()
    nombre = f"estado_cuenta_{cuenta.pk}_{anio}{mes:02d}.{formato.lower()}"
    if existente is not None:
        # Reintento de un intento propio que no terminó: se reutiliza; lo demás ya estaba cargado.
        propio = existente.origen == 'CORREO' and (
            existente.estado in ('ERROR', 'SUBIDO')
            or (existente.pk == bitacora.estado_cuenta_id and existente.estado != 'CONCILIADO'))
        if not propio:
            bitacora.estado_cuenta = existente
            raise CorreoIgnorado(
                f"El estado de cuenta de {_mes_texto(mes, anio)} ya estaba cargado "
                f"({timezone.localtime(existente.created_at):%d/%m/%Y}, {existente.get_estado_display().lower()}). "
                "No se cambió.")
        estado = existente
        estado.archivo.save(nombre, ContentFile(contenido), save=False)
        estado.formato = formato
        estado.save(update_fields=['archivo', 'formato', 'updated_at'])
    else:
        estado = EstadoCuentaBancario.objects.create(
            cuenta_bancaria=cuenta, banco='BBVA', periodo_mes=mes, periodo_anio=anio, formato=formato,
            origen='CORREO', archivo=ContentFile(contenido, name=nombre))
    bitacora.estado_cuenta = estado
    # El vínculo se guarda ya: si el proceso muere ahora, el reintento sabe que ese estado es suyo.
    CorreoEstadoCuenta.objects.filter(pk=bitacora.pk).update(estado_cuenta=estado)
    try:
        procesar_estado_cuenta(estado)
    except Exception as e:
        logger.error("Estado de cuenta por correo: falló procesar_estado_cuenta (estado %s): %s",
                     estado.pk, type(e).__name__)
        raise ErrorCorreo("El estado de cuenta se guardó pero no se pudo procesar; se reintentará solo.") from e
    estado.refresh_from_db()
    bitacora.advertencia = _advertencia_continuidad(estado)
    _cadena_post_proceso(estado)
    return estado


def _advertencia_continuidad(estado):
    """Saldos que no encadenan con el mes anterior. No bloquea: puede faltar un mes."""
    mes, anio = (12, estado.periodo_anio - 1) if estado.periodo_mes == 1 else (estado.periodo_mes - 1, estado.periodo_anio)
    previo = EstadoCuentaBancario.objects.filter(
        cuenta_bancaria=estado.cuenta_bancaria, periodo_mes=mes, periodo_anio=anio).first()
    if (previo and previo.saldo_final_estado is not None and estado.saldo_inicial_estado is not None
            and previo.saldo_final_estado != estado.saldo_inicial_estado):
        return (f"El saldo inicial no coincide con el saldo final del estado de {_mes_texto(mes, anio)}: "
                "puede faltar un mes o haber un movimiento fuera de los estados cargados.")
    return ''


# Punto de enganche de la cadena posterior (Issue #401, ajuste 4). Hoy
# `procesar_estado_cuenta()` ya corrió las reglas existentes (emparejar,
# abonos de clientes por folio, CFDI, reglas por texto). Las capas nuevas
# —gastos sin factura (fase 4) y preguntas al contador— se agregan aquí como
# `callable(estado_cuenta)`, en ese orden.
CADENA_POST_PROCESO = []


def _cadena_post_proceso(estado):
    for capa in CADENA_POST_PROCESO:
        try:
            capa(estado)
        except Exception:
            logger.exception("Estado de cuenta por correo: falló la capa %s", getattr(capa, '__name__', capa))


def procesar_correo(bitacora):
    """Procesa una bitácora PENDIENTE o con ERROR. Reutilizable por el reproceso."""
    # Reserva atómica: pasa a PROCESANDO solo si estaba libre (o abandonada hace más de 15 min),
    # así el hilo del webhook, el cron y el admin no procesan el mismo correo a la vez.
    ahora = timezone.now()
    libre = Q(resultado__in=('PENDIENTE', 'ERROR')) | Q(resultado='PROCESANDO', updated_at__lt=ahora - ABANDONO)
    if not CorreoEstadoCuenta.objects.filter(libre, pk=bitacora.pk, intentos__lt=CorreoEstadoCuenta.MAX_INTENTOS).update(
            resultado='PROCESANDO', intentos=F('intentos') + 1, updated_at=ahora):
        return bitacora
    bitacora.refresh_from_db()
    try:
        estado = _procesar(bitacora)
    except ErrorCorreo as e:
        bitacora.resultado, bitacora.detalle = e.resultado, str(e)[:500]
    except Exception:
        logger.exception("Estado de cuenta por correo: error inesperado (bitácora %s)", bitacora.pk)
        bitacora.resultado, bitacora.detalle = 'ERROR', "Error inesperado al procesar el correo."
    else:
        bitacora.resultado, bitacora.detalle = 'PROCESADO', ''
        bitacora.estado_cuenta = estado
    bitacora.save()
    _avisar(bitacora)
    return bitacora


# ─── Avisos ────────────────────────────────────────────────────────────────

def _telefonos_aviso():
    from comunicacion.services_responsables import telefonos_aviso
    return list(dict.fromkeys(telefonos_aviso('DIRECCION') + telefonos_aviso('CONTADOR')))


def _pendiente_por_clave(clave):
    from comunicacion.models import Pendiente
    return Pendiente.objects.filter(clave_idempotencia=clave, estado='ABIERTO').first()


def _avisar(bitacora):
    """Éxito → WhatsApp; error o liga → Pendiente URGENTE. Nunca lanza."""
    try:
        from comunicacion import services_pendientes as pend
        from comunicacion.formato_wa import Aviso
        clave = f'estado_correo:{bitacora.pk}'
        if bitacora.resultado == 'PROCESADO':
            estado = bitacora.estado_cuenta
            for k in (clave, f'estado_no_llego:{estado.cuenta_bancaria_id}:{estado.periodo_anio}-{estado.periodo_mes:02d}'):
                abierto = _pendiente_por_clave(k)
                if abierto is not None:
                    pend.resolver(abierto)
            total = estado.movimientos.count()
            sin = estado.movimientos.filter(movimiento_contable__isnull=True).count()
            al_contador = enviar_al_contador(estado)
            from .services_abonos import resumen_de_estado
            abonos = resumen_de_estado(estado)
            aviso = Aviso(
                titulo=f"Estado de cuenta BBVA de {_mes_texto(estado.periodo_mes, estado.periodo_anio)} cargado",
                categoria='Contabilidad',
                lineas=[f"{total} movimientos", f"{sin} sin conciliar",
                        (f"{abonos['identificados']} pagos identificados, {abonos['por_confirmar']} por confirmar"
                         if abonos['identificados'] or abonos['por_confirmar'] else ''),
                        "PDF enviado al correo del contador" if al_contador else '',
                        "Revisa la advertencia en Correos" if bitacora.advertencia else ''])
            for telefono in _telefonos_aviso():
                pend._enviar_aviso(telefono, aviso, clave=f'{clave}:ok:{telefono}')
        elif bitacora.resultado == 'ERROR' or (bitacora.resultado == 'IGNORADO' and _ignorado_sin_resolver(bitacora)):
            hubo_mas = bitacora.resultado == 'ERROR' and bitacora.intentos < CorreoEstadoCuenta.MAX_INTENTOS
            sufijo = " Se reintentará solo." if hubo_mas else " Ya no se reintentará: revísalo en Correos."
            detalle = f"{bitacora.detalle}{sufijo}"
            pendiente = pend.registrar_pendiente(
                titulo="Estado de cuenta BBVA por correo: no se pudo cargar", rol='DIRECCION', tipo='OTRO',
                severidad='URGENTE', detalle=detalle, objeto=bitacora, clave_idempotencia=clave)
            if pendiente is not None and pendiente.estado == 'ABIERTO' and pendiente.detalle != detalle:
                pendiente.detalle = detalle  # el texto refleja el último intento, no el primero
                pendiente.save(update_fields=['detalle', 'updated_at'])
    except Exception:
        logger.exception("Estado de cuenta por correo: no se pudo avisar")


def enviar_al_contador(estado, *, reenvio=False):
    """Manda al correo del contador el estado de cuenta (el archivo ya sin contraseña) para su
    control interno. Una sola vez por estado de cuenta, salvo `reenvio`. Devuelve si salió; nunca lanza."""
    from django.conf import settings
    from django.core.mail import EmailMessage

    from comunicacion.services import reservar_comunicacion
    from facturacion.models import ConfiguracionContador

    contador = ConfiguracionContador.get_activo()
    if not contador or not contador.email:
        logger.info("Estado de cuenta %s: no hay correo de contador configurado", estado.pk)
        return False
    periodo = _mes_texto(estado.periodo_mes, estado.periodo_anio)
    asunto = f"Estado de cuenta BBVA {periodo}"
    clave = f'estado_cuenta:{estado.pk}:contador'
    if reenvio:
        clave = f'{clave}:{timezone.now():%Y%m%d%H%M%S%f}'
    comm = reservar_comunicacion(
        canal='EMAIL', tipo='OTRO', trigger='SIGNAL', destinatario=contador.email, asunto=asunto,
        estado='PENDIENTE', clave_idempotencia=clave)
    if comm is None:
        return False
    try:
        cuenta = estado.cuenta_bancaria
        saldo = lambda v: f"${v:,.2f}" if v is not None else "sin dato"  # noqa: E731
        cuerpo = (
            f"Hola {contador.nombre}:\n\n"
            f"Te compartimos el estado de cuenta BBVA de {periodo} "
            f"(cuenta terminada en {(cuenta.numero_cuenta or '')[-4:]}) para tu control interno.\n\n"
            f"Saldo inicial: {saldo(estado.saldo_inicial_estado)}\n"
            f"Saldo final: {saldo(estado.saldo_final_estado)}\n"
            f"Movimientos: {estado.movimientos.count()}\n\n"
            "Va adjunto sin contraseña. Quinta Ko'ox Tanil."
        )
        with estado.archivo.open('rb') as f:
            contenido = f.read()
        extension = (estado.archivo.name.rsplit('.', 1)[-1] or 'pdf').lower()
        nombre = f"EstadoCuenta_BBVA_{estado.periodo_anio}-{estado.periodo_mes:02d}.{extension}"
        tipo_mime = 'application/pdf' if extension == 'pdf' else 'application/xml'
        correo = EmailMessage(asunto, cuerpo, settings.ERP_EMAIL_REMITENTE_NOTIFICACIONES, [contador.email])
        correo.attach(nombre, contenido, tipo_mime)
        correo.send()
        comm.estado, comm.fecha_envio = 'ENVIADO', timezone.now()
    except Exception as e:
        logger.exception("Estado de cuenta %s: no se pudo enviar al contador", estado.pk)
        comm.estado, comm.error = 'FALLIDO', str(e)[:1000]
    comm.save()
    return comm.estado == 'ENVIADO'


def _ignorado_sin_resolver(bitacora):
    """IGNORADO que sí requiere a una persona: solo una liga, o un estado del mes que quedó a medias."""
    estado = bitacora.estado_cuenta
    return estado is None or estado.estado in ('SUBIDO', 'ERROR')


def avisar_si_no_llego(hoy=None):
    """Desde el día 7 del mes, una vez por mes y cuenta: aún no hay estado de cuenta del mes anterior."""
    from comunicacion.services_pendientes import registrar_pendiente
    hoy = hoy or timezone.localdate()
    if hoy.day < DIA_AVISO_NO_LLEGO:
        return 0
    mes, anio = (12, hoy.year - 1) if hoy.month == 1 else (hoy.month - 1, hoy.year)
    avisos = 0
    cuentas = CuentaBancaria.objects.filter(activa=True, banco__icontains='bbva').exclude(numero_cuenta='')
    for cuenta in cuentas:
        if not cuenta.operaba_en(anio, mes):
            continue  # alta posterior al mes: no tenía estado que esperar
        if EstadoCuentaBancario.objects.filter(cuenta_bancaria=cuenta, periodo_mes=mes, periodo_anio=anio).exists():
            continue
        pendiente = registrar_pendiente(
            titulo=f"No ha llegado el estado de cuenta BBVA de {_mes_texto(mes, anio)}", rol='DIRECCION',
            tipo='OTRO', severidad='URGENTE',
            detalle="Debió llegar por correo el día 1 o 2. Revisa el filtro de Gmail y la bitácora de Correos; "
                    "si no aparece, descárgalo de BBVA y súbelo a mano.",
            clave_idempotencia=f'estado_no_llego:{cuenta.pk}:{anio}-{mes:02d}')
        avisos += 1 if pendiente else 0
    return avisos


def reprocesar_pendientes(aplicar=False):
    """Bitácoras PENDIENTE o ERROR con intentos disponibles. Devuelve (candidatas, procesadas_ok)."""
    libre = Q(resultado__in=('PENDIENTE', 'ERROR')) | Q(resultado='PROCESANDO', updated_at__lt=timezone.now() - ABANDONO)
    candidatas = list(CorreoEstadoCuenta.objects.filter(
        libre, intentos__lt=CorreoEstadoCuenta.MAX_INTENTOS).order_by('recibido_en'))
    if not aplicar:
        return len(candidatas), 0
    ok = 0
    for bitacora in candidatas:
        if procesar_correo(bitacora).resultado == 'PROCESADO':
            ok += 1
    return len(candidatas), ok
