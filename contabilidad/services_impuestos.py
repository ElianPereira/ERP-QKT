"""
Declaraciones de impuestos: registro, avisos, vencimientos y pago
==================================================================
Flujo: el contador manda el acuse (correo a impuestos@ o carga manual) → `registrar_documento()` lo lee
(`services_acuses`), lo compara con el reporte «Impuestos del mes» y avisa a Dirección por WhatsApp con
la línea de captura y los días que quedan. `revisar_vencimientos()` (diario) recuerda a los 3 días de llegar y un día
antes, avisa cuando ya corre el recargo y, si la línea se vence sin pago, la marca vencida y le pide
al contador una nueva. El pago se registra con el botón «Ya la pagué», desde el admin o solo, cuando el
cargo aparece en el estado de cuenta.

Criterio contable del pago (póliza E, origen IMPUESTOS):
- ISR RESICO → DEBE «Pagos provisionales de ISR» (114.01, activo): son acreditables en la anual
  (art. 113-F LISR), junto con el ISR que retienen los clientes (113.02).
- IVA → DEBE «IVA trasladado» (208.01): el pago liquida el pasivo neto del mes. La compensación mensual
  de trasladado contra acreditable, si el contador la asienta, es su póliza de determinación.
- Retenciones a proveedores → DEBE 208.02 / 208.03 (se enteran).
- Actualización y recargos → no deducible financiero (art. 28-I LISR): los de cada concepto (cantidad a
  pagar por encima de lo «A cargo») y lo que una línea nueva traiga por encima de lo declarado.
- HABER: bancos de la cuenta desde la que se pagó.
Si falta una cuenta o el importe no cuadra, la póliza queda en BORRADOR con un pendiente: nunca se
aplica algo descuadrado.
"""
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import (
    ConceptoDeclaracion,
    ConfiguracionContable,
    CuentaBancaria,
    DeclaracionImpuesto,
    LineaCaptura,
    MovimientoContable,
    Poliza,
    SaldoApertura,
    UnidadNegocio,
    normalizar_texto_banco,
)
from .services_acuses import Lectura, LecturaNoDisponible, leer, leer_comprobante

logger = logging.getLogger(__name__)

CERO = Decimal('0.00')
DIAS_SEGUIMIENTO = 3   # recordatorio a los N días de llegar la línea, si sigue sin pagar
DIA_ULTIMO_AVISO = 1   # el último recordatorio: un día antes de que venza la obligación
TOLERANCIA_COMPARACION = Decimal('10.00')  # el SAT redondea a pesos por concepto
DIAS_TRAS_VIGENCIA = 3                      # un cargo del banco puede fecharse un par de días después
OPERACION_POR_IMPUESTO = {
    'ISR_RESICO': 'PAGOS_PROVISIONALES_ISR',
    'IVA': 'IVA_TRASLADADO',
    'RET_ISR': 'ISR_RETENIDO_PROVEEDORES',
    'RET_IVA': 'IVA_RETENIDO_PROVEEDORES',
    'OTRO': 'GASTO_IMPUESTOS',
}
OPERACION_RECARGOS = 'NO_DEDUCIBLE_FINANCIERO'
RE_BOTON = re.compile(r'^imp:(\d+):ok$')
RE_TEXTO_SAT = re.compile(r'SAT|IMPUEST|CONTRIBUC|LINEA DE CAPTURA|PAGO REFERENCIADO|TESOFE|HACIENDA')
RE_PIE_COMPROBANTE = re.compile(r'\b(sat|impuest|declar|comprobante|linea)', re.IGNORECASE)


@dataclass
class Resultado:
    declaracion: Optional[DeclaracionImpuesto]
    nueva: bool
    mensaje: str


# ─── Utilidades ────────────────────────────────────────────────────────────

def dinero(valor) -> str:
    return f"${(valor or CERO):,.2f}"


def _base_url() -> str:
    return (getattr(settings, 'ERP_PORTAL_URL', '') or '').rstrip('/')


def url_declaracion(decl) -> str:
    return _base_url() + reverse('admin:contabilidad_declaracionimpuesto_change', args=[decl.pk])


def _periodo(decl) -> str:
    texto = decl.periodo_texto
    return texto[:1].upper() + texto[1:]


def _cuando(dias: Optional[int]) -> str:
    if dias is None:
        return ''
    if dias > 1:
        return f"en {dias} días"
    if dias == 1:
        return "mañana"
    if dias == 0:
        return "hoy"
    return f"hace {-dias} día{'s' if dias != -1 else ''}"


def _marcar_aviso(decl, marca) -> bool:
    """Reserva una marca de aviso en la declaración. False si ya estaba (no se repite)."""
    with transaction.atomic():
        fresca = DeclaracionImpuesto.objects.select_for_update().get(pk=decl.pk)
        marcas = list(fresca.avisos_enviados or [])
        if marca in marcas:
            return False
        marcas.append(marca)
        DeclaracionImpuesto.objects.filter(pk=decl.pk).update(avisos_enviados=marcas)
    decl.avisos_enviados = marcas
    return True


def _telefonos(rol):
    from comunicacion.services_responsables import telefonos_aviso
    return [t for t in telefonos_aviso(rol) if t]


def _resolver_pendientes(decl):
    from comunicacion.services_pendientes import resolver_de_objeto
    resolver_de_objeto(decl)


def _pendiente(decl, *, titulo, detalle, clave, urgente=True, rol='DIRECCION', vence_en=None):
    from comunicacion.services_pendientes import registrar_pendiente
    return registrar_pendiente(titulo=titulo, rol=rol, tipo='OTRO', severidad='URGENTE' if urgente else 'NORMAL',
                               detalle=detalle, objeto=decl, clave_idempotencia=clave, vence_en=vence_en)


# ─── Comparación con el reporte «Impuestos del mes» ───────────────────────

def comparar_con_erp(decl) -> dict:
    """Lo declarado contra lo que calculan los libros del ERP. Solo informativo: la declaración la
    hace el contador y puede tener información que el ERP no tiene."""
    try:
        from reportes.services.impuestos import ImpuestosMesService
        erp = ImpuestosMesService.generar(decl.ejercicio, decl.mes)
    except Exception:
        logger.exception("Impuestos: no se pudo calcular el reporte del mes para comparar")
        return {}
    declarado = {'ISR_RESICO': CERO, 'IVA': CERO, 'IVA_FAVOR': CERO}
    for c in decl.conceptos.all():
        if c.impuesto == 'ISR_RESICO':
            declarado['ISR_RESICO'] += c.a_pagar
        elif c.impuesto == 'IVA':
            declarado['IVA'] += c.a_pagar
            declarado['IVA_FAVOR'] += c.a_favor
    filas = [
        ('ISR RESICO a pagar', declarado['ISR_RESICO'], erp['isr']['a_pagar']),
        ('IVA a pagar', declarado['IVA'], erp['iva']['a_cargo']),
        ('IVA a favor', declarado['IVA_FAVOR'], erp['iva']['a_favor']),
    ]
    resultado = {'filas': [], 'diferencias': []}
    for nombre, dec, calc in filas:
        resultado['filas'].append({'concepto': nombre, 'declarado': str(dec), 'erp': str(calc)})
        if abs(dec - calc) > TOLERANCIA_COMPARACION:
            resultado['diferencias'].append(f"{nombre}: declarado {dinero(dec)}, ERP {dinero(calc)}")
    return resultado


# ─── Registro del documento ────────────────────────────────────────────────

def registrar_documento(contenido: bytes, *, origen='ADMIN', nombre='acuse.pdf', usuario=None,
                        avisar=True) -> Resultado:
    """Lee un PDF (acuse o línea de captura) y lo registra. Idempotente por número de operación y
    por línea de captura. Lanza `LecturaNoDisponible` si todavía no se puede leer."""
    lectura = leer(contenido)
    if lectura.tipo_documento == 'OTRO':
        return Resultado(None, False, "El PDF no es un acuse ni una línea de captura del SAT.")
    if lectura.tipo_documento == 'ACUSE':
        resultado = _registrar_acuse(lectura, contenido, origen=origen, nombre=nombre, usuario=usuario)
    else:
        resultado = _registrar_linea(lectura, contenido, nombre=nombre, usuario=usuario)
    if avisar and resultado.nueva and resultado.declaracion is not None:
        avisar_registro(resultado.declaracion)
    return resultado


def _estado_inicial(lectura: Lectura) -> str:
    if lectura.problemas:
        return 'POR_REVISAR'
    return 'POR_PAGAR' if (lectura.importe or CERO) > 0 else 'SIN_PAGO'


def _registrar_acuse(lectura: Lectura, contenido, *, origen, nombre, usuario) -> Resultado:
    existente = DeclaracionImpuesto.objects.filter(numero_operacion=lectura.numero_operacion).first() \
        if lectura.numero_operacion else None
    if existente is not None:
        return Resultado(existente, False, f"La declaración {existente.numero_operacion} ya estaba registrada.")
    if lectura.linea and LineaCaptura.objects.filter(linea=lectura.linea).exists():
        lectura.problemas.append("La línea de captura ya está registrada en otra declaración.")
    with transaction.atomic():
        decl = DeclaracionImpuesto(
            rfc=lectura.rfc[:13], ejercicio=lectura.ejercicio or timezone.localdate().year,
            mes=lectura.mes or 0, tipo=lectura.tipo, numero_operacion=lectura.numero_operacion or None,
            fecha_presentacion=lectura.fecha_presentacion, vencimiento=lectura.vencimiento,
            importe_a_pagar=lectura.importe or CERO, estado=_estado_inicial(lectura), origen=origen,
            lectura=lectura.como_dict(), motivo_revision='\n'.join(lectura.problemas),
            created_by=usuario if getattr(usuario, 'pk', None) else None)
        decl.acuse.save(_nombre_archivo(lectura, nombre), ContentFile(contenido), save=False)
        decl.save()
        ConceptoDeclaracion.objects.bulk_create([
            ConceptoDeclaracion(declaracion=decl, impuesto=c['impuesto'], descripcion=c['descripcion'],
                                a_cargo=c['a_cargo'], a_favor=c['a_favor'], a_pagar=c['a_pagar'])
            for c in lectura.conceptos])
        if len(lectura.linea) == 20 and (lectura.importe or CERO) > 0 \
                and not LineaCaptura.objects.filter(linea=lectura.linea).exists():
            LineaCaptura.objects.create(declaracion=decl, linea=lectura.linea, importe=lectura.importe,
                                        vigencia=lectura.vigencia)
        _sustituir_anteriores(decl)
    decl.comparacion = comparar_con_erp(decl)
    decl.save(update_fields=['comparacion', 'updated_at'])
    return Resultado(decl, True, f"Declaración de {decl.periodo_texto} registrada: {decl.get_estado_display()}.")


def _nombre_archivo(lectura: Lectura, nombre: str) -> str:
    if lectura.ejercicio and lectura.mes:
        return f"QKT_Acuse_{lectura.ejercicio}-{lectura.mes:02d}_{lectura.numero_operacion or 'sin-numero'}.pdf"
    return nombre or 'acuse.pdf'


def _sustituir_anteriores(decl):
    """Una declaración nueva del mismo periodo (complementaria) sustituye a las anteriores que no se
    pagaron; una ya pagada se conserva (lo pagado cuenta en la complementaria)."""
    anteriores = DeclaracionImpuesto.objects.filter(
        rfc=decl.rfc, ejercicio=decl.ejercicio, mes=decl.mes,
        estado__in=('POR_REVISAR', 'POR_PAGAR', 'VENCIDA', 'SIN_PAGO'),
    ).exclude(pk=decl.pk)
    for anterior in anteriores:
        anterior.estado, anterior.sustituida_por = 'SUSTITUIDA', decl
        anterior.save(update_fields=['estado', 'sustituida_por', 'updated_at'])
        anterior.lineas.filter(estado__in=('VIGENTE', 'VENCIDA')).update(estado='SUSTITUIDA', updated_at=timezone.now())
        _resolver_pendientes(anterior)


def _registrar_linea(lectura: Lectura, contenido, *, nombre, usuario) -> Resultado:
    """Línea de captura actualizada que manda el contador para una declaración ya registrada."""
    if LineaCaptura.objects.filter(linea=lectura.linea).exists():
        linea = LineaCaptura.objects.get(linea=lectura.linea)
        return Resultado(linea.declaracion, False, "Esa línea de captura ya estaba registrada.")
    decl = None
    if lectura.numero_operacion:
        decl = DeclaracionImpuesto.objects.filter(numero_operacion=lectura.numero_operacion).first()
    if decl is None and lectura.ejercicio and lectura.mes:
        decl = DeclaracionImpuesto.objects.filter(
            ejercicio=lectura.ejercicio, mes=lectura.mes,
            estado__in=('POR_REVISAR', 'POR_PAGAR', 'VENCIDA')).order_by('-created_at').first()
    if decl is None:
        return Resultado(None, False, "Llegó una línea de captura pero no encontré su declaración: súbela desde "
                                      "la declaración correspondiente.")
    if lectura.problemas or len(lectura.linea) != 20 or not lectura.importe:
        motivo = '\n'.join(lectura.problemas) or "La línea de captura no se leyó completa."
        _pendiente(decl, titulo=f"Revisar la línea nueva de impuestos de {decl.periodo_texto}", detalle=motivo,
                   clave=f'impuesto:{decl.pk}:linea_revisar:{lectura.linea or "sin-linea"}')
        return Resultado(decl, False, f"La línea nueva no pasó la validación: {motivo}")
    with transaction.atomic():
        decl.lineas.filter(estado__in=('VIGENTE', 'VENCIDA')).update(estado='SUSTITUIDA', updated_at=timezone.now())
        linea = LineaCaptura(declaracion=decl, linea=lectura.linea, importe=lectura.importe, vigencia=lectura.vigencia)
        linea.documento.save(f"QKT_Linea_{decl.ejercicio}-{decl.mes:02d}_{lectura.linea}.pdf", ContentFile(contenido),
                             save=False)
        linea.save()
        if decl.estado in ('POR_PAGAR', 'VENCIDA'):
            decl.estado = 'POR_PAGAR'
            decl.save(update_fields=['estado', 'updated_at'])
    _resolver_pendientes(decl)
    return Resultado(decl, True, f"Línea nueva registrada para {decl.periodo_texto}.")


def importe_codigo_barras(decl, linea) -> Optional[Decimal]:
    """Importe del código de barras del acuse, si es el de esa línea. None si no se leyó."""
    codigo = (decl.lectura or {}).get('codigo_barras')
    if not codigo or linea is None or codigo[0] != linea.linea:
        return None
    return Decimal(codigo[1])


def incongruencias(decl, linea) -> list:
    """Importes que no coinciden entre la línea, la declaración, los conceptos y el código de barras.
    Con alguna no se confirma ni se registra el pago. Una línea nueva con su propio documento ya se validó
    contra su código de barras y puede ser mayor a lo declarado (recargos)."""
    if linea is None or linea.documento:
        return []
    problemas = []
    if linea.importe != decl.importe_a_pagar:
        problemas.append(f"La línea de captura dice {dinero(linea.importe)} y la declaración "
                         f"{dinero(decl.importe_a_pagar)}.")
    codigo = importe_codigo_barras(decl, linea)
    if codigo is not None and codigo != linea.importe:
        problemas.append(f"La línea de captura dice {dinero(linea.importe)} y el código de barras del acuse "
                         f"{dinero(codigo)}, que es lo que cobra el banco.")
    suma = sum((c.a_pagar for c in decl.conceptos.all()), CERO)
    if suma != linea.importe:
        problemas.append(f"Los conceptos suman {dinero(suma)} y la línea de captura dice {dinero(linea.importe)}.")
    return problemas


def regresar_a_revision(decl, usuario=None) -> str:
    """Reabre una declaración sin pagar para corregir sus datos; deja de avisar hasta que se confirme."""
    if decl.estado not in DeclaracionImpuesto.ABIERTAS:
        return f"{_periodo(decl)}: solo se regresa a revisión una declaración sin pagar."
    decl.estado = 'POR_REVISAR'
    decl.motivo_revision = "Regresada a revisión para corregir sus datos."
    decl.updated_by = usuario if getattr(usuario, 'pk', None) else None
    decl.save(update_fields=['estado', 'motivo_revision', 'updated_by', 'updated_at'])
    _resolver_pendientes(decl)
    return f"Declaración de {decl.periodo_texto} en revisión: corrígela, guarda y confírmala."


def confirmar_revision(decl, usuario=None) -> str:
    """Quien revisó y corrigió en el admin una declaración «Por revisar» la deja lista para pagar."""
    if decl.estado != 'POR_REVISAR':
        return "Solo se confirman declaraciones por revisar."
    linea = decl.linea_vigente
    if decl.importe_a_pagar > 0 and (linea is None or linea.importe <= 0 or len(linea.linea) != 20):
        return "Falta una línea de captura vigente de 20 caracteres con su importe."
    problemas = incongruencias(decl, linea) if decl.importe_a_pagar > 0 else []
    if problemas:
        return f"No se confirmó {decl.periodo_texto}: " + ' '.join(problemas)
    decl.estado = 'POR_PAGAR' if decl.importe_a_pagar > 0 else 'SIN_PAGO'
    decl.motivo_revision = ''
    decl.updated_by = usuario if getattr(usuario, 'pk', None) else None
    decl.save(update_fields=['estado', 'motivo_revision', 'updated_by', 'updated_at'])
    _resolver_pendientes(decl)
    avisar_registro(decl)
    return f"Declaración de {decl.periodo_texto} confirmada."


# ─── Avisos ────────────────────────────────────────────────────────────────

def _lineas_aviso(decl, linea, hoy=None) -> list:
    dias = decl.dias_para_vencer(hoy)
    datos = [f"Importe: {dinero(linea.importe if linea else decl.importe_a_pagar)}"]
    if linea:
        datos.append(f"Línea de captura: {linea.linea_legible}")
    if decl.vencimiento:
        datos.append(f"Vence la obligación: {decl.vencimiento:%d/%m/%Y} ({_cuando(dias)})")
    if linea and linea.vigencia:
        datos.append(f"Línea vigente hasta: {linea.vigencia:%d/%m/%Y}")
    conceptos = ' · '.join(
        f"{c.get_impuesto_display()} {dinero(c.a_pagar)}" + (f" (a favor {dinero(c.a_favor)})" if c.a_favor else '')
        for c in decl.conceptos.all())
    if conceptos:
        datos.append(conceptos)
    return datos


def _enviar_a_direccion(decl, aviso, *, con_boton=True, linea=None):
    from comunicacion.services import enviar_whatsapp
    from comunicacion.services_pendientes import _enviar_aviso, ventana_abierta
    botones = [(f'imp:{decl.pk}:ok', 'Ya la pagué')] if con_boton else None
    for telefono in _telefonos('DIRECCION'):
        _enviar_aviso(telefono, aviso, botones=botones)
        if linea is not None and ventana_abierta(telefono):
            # La línea sola, sin espacios, para copiarla con un toque en la app de BBVA.
            enviar_whatsapp(tipo='OTRO', telefono=telefono, mensaje=linea.linea)


def avisar_registro(decl):
    """Aviso a Dirección al quedar registrada la declaración (y pendiente para pagarla). Nunca lanza."""
    try:
        from comunicacion.formato_wa import Aviso
        if decl.estado == 'POR_REVISAR':
            _pendiente(decl, titulo=f"Revisar el acuse de impuestos de {decl.periodo_texto}",
                       detalle=decl.motivo_revision or "La lectura del acuse no se pudo confirmar.",
                       clave=f'impuesto:{decl.pk}:revisar')
            return
        diferencias = (decl.comparacion or {}).get('diferencias') or []
        if decl.estado == 'SIN_PAGO':
            aviso = Aviso(titulo=f"Impuestos de {decl.periodo_texto}: sin pago", categoria='Contabilidad',
                          lineas=_lineas_aviso(decl, None) + [f"Diferencia con el ERP: {d}" for d in diferencias],
                          cierre="El contador presentó la declaración y no hay nada que pagar.",
                          enlace=url_declaracion(decl))
            _enviar_a_direccion(decl, aviso, con_boton=False)
            return
        linea = decl.linea_vigente
        dias = decl.dias_para_vencer()
        aviso = Aviso(
            titulo=f"Impuestos de {decl.periodo_texto}: pagar {dinero(linea.importe if linea else decl.importe_a_pagar)}",
            categoria='Contabilidad', urgente=dias is not None and dias <= 2,
            lineas=_lineas_aviso(decl, linea) + [f"Diferencia con el ERP: {d}" for d in diferencias],
            cierre="Págala en BBVA: Pagos › Impuestos › SAT línea de captura. Cuando la pagues, toca «Ya la pagué».",
            enlace=url_declaracion(decl))
        _enviar_a_direccion(decl, aviso, linea=linea)
        _pendiente(decl, titulo=f"Pagar impuestos de {decl.periodo_texto}: {dinero(decl.importe_a_pagar)}",
                   detalle='\n'.join(_lineas_aviso(decl, linea)),
                   clave=f'impuesto:{decl.pk}:pagar:{linea.pk if linea else 0}',
                   urgente=False, vence_en=_vence_en(decl))
    except Exception:
        logger.exception("Impuestos: no se pudo avisar la declaración %s", decl.pk)


def _vence_en(decl):
    if not decl.vencimiento:
        return None
    from datetime import datetime, time
    return timezone.make_aware(datetime.combine(decl.vencimiento, time(18, 0)))


def revisar_vencimientos(hoy=None) -> dict:
    """Corre a diario: recordatorios, aviso de recargos y líneas vencidas. Devuelve conteos."""
    from comunicacion.formato_wa import Aviso
    hoy = hoy or timezone.localdate()
    conteo = {'recordatorios': 0, 'recargos': 0, 'vencidas': 0}
    for decl in DeclaracionImpuesto.objects.filter(estado__in=DeclaracionImpuesto.ABIERTAS):
        linea = decl.linea_vigente
        if linea is not None and linea.vigencia and linea.vigencia < hoy:
            linea.estado = 'VENCIDA'
            linea.save(update_fields=['estado', 'updated_at'])
            decl.estado = 'VENCIDA'
            decl.save(update_fields=['estado', 'updated_at'])
            solicitar_linea_nueva(linea)
            conteo['vencidas'] += 1
            continue
        if decl.estado != 'POR_PAGAR' or linea is None:
            continue
        dias = decl.dias_para_vencer(hoy)
        if dias is None:
            continue
        if dias < 0:
            if _marcar_aviso(decl, f'{linea.pk}:recargos'):
                aviso = Aviso(titulo=f"Impuestos de {decl.periodo_texto}: ya venció la obligación",
                              categoria='Contabilidad', urgente=True, lineas=_lineas_aviso(decl, linea, hoy),
                              cierre="Desde hoy corre la actualización y los recargos. Paga mientras la línea "
                                     "siga vigente; si se vence, le pediré al contador una nueva.",
                              enlace=url_declaracion(decl))
                _enviar_a_direccion(decl, aviso, linea=linea)
                conteo['recargos'] += 1
            elif linea.vigencia == hoy and _marcar_aviso(decl, f'{linea.pk}:ultimo'):
                aviso = Aviso(titulo=f"Hoy es el último día para pagar los impuestos de {decl.periodo_texto}",
                              categoria='Contabilidad', urgente=True, lineas=_lineas_aviso(decl, linea, hoy),
                              cierre="Mañana el banco ya no acepta esta línea. Cuando la pagues, toca «Ya la pagué».",
                              enlace=url_declaracion(decl))
                _enviar_a_direccion(decl, aviso, linea=linea)
                conteo['recordatorios'] += 1
            continue
        recibida = timezone.localdate(linea.created_at)
        if dias == DIA_ULTIMO_AVISO:
            marca = f'{linea.pk}:d{dias}'
        elif dias > DIA_ULTIMO_AVISO and (hoy - recibida).days >= DIAS_SEGUIMIENTO:
            marca = f'{linea.pk}:seguimiento'
        else:
            continue
        if _marcar_aviso(decl, marca):
            aviso = Aviso(titulo=f"Recordatorio: impuestos de {decl.periodo_texto} vencen {_cuando(dias)}",
                          categoria='Contabilidad', urgente=dias <= 2, lineas=_lineas_aviso(decl, linea, hoy),
                          cierre="Cuando la pagues, toca «Ya la pagué».", enlace=url_declaracion(decl))
            _enviar_a_direccion(decl, aviso, linea=linea)
            conteo['recordatorios'] += 1
    return conteo


def solicitar_linea_nueva(linea) -> bool:
    """La línea se venció sin pago: pendiente URGENTE a Dirección y correo (y WhatsApp) al contador
    para que genere una nueva. Una sola vez por línea. Devuelve si el correo salió."""
    decl = linea.declaracion
    if linea.nueva_solicitada_en:
        return False
    linea.nueva_solicitada_en = timezone.now()
    linea.save(update_fields=['nueva_solicitada_en', 'updated_at'])
    _resolver_pendientes(decl)
    _pendiente(decl, titulo=f"Se venció la línea de impuestos de {decl.periodo_texto} sin pagar",
               detalle=f"Línea {linea.linea_legible} por {dinero(linea.importe)}, vigente hasta "
                       f"{linea.vigencia:%d/%m/%Y}.\nSe pidió al contador una línea nueva con actualización y "
                       "recargos; llegará por correo y te aviso.",
               clave=f'impuesto:{decl.pk}:vencida:{linea.pk}')
    enviado = _correo_contador_linea_nueva(decl, linea)
    try:
        from comunicacion.formato_wa import Aviso
        from comunicacion.services_pendientes import _enviar_aviso
        aviso = Aviso(titulo=f"Línea de captura vencida: {decl.periodo_texto}", categoria='Contabilidad',
                      lineas=[f"Línea {linea.linea_legible} por {dinero(linea.importe)}",
                              f"Vigente hasta {linea.vigencia:%d/%m/%Y}, no se pagó"],
                      cierre="Por favor genera una línea nueva y mándala a impuestos@quintakooxtanil.com.")
        for telefono in _telefonos('CONTADOR'):
            _enviar_aviso(telefono, aviso, clave=f'impuesto:{decl.pk}:linea_nueva:{linea.pk}:{telefono}')
    except Exception:
        logger.exception("Impuestos: no se pudo avisar al contador por WhatsApp")
    return enviado


def _correo_contador_linea_nueva(decl, linea) -> bool:
    from django.core.mail import EmailMessage

    from comunicacion.services import reservar_comunicacion
    from facturacion.models import ConfiguracionContador
    contador = ConfiguracionContador.get_activo()
    if not contador or not contador.email:
        return False
    asunto = f"Línea de captura nueva: impuestos de {decl.periodo_texto}"
    comm = reservar_comunicacion(canal='EMAIL', tipo='OTRO', trigger='CRON', destinatario=contador.email,
                                 asunto=asunto, estado='PENDIENTE',
                                 clave_idempotencia=f'impuesto:{decl.pk}:linea_nueva:{linea.pk}:email')
    if comm is None:
        return False
    cuerpo = (
        f"Hola {contador.nombre}:\n\n"
        f"La línea de captura de la declaración de {decl.periodo_texto} "
        f"(operación {decl.numero_operacion or 's/n'}) se venció el {linea.vigencia:%d/%m/%Y} sin pagarse:\n\n"
        f"  Línea: {linea.linea_legible}\n  Importe: {dinero(linea.importe)}\n\n"
        "¿Nos ayudas con una línea nueva, con la actualización y los recargos al día? "
        "Mándala a impuestos@quintakooxtanil.com y el ERP la registra sola.\n\n"
        "Gracias. Quinta Ko'ox Tanil."
    )
    try:
        EmailMessage(asunto, cuerpo, settings.ERP_EMAIL_REMITENTE_NOTIFICACIONES, [contador.email]).send()
        comm.estado, comm.fecha_envio = 'ENVIADO', timezone.now()
    except Exception as e:
        logger.exception("Impuestos: no se pudo pedir la línea nueva al contador")
        comm.estado, comm.error = 'FALLIDO', str(e)[:1000]
    comm.save()
    return comm.estado == 'ENVIADO'


# ─── Pago ──────────────────────────────────────────────────────────────────

class PagoRechazado(Exception):
    pass


def _cuenta_pagadora():
    unidad = UnidadNegocio.objects.filter(clave='QUINTA').first()
    return CuentaBancaria.pagadora(unidad.pk) if unidad else None


def registrar_pago(decl, *, fecha=None, cuenta_bancaria=None, usuario=None, quien='', movimiento=None,
                   comprobante=None) -> DeclaracionImpuesto:
    """Marca pagada la línea vigente (o la vencida, si el banco la aceptó) y asienta la póliza. Idempotente:
    una declaración ya pagada se devuelve tal cual. `movimiento` = renglón del estado de cuenta."""
    from .services_reglas_banco import _vincular, usuario_sistema
    with transaction.atomic():
        decl = DeclaracionImpuesto.objects.select_for_update().get(pk=decl.pk)
        if decl.estado == 'PAGADA':
            return decl
        if decl.estado not in DeclaracionImpuesto.ABIERTAS:
            raise PagoRechazado(f"La declaración está {decl.get_estado_display().lower()}: no se registra pago.")
        linea = decl.lineas.filter(estado__in=('VIGENTE', 'VENCIDA')).order_by('-created_at').first()
        if linea is None:
            raise PagoRechazado("La declaración no tiene línea de captura.")
        incongruentes = incongruencias(decl, linea)
        if incongruentes:
            raise PagoRechazado(' '.join(incongruentes) + " Regrésala a revisión y corrígela antes de registrar "
                                "el pago.")
        if movimiento is not None:
            cuenta_bancaria = movimiento.estado_cuenta.cuenta_bancaria
            fecha = movimiento.fecha
        cuenta_bancaria = cuenta_bancaria or _cuenta_pagadora()
        if cuenta_bancaria is None or not cuenta_bancaria.cuenta_contable_id:
            raise PagoRechazado("No hay una cuenta bancaria de pago con cuenta contable.")
        fecha = fecha or timezone.localdate()
        usuario_poliza = usuario if getattr(usuario, 'pk', None) else usuario_sistema()
        poliza, problemas = _crear_poliza_pago(decl, linea, fecha, cuenta_bancaria, usuario_poliza)
        linea.estado = 'PAGADA'
        linea.save(update_fields=['estado', 'updated_at'])
        decl.lineas.filter(estado='VIGENTE').exclude(pk=linea.pk).update(estado='SUSTITUIDA', updated_at=timezone.now())
        decl.estado, decl.fecha_pago, decl.importe_pagado = 'PAGADA', fecha, linea.importe
        decl.cuenta_bancaria, decl.poliza_pago = cuenta_bancaria, poliza
        decl.pago_registrado_por = (quien or getattr(usuario, 'get_username', lambda: '')() or 'Sistema')[:120]
        decl.updated_by = usuario if getattr(usuario, 'pk', None) else None
        if comprobante is not None:
            decl.comprobante_pago.save(f"QKT_PagoSAT_{decl.ejercicio}-{decl.mes:02d}.pdf", comprobante, save=False)
        decl.save()
        if movimiento is not None and poliza.estado == 'APLICADA':
            _vincular(movimiento, poliza, cuenta_bancaria.cuenta_contable)
    _resolver_pendientes(decl)
    if problemas:
        _pendiente(decl, titulo=f"Revisar la póliza del pago de impuestos de {decl.periodo_texto}",
                   detalle='\n'.join(problemas + ["La póliza quedó en borrador."]),
                   clave=f'impuesto:{decl.pk}:poliza', rol='DIRECCION')
    return decl


def corregir_importe_pagado(decl, usuario) -> str:
    """Corrige una declaración pagada cuyo importe quedó distinto al del código de barras del acuse: cancela
    la póliza (no la borra) y la reemite por el importe correcto, con la misma fecha y cuenta."""
    with transaction.atomic():
        decl = DeclaracionImpuesto.objects.select_for_update().get(pk=decl.pk)
        linea = decl.lineas.filter(estado='PAGADA').order_by('-created_at').first()
        if decl.estado != 'PAGADA' or linea is None:
            raise PagoRechazado("Solo se corrige una declaración pagada con su línea de captura.")
        correcto = importe_codigo_barras(decl, linea)
        if correcto is None:
            raise PagoRechazado("No hay código de barras leído de esa línea para saber el importe correcto.")
        if correcto == linea.importe == decl.importe_pagado:
            raise PagoRechazado(f"El importe pagado ya es el del código de barras ({dinero(correcto)}).")
        suma = sum((c.a_pagar for c in decl.conceptos.all()), CERO)
        if suma != correcto:
            raise PagoRechazado(f"Los conceptos suman {dinero(suma)} y el código de barras dice {dinero(correcto)}.")
        anterior, importe_anterior = decl.poliza_pago, decl.importe_pagado
        if anterior is not None and anterior.estado != 'CANCELADA':
            if anterior.movimientos.filter(movimientos_banco_emparejados__isnull=False).exists():
                raise PagoRechazado("La póliza ya está ligada al estado de cuenta: desliga primero ese renglón.")
            if SaldoApertura.objects.filter(cuenta_bancaria=decl.cuenta_bancaria, aplicado=True,
                                            fecha_corte__gte=anterior.fecha).exists():
                raise PagoRechazado("La póliza es de un periodo ya cerrado.")
            anterior.cancelar(usuario, f"Importe equivocado ({dinero(importe_anterior)}); el acuse dice "
                                       f"{dinero(correcto)}. Se reemite.")
        linea.importe = correcto
        linea.save(update_fields=['importe', 'updated_at'])
        poliza, problemas = _crear_poliza_pago(decl, linea, decl.fecha_pago, decl.cuenta_bancaria, usuario)
        decl.importe_a_pagar = decl.importe_pagado = correcto
        decl.poliza_pago, decl.updated_by = poliza, usuario
        decl.save(update_fields=['importe_a_pagar', 'importe_pagado', 'poliza_pago', 'updated_by', 'updated_at'])
    if problemas:
        _pendiente(decl, titulo=f"Revisar la póliza del pago de impuestos de {decl.periodo_texto}",
                   detalle='\n'.join(problemas + ["La póliza quedó en borrador."]),
                   clave=f'impuesto:{decl.pk}:poliza:{poliza.pk}')
    return (f"{_periodo(decl)}: importe pagado corregido de {dinero(importe_anterior)} a {dinero(correcto)}; "
            f"póliza E-{poliza.folio} en lugar de la E-{anterior.folio if anterior else 's/n'}.")


def diferencias_comprobante(comprobante, *, linea, importe, fecha=None, cuenta_bancaria=None) -> dict:
    """Lo que el comprobante de BBVA dice distinto de lo registrado, por campo. Vacío = coincide."""
    from .services_reglas_banco import _patrones_de_cuenta
    diferencias = {}
    if comprobante.linea != linea.linea:
        diferencias['linea'] = f"El comprobante es de otra línea de captura ({comprobante.linea})."
    if comprobante.importe != importe:
        diferencias['importe'] = f"El comprobante dice {dinero(comprobante.importe)} y aquí {dinero(importe)}."
    if fecha and comprobante.fecha and comprobante.fecha != fecha:
        diferencias['fecha'] = f"El comprobante dice que se pagó el {comprobante.fecha:%d/%m/%Y} y aquí {fecha:%d/%m/%Y}."
    numeros = _patrones_de_cuenta(cuenta_bancaria) if cuenta_bancaria else []
    if comprobante.cuenta and numeros and comprobante.cuenta not in numeros:
        diferencias['cuenta_bancaria'] = (f"El comprobante dice que salió de la cuenta terminada en "
                                          f"{comprobante.cuenta[-4:]}, no de {cuenta_bancaria.nombre}.")
    return diferencias


def _crear_poliza_pago(decl, linea, fecha, cuenta_bancaria, usuario):
    """Póliza E del pago. Devuelve (póliza, problemas); con problemas queda en BORRADOR."""
    problemas = []
    renglones = []  # (cuenta, debe, concepto)
    declarado = accesorios = CERO
    for c in decl.conceptos.filter(a_pagar__gt=0):
        operacion = OPERACION_POR_IMPUESTO[c.impuesto]
        cuenta = ConfiguracionContable.obtener_cuenta(operacion)
        declarado += c.a_pagar
        if cuenta is None:
            problemas.append(f"Falta configurar la cuenta de {operacion} ({c.get_impuesto_display()}).")
            continue
        # «A cargo: 42 / Recargos: 1 / Cantidad a pagar: 43»: lo que excede al impuesto son accesorios.
        impuesto = min(c.a_cargo, c.a_pagar) if c.a_cargo > 0 else c.a_pagar
        accesorios += c.a_pagar - impuesto
        renglones.append((cuenta, impuesto, f"{c.get_impuesto_display()} {decl.periodo_texto}"))
    if declarado == CERO:
        problemas.append("La declaración no tiene conceptos con cantidad a pagar.")
    extra = linea.importe - declarado
    if extra >= 0 and declarado > 0:
        accesorios += extra
    if accesorios > 0:
        cuenta = ConfiguracionContable.obtener_cuenta(OPERACION_RECARGOS)
        if cuenta is None:
            problemas.append(f"Falta configurar la cuenta de {OPERACION_RECARGOS} (actualización y recargos).")
        else:
            renglones.append((cuenta, accesorios, f"Actualización y recargos {decl.periodo_texto}"))
    if extra < 0:
        problemas.append(f"La línea ({dinero(linea.importe)}) es menor que lo declarado ({dinero(declarado)}).")
    unidad = cuenta_bancaria.unidad_negocio or UnidadNegocio.objects.filter(clave='QUINTA').first()
    poliza = Poliza.objects.create(
        tipo='E', folio=Poliza.siguiente_folio('E', fecha), fecha=fecha,
        concepto=f"Pago de impuestos {decl.periodo_texto} · línea {linea.linea_legible}"[:500],
        unidad_negocio=unidad, estado='BORRADOR', origen='IMPUESTOS',
        content_type=ContentType.objects.get_for_model(DeclaracionImpuesto), object_id=decl.pk,
        created_by=usuario)
    for cuenta, importe, concepto in renglones:
        MovimientoContable.objects.create(poliza=poliza, cuenta=cuenta, debe=importe, haber=CERO,
                                          concepto=concepto[:300], referencia=linea.linea)
    MovimientoContable.objects.create(poliza=poliza, cuenta=cuenta_bancaria.cuenta_contable, debe=CERO,
                                      haber=linea.importe, concepto=f"Pago SAT {decl.periodo_texto}"[:300],
                                      referencia=linea.linea)
    if not problemas and poliza.esta_cuadrada:
        poliza.aplicar(usuario)
    elif not problemas:
        problemas.append("La póliza no cuadra.")
    return poliza, problemas


# ─── Botón «Ya la pagué» y comprobante por WhatsApp ────────────────────────

def es_boton(texto: str) -> bool:
    return bool(RE_BOTON.match((texto or '').strip()))


def atender_boton(telefono: str, texto: str) -> Optional[str]:
    """`imp:<id>:ok` solo desde el teléfono activo de Dirección; otro número se descarta sin contestar."""
    from comercial.services_ordenes_wa import direccion_activa
    coincide = RE_BOTON.match((texto or '').strip())
    if not coincide or not direccion_activa(telefono):
        return None
    decl = DeclaracionImpuesto.objects.filter(pk=int(coincide.group(1))).first()
    if decl is None:
        return None
    if decl.estado == 'PAGADA':
        return f"La declaración de {decl.periodo_texto} ya estaba registrada como pagada."
    try:
        decl = registrar_pago(decl, quien=f"WhatsApp de Dirección ({telefono[-4:]})")
    except PagoRechazado as e:
        return f"No pude registrar el pago: {e}"
    return (f"Listo: impuestos de {decl.periodo_texto} pagados por {dinero(decl.importe_pagado)}. "
            "Si tienes el comprobante de BBVA, mándamelo aquí como PDF o foto.")


def recibir_comprobante(telefono: str, media_id: str, pie: str = ''):
    """Dirección manda el comprobante del pago. `(atendido, respuesta)`: atendido es False si el archivo
    no es de este flujo (no menciona SAT/impuesto y no hay un pago reciente sin comprobante)."""
    from comercial.services_ordenes_wa import direccion_activa
    from comunicacion.services import descargar_media_wa
    if not direccion_activa(telefono):
        return False, None
    candidatas = DeclaracionImpuesto.objects.filter(estado='PAGADA', comprobante_pago='',
                                                    fecha_pago__gte=timezone.localdate() - timedelta(days=7))
    if not candidatas.exists():
        return False, None
    reciente = candidatas.filter(updated_at__gte=timezone.now() - timedelta(hours=48))
    if not RE_PIE_COMPROBANTE.search(pie or '') and not reciente.exists():
        return False, None
    decl = (reciente or candidatas).order_by('-fecha_pago', '-updated_at').first()
    try:
        contenido, _, extension = descargar_media_wa(media_id)
    except ValueError as e:
        return True, str(e)
    comprobante = leer_comprobante(contenido)
    if comprobante is not None:
        decl = candidatas.filter(lineas__linea=comprobante.linea, lineas__estado='PAGADA').first()
        if decl is None:
            return True, (f"Ese comprobante es de la línea {comprobante.linea} por {dinero(comprobante.importe)} y no "
                          "encontré un pago reciente de esa línea sin comprobante. No lo guardé.")
    decl.comprobante_pago.save(f"QKT_PagoSAT_{decl.ejercicio}-{decl.mes:02d}{extension}", ContentFile(contenido),
                               save=True)
    guardado = f"Guardé el comprobante del pago de impuestos de {decl.periodo_texto}."
    if comprobante is None:
        return True, f"{guardado} No pude leer su importe: revisa que diga {dinero(decl.importe_pagado)}."
    diferencias = diferencias_comprobante(
        comprobante, linea=decl.lineas.get(linea=comprobante.linea), importe=decl.importe_pagado,
        fecha=decl.fecha_pago, cuenta_bancaria=decl.cuenta_bancaria)
    if not diferencias:
        return True, f"{guardado} Coincide con lo registrado: {dinero(comprobante.importe)}."
    detalle = ' '.join(diferencias.values())
    _pendiente(decl, titulo=f"El comprobante de impuestos de {decl.periodo_texto} no coincide con el pago",
               detalle=detalle, clave=f'impuesto:{decl.pk}:comprobante')
    return True, f"{guardado} Ojo, no coincide con lo registrado: {detalle}"


# ─── Pago detectado en el estado de cuenta ─────────────────────────────────

def asentar_pagos_desde_estado(estado_cuenta, usuario=None) -> int:
    """Un cargo del banco por el importe exacto de una línea vigente (o recién vencida), con texto del
    SAT en el concepto, dentro de su ventana: registra el pago y liga el renglón. Solo con una candidata.
    Corre antes de las reglas, así el cargo no cae en «Gastos – Impuestos»."""
    lineas = list(LineaCaptura.objects.filter(
        estado__in=('VIGENTE', 'VENCIDA'), declaracion__estado__in=DeclaracionImpuesto.ABIERTAS,
    ).select_related('declaracion'))
    if not lineas:
        return 0
    registrados = 0
    for mov in estado_cuenta.movimientos.filter(movimiento_contable__isnull=True, cargo__gt=0).order_by('fecha', 'id'):
        texto = normalizar_texto_banco(f"{mov.descripcion or ''} {mov.referencia or ''}")
        candidatas = []
        for linea in lineas:
            decl = linea.declaracion
            desde = decl.fecha_presentacion.date() if decl.fecha_presentacion else (decl.vencimiento or mov.fecha) - timedelta(days=30)
            hasta = (linea.vigencia or decl.vencimiento or mov.fecha) + timedelta(days=DIAS_TRAS_VIGENCIA)
            con_linea = linea.linea in texto.replace(' ', '')
            if mov.cargo == linea.importe and desde <= mov.fecha <= hasta and (con_linea or RE_TEXTO_SAT.search(texto)):
                candidatas.append(linea)
        if len(candidatas) != 1:
            continue
        try:
            registrar_pago(candidatas[0].declaracion, movimiento=mov, usuario=usuario,
                           quien='Estado de cuenta')
        except PagoRechazado as e:
            logger.warning("Impuestos: no se registró el pago del movimiento %s: %s", mov.pk, e)
            continue
        lineas.remove(candidatas[0])
        registrados += 1
    return registrados


def procesar_pdf_seguro(contenido: bytes, **kwargs) -> Resultado:
    """`registrar_documento` que convierte la lectura no disponible en un resultado sin declaración."""
    try:
        return registrar_documento(contenido, **kwargs)
    except LecturaNoDisponible as e:
        return Resultado(None, False, str(e))
