"""
Cierre mensual para el contador
===============================
Arma un solo PDF con el estado de cuenta, los movimientos contables, la conciliación, las facturas de
ingreso, la propuesta de resultado, el ISR e IVA y las notas, y se lo manda al contador por correo y WhatsApp. Solo lee los
libros: no asienta ni corrige nada. Cada cifra sale del mismo servicio que alimenta su reporte.

El contador lleva su contabilidad aparte; la meta es que los dos resultados sean iguales. Por eso el PDF
trae una hoja para que anote sus cifras, y el cierre del mes siguiente muestra la comparación.
"""
import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from . import services_cierre_wa
from .models import (
    CfdiSAT,
    CierreMensual,
    ConciliacionBancaria,
    ConfiguracionContable,
    CuentaBancaria,
    DeclaracionImpuesto,
    EstadoCuentaBancario,
    MovimientoContable,
    Poliza,
)
from .models_impuestos import MESES

logger = logging.getLogger(__name__)

CERO = Decimal('0.00')
PLANTILLA = 'contabilidad/pdf_cierre_mensual.html'
ESTADOS_LISTOS = ('PROCESADO', 'CONCILIADO')


class CierreRechazado(Exception):
    """El cierre no se puede enviar todavía; el mensaje dice qué falta."""


@dataclass(frozen=True)
class Punto:
    """Un renglón de la revisión previa: `bloquea` impide enviar; lo demás se informa en las notas del PDF."""
    tono: str
    texto: str
    bloquea: bool = False


def mes_anterior(hoy=None):
    ultimo = (hoy or timezone.localdate()).replace(day=1) - timedelta(days=1)
    return ultimo.year, ultimo.month


def _rango(anio, mes):
    from reportes.services.impuestos import rango_del_mes
    return rango_del_mes(anio, mes)


def folio(poliza) -> str:
    return f"{poliza.tipo}-{poliza.folio:04d}"


# ─── Estado de cuenta y conciliación ───────────────────────────────────────

def cuentas_del_mes(anio, mes):
    """[(cuenta, estado de cuenta o None)] de cada cuenta que operaba en el mes o que tiene estado de ese mes."""
    estados = {e.cuenta_bancaria_id: e for e in EstadoCuentaBancario.objects.filter(
        periodo_anio=anio, periodo_mes=mes).select_related('cuenta_bancaria', 'conciliacion')}
    return [(c, estados.get(c.pk)) for c in CuentaBancaria.objects.order_by('nombre')
            if c.pk in estados or (c.activa and c.operaba_en(anio, mes))]


def _conciliacion(estado):
    """Conciliación recalculada con los libros de hoy y sus partidas pendientes. Si no se puede recalcular, la
    guardada, sin detalle."""
    from .services_estados_cuenta import analizar_conciliacion
    try:
        a = analizar_conciliacion(estado)
    except ValueError:
        return {'datos': estado.conciliacion, 'banco': [], 'libros': []}
    datos = ConciliacionBancaria(cuenta_bancaria=estado.cuenta_bancaria, mes=estado.periodo_mes,
                                 anio=estado.periodo_anio, **{k: a[k] for k in (
                                     'saldo_segun_banco', 'saldo_segun_libros', 'diferencia_arrastrada',
                                     'cargos_banco_no_registrados', 'abonos_banco_no_registrados',
                                     'cargos_empresa_no_cobrados', 'abonos_empresa_no_abonados')})
    datos.calcular_diferencia()
    return {'datos': datos, 'banco': list(a['detalle_banco_sin_asiento']),
            'libros': list(a['detalle_libros_sin_banco'].select_related('poliza'))}


def _cuentas(anio, mes):
    bloques = []
    for cuenta, estado in cuentas_del_mes(anio, mes):
        movimientos = list(estado.movimientos.select_related('movimiento_contable__poliza')) if estado else []
        for m in movimientos:
            m.folio_poliza = folio(m.movimiento_contable.poliza) if m.movimiento_contable_id else ''
        listo = estado is not None and estado.estado in ESTADOS_LISTOS
        bloques.append({
            'cuenta': cuenta, 'estado': estado, 'movimientos': movimientos,
            'terminacion': (cuenta.numero_cuenta or '')[-4:],
            'cargos': sum((m.cargo for m in movimientos), CERO),
            'abonos': sum((m.abono for m in movimientos), CERO),
            'sin_poliza': sum(1 for m in movimientos if not m.movimiento_contable_id),
            'conciliacion': _conciliacion(estado) if listo else None,
        })
    return bloques


# ─── Facturas de ingreso ───────────────────────────────────────────────────

def _facturas(inicio, fin):
    """Solicitudes de los cobros del mes (una nota de crédito resta) y lo que el SAT dice que se emitió."""
    from core_erp import impuestos
    from facturacion.models import SolicitudFactura

    filas = []
    for s in (SolicitudFactura.objects.filter(fecha_pago__gte=inicio, fecha_pago__lte=fin)
              .exclude(estado='CANCELADA').order_by('fecha_pago', 'id')):
        signo = -1 if s.es_nota_credito else 1
        if s.desglose_cuadra:
            base, iva, ret, ish = s.subtotal, s.iva, s.retencion_isr + s.retencion_iva, s.impuesto_hospedaje
        else:
            base = impuestos.sin_iva(s.monto)
            iva, ret, ish = s.monto - base, CERO, CERO
        filas.append({'solicitud': s, 'folio': f"COT-{s.cotizacion_id:03d}" if s.cotizacion_id else '',
                      'base': base * signo, 'iva': iva * signo, 'ish': ish * signo, 'retenciones': ret * signo,
                      'total': s.monto * signo, 'timbrada': s.estado == 'FACTURADA'})
    emitidos = CfdiSAT.objects.filter(direccion='EMITIDO', tipo_comprobante='I', fecha__gte=inicio, fecha__lte=fin)
    return {
        'filas': filas,
        'totales': {k: sum((f[k] for f in filas), CERO) for k in ('base', 'iva', 'ish', 'retenciones', 'total')},
        'timbradas': sum(1 for f in filas if f['timbrada']),
        'pendientes': sum(1 for f in filas if not f['timbrada']),
        'sat_cantidad': emitidos.count(),
        'sat_total': emitidos.aggregate(t=Sum('total'))['t'] or CERO,
        'sat_sin_solicitud': list(emitidos.filter(resultado='SIN_VINCULAR').order_by('fecha', 'id')),
    }


# ─── Resultado contable ────────────────────────────────────────────────────

SECCIONES = (('Ingresos', 'ingresos', 'total_ingresos'), ('Costo de ventas', 'costos', 'total_costos'),
             ('Gastos de operación', 'gastos', 'total_gastos'),
             ('Otros ingresos', 'otros_ingresos', 'total_otros'))


def _resultado(inicio, fin):
    """Estado de resultados del mes junto al acumulado del año."""
    from reportes.services.contabilidad import EstadoResultadosService

    from .services import BalanzaComprobacionService

    mes = EstadoResultadosService.generar(inicio, fin)
    acumulado = EstadoResultadosService.generar(inicio.replace(month=1), fin)
    secciones = []
    for titulo, lista, total in SECCIONES:
        filas = {f['codigo']: {**f, 'mes': CERO, 'acumulado': f['saldo']} for f in acumulado[lista]}
        for f in mes[lista]:
            filas.setdefault(f['codigo'], {**f, 'acumulado': CERO})['mes'] = f['saldo']
        secciones.append({'titulo': titulo, 'filas': [filas[c] for c in sorted(filas)],
                          'mes': mes[total] or CERO, 'acumulado': acumulado[total] or CERO})
    balanza = BalanzaComprobacionService.generar(inicio, fin)
    raices = [r for r in balanza if r['es_raiz']]
    columnas = ('saldo_inicial_debe', 'saldo_inicial_haber', 'cargos', 'abonos', 'saldo_final_debe',
                'saldo_final_haber')
    anticipos = ConfiguracionContable.obtener_cuenta('ANTICIPO_CLIENTES')
    saldo = CERO
    if anticipos:
        s = MovimientoContable.objects.filter(cuenta=anticipos, poliza__estado='APLICADA', poliza__fecha__lte=fin
                                              ).aggregate(d=Sum('debe'), h=Sum('haber'))
        saldo = (s['h'] or CERO) - (s['d'] or CERO)
    return {
        'secciones': secciones, 'anticipos': saldo,
        'ingresos': (mes['total_ingresos'] or CERO) + mes['total_otros'],
        'egresos': (mes['total_costos'] or CERO) + (mes['total_gastos'] or CERO),
        'utilidad': mes['utilidad_antes_impuestos'] or CERO,
        'utilidad_acumulada': acumulado['utilidad_antes_impuestos'] or CERO,
        'balanza': balanza, 'balanza_totales': {k: sum((r[k] for r in raices), CERO) for k in columnas},
    }


# ─── Lo que dijo el contador el mes pasado ─────────────────────────────────

def _comparar_impuestos(anio, mes):
    """[(concepto, ERP, declarado, diferencia)] del mes contra lo que se declaró en el SAT; vacío sin acuse. Una
    complementaria trae solo lo que faltó pagar, por eso lo pagado se suma."""
    from reportes.services.impuestos import ImpuestosMesService

    declaraciones = list(DeclaracionImpuesto.objects.filter(ejercicio=anio, mes=mes).exclude(
        estado__in=('POR_REVISAR', 'SUSTITUIDA', 'CANCELADA')).prefetch_related('conceptos').order_by('created_at'))
    if not declaraciones:
        return []
    erp = ImpuestosMesService.generar(anio, mes)

    def pagado(impuesto):
        return sum((c.a_pagar for d in declaraciones for c in d.conceptos.all() if c.impuesto == impuesto), CERO)

    favor = sum((c.a_favor for c in declaraciones[-1].conceptos.all() if c.impuesto == 'IVA'), CERO)
    return [(nombre, calculado, declarado, calculado - declarado) for nombre, calculado, declarado in (
        ('ISR RESICO a pagar', erp['isr']['a_pagar'], pagado('ISR_RESICO')),
        ('IVA a cargo', erp['iva']['a_cargo'], pagado('IVA')),
        ('IVA a favor', erp['iva']['a_favor'], favor))]


def _mes_previo(anio, mes):
    a, m = (anio - 1, 12) if mes == 1 else (anio, mes - 1)
    cierre = CierreMensual.objects.filter(anio=a, mes=m).first()
    return {'texto': f"{MESES[m - 1]} {a}",
            'impuestos': _comparar_impuestos(a, m),
            'resultado': cierre.comparacion_resultado() if cierre else [],
            'observaciones': cierre.observaciones_contador if cierre else ''}


# ─── Armado ────────────────────────────────────────────────────────────────

def armar(cierre) -> dict:
    """Todo lo que lleva el PDF, con los libros como están hoy."""
    from reportes.services.impuestos import ImpuestosMesService

    inicio, fin = _rango(cierre.anio, cierre.mes)
    polizas = list(Poliza.objects.filter(estado='APLICADA', fecha__gte=inicio, fecha__lte=fin)
                   .prefetch_related('movimientos__cuenta').order_by('fecha', 'tipo', 'folio'))
    for p in polizas:
        p.referencia, p.renglones = folio(p), list(p.movimientos.all())
        p.debe = sum((m.debe for m in p.renglones), CERO)
        p.haber = sum((m.haber for m in p.renglones), CERO)
    datos = {
        'cierre': cierre, 'titulo': f"Cierre mensual de {cierre.periodo_texto}",
        'fecha_inicio': inicio, 'fecha_fin': fin,
        'cuentas': _cuentas(cierre.anio, cierre.mes),
        'polizas': polizas, 'total_debe': sum((p.debe for p in polizas), CERO),
        'total_haber': sum((p.haber for p in polizas), CERO),
        'facturas': _facturas(inicio, fin),
        'resultado': _resultado(inicio, fin),
        'impuestos': ImpuestosMesService.generar(cierre.anio, cierre.mes),
        'previo': _mes_previo(cierre.anio, cierre.mes),
    }
    datos['puntos'] = _puntos(cierre, datos)
    return datos


def _puntos(cierre, datos) -> list:
    puntos = []
    if datos['fecha_fin'] >= timezone.localdate():
        puntos.append(Punto('error', "El mes todavía no termina.", True))
    if not datos['cuentas']:
        puntos.append(Punto('error', "No hay cuentas bancarias que cerrar en este mes.", True))
    for b in datos['cuentas']:
        cuenta, estado = b['cuenta'].nombre, b['estado']
        if b['conciliacion'] is None:
            motivo = "no ha llegado" if estado is None else "no se ha procesado"
            puntos.append(Punto('error', f"{cuenta}: el estado de cuenta {motivo}.", True))
            continue
        if estado.conciliacion_id is None:
            puntos.append(Punto('error', f"{cuenta}: falta generar la conciliación del mes.", True))
        if b['sin_poliza']:
            puntos.append(Punto('alerta', f"{cuenta}: {b['sin_poliza']} movimiento(s) del banco sin póliza."))
        c = b['conciliacion']['datos']
        if c is not None and not c.cuadra:
            puntos.append(Punto('alerta', f"{cuenta}: la conciliación tiene una diferencia de ${c.diferencia:,.2f}."))
        if c is not None and c.diferencia_arrastrada:
            puntos.append(Punto('info', f"{cuenta}: arrastra ${c.diferencia_arrastrada:,.2f} de meses anteriores."))
    descuadradas = [p.referencia for p in datos['polizas'] if p.debe != p.haber]
    if descuadradas:
        puntos.append(Punto('error', f"Pólizas que no cuadran: {', '.join(descuadradas)}."))
    if datos['facturas']['sat_sin_solicitud']:
        puntos.append(Punto('alerta', f"{len(datos['facturas']['sat_sin_solicitud'])} factura(s) emitida(s) en el SAT "
                                      "sin cobro ligado en el ERP."))
    return puntos + [Punto(a['tono'], a['texto']) for a in datos['impuestos']['avisos']]


def generar_pdf(cierre, *, datos=None, request=None) -> bytes:
    from core_erp.documentos import render_pdf
    return render_pdf(PLANTILLA, datos or armar(cierre), request=request)


def nombre_pdf(cierre) -> str:
    from core_erp.documentos import nombre_archivo
    return nombre_archivo('CierreMensual', f"{cierre.anio}-{cierre.mes:02d}")


def _resumen(datos) -> dict:
    imp, res = datos['impuestos'], datos['resultado']
    return {k: str(v) for k, v in {
        'ingresos': res['ingresos'], 'egresos': res['egresos'], 'resultado': res['utilidad'],
        'isr': imp['isr']['a_pagar'], 'iva_cargo': imp['iva']['a_cargo'], 'iva_favor': imp['iva']['a_favor'],
    }.items()}


# ─── Envío ─────────────────────────────────────────────────────────────────

def enviar(cierre, usuario, *, version_vista) -> str:
    """Manda el PDF al contador y sella lo enviado; devuelve el correo. `version_vista` es la que mostraba la
    pantalla: si ya cambió (doble clic, otra pestaña), no se envía de nuevo."""
    from django.conf import settings
    from django.core.mail import EmailMessage

    from comunicacion.services import reservar_comunicacion
    from comunicacion.services_pendientes import resolver_de_objeto
    from core_erp.documentos import EMAIL
    from facturacion.models import ConfiguracionContador

    contador = ConfiguracionContador.get_activo()
    if contador is None or not contador.email:
        raise CierreRechazado("No hay correo del contador: captúralo en Facturación → Contador.")
    datos = armar(cierre)
    faltan = [p.texto for p in datos['puntos'] if p.bloquea]
    if faltan:
        raise CierreRechazado("Todavía no se puede enviar. " + ' '.join(faltan))
    pdf, nombre = generar_pdf(cierre, datos=datos), nombre_pdf(cierre)

    # Aparta la versión antes de hablar con el correo: el segundo de dos clics ya no la encuentra.
    if not CierreMensual.objects.filter(pk=cierre.pk, version=version_vista).update(version=F('version') + 1):
        raise CierreRechazado("Este cierre ya se envió desde otra ventana. Revisa la fecha de envío.")
    version = version_vista + 1
    asunto = f"Cierre mensual de {cierre.periodo_texto}" + (" (actualizado)" if cierre.estado == 'ENVIADO' else '')
    comm = reservar_comunicacion(canal='EMAIL', tipo='OTRO', trigger='MANUAL' if usuario else 'CRON', destinatario=contador.email,
                                 asunto=asunto, estado='PENDIENTE',
                                 clave_idempotencia=f'cierre:{cierre.pk}:v{version}')
    if comm is None:
        raise CierreRechazado("Este cierre ya se envió desde otra ventana. Revisa la fecha de envío.")
    res, imp = datos['resultado'], datos['impuestos']
    iva = (f"IVA a favor: ${imp['iva']['a_favor']:,.2f}" if imp['iva']['a_favor']
           else f"IVA a cargo: ${imp['iva']['a_cargo']:,.2f}")
    correo = EmailMessage(asunto, (
        f"Hola {contador.nombre}:\n\n"
        f"Te compartimos el cierre de {cierre.periodo_texto} según nuestro sistema: estado de cuenta, movimientos "
        "contables, conciliación, facturas de ingreso, propuesta de resultado, ISR e IVA y notas.\n\n"
        f"Resultado propuesto: ${res['utilidad']:,.2f}\n"
        f"ISR RESICO a pagar: ${imp['isr']['a_pagar']:,.2f}\n{iva}\n\n"
        "Es una propuesta para que la revises, no una declaración. En la última hoja hay una tabla para anotar tus "
        "cifras. Contéstale a Kooxi por WhatsApp, o a este correo, con ellas y con lo que debamos corregir.\n\n"
        "Quinta Ko'ox Tanil"), settings.ERP_EMAIL_REMITENTE_NOTIFICACIONES, [contador.email], reply_to=[EMAIL])
    correo.attach(nombre, pdf, 'application/pdf')
    try:
        correo.send()
    except Exception as e:
        logger.exception("Cierre %s: no se pudo enviar al contador", cierre.pk)
        comm.estado, comm.error = 'FALLIDO', str(e)[:1000]
        comm.save()
        raise CierreRechazado("El correo no salió. Intenta de nuevo en unos minutos.") from e
    comm.estado, comm.fecha_envio = 'ENVIADO', timezone.now()
    comm.save()
    with transaction.atomic():
        cierre = CierreMensual.objects.select_for_update().get(pk=cierre.pk)
        cierre.estado, cierre.enviado_en, cierre.enviado_a = 'ENVIADO', comm.fecha_envio, contador.email
        cierre.enviado_por = cierre.updated_by = usuario
        cierre.resumen = _resumen(datos)
        cierre.whatsapp = cierre.respuesta = ''
        try:
            cierre.archivo.save(nombre, ContentFile(pdf), save=False)
        except Exception:  # el correo ya salió: sin la copia, el cierre igual queda como enviado
            logger.exception("Cierre %s: enviado, pero no se guardó la copia del PDF", cierre.pk)
        cierre.save()
    resolver_de_objeto(cierre, usuario)
    services_cierre_wa.mandar(cierre)
    return contador.email


# ─── Envío automático ──────────────────────────────────────────────────────

def procesar(hoy=None):
    """A diario: en cuanto están procesados los estados de cuenta del mes anterior, arma el cierre y lo manda al
    contador. Una vez por mes; si no pudo, lo intenta al día siguiente y le deja a Dirección un pendiente con el
    motivo. Lo que no cuadra no lo detiene: va en las notas del PDF. Devuelve el cierre si salió."""
    from comunicacion.services_pendientes import registrar_pendiente

    from .services_estados_cuenta import generar_conciliacion_preliminar

    anio, mes = mes_anterior(hoy)
    cuentas = cuentas_del_mes(anio, mes)
    if not cuentas or any(e is None or e.estado not in ESTADOS_LISTOS for _, e in cuentas):
        return None  # la falta de un estado de cuenta ya la avisa `reprocesar_estados_correo`
    cierre, _ = CierreMensual.objects.get_or_create(anio=anio, mes=mes)
    if cierre.estado == 'ENVIADO':
        return None
    try:
        for cuenta, estado in cuentas:
            if estado.conciliacion_id is None:
                try:
                    generar_conciliacion_preliminar(estado)
                except ValueError as e:
                    raise CierreRechazado(f"{cuenta.nombre}: no se pudo generar la conciliación. {e}") from e
        enviar(cierre, None, version_vista=cierre.version)
    except CierreRechazado as e:
        logger.warning("Cierre %s: no se envió: %s", cierre.pk, e)
        registrar_pendiente(titulo=f"No se pudo enviar al contador el cierre de {cierre.periodo_texto}",
                            rol='DIRECCION', tipo='OTRO', detalle=f"{e}\nSe intenta de nuevo mañana.", objeto=cierre,
                            clave_idempotencia=f'cierre_mensual:{anio}-{mes:02d}')
        return None
    cierre.refresh_from_db()
    return cierre
