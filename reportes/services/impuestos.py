"""
Impuestos del mes: guía para el contador
=========================================
Arma, con lo que ya está en la contabilidad, las cifras que el contador necesita para la declaración
mensual: IVA (trasladado, acreditable, a cargo o a favor), ISR RESICO de persona física (ingresos
cobrados sin IVA, tasa del art. 113-E y retenciones de clientes), retenciones hechas a proveedores, ISH
estatal y el estado de las facturas. Solo lectura: no asienta ni corrige nada.

Fuentes:
- IVA, ISH, ISR retenido e ingresos salen de pólizas APLICADAS fechadas en el mes (sin las de apertura),
  igual que la balanza. Una póliza en borrador no cuenta: se avisa.
- Ingresos para ISR = lo cobrado en el mes (pólizas de cobro de cliente y retenciones del depósito en
  garantía), sin IVA ni ISH, neto de devoluciones. RESICO paga sobre lo cobrado, así que el
  reconocimiento de anticipo a ingreso (que no mueve dinero) no entra.
- Compras y facturas son el detalle de respaldo: el número oficial de IVA acreditable es el de la cuenta,
  que incluye además las comisiones bancarias y de Openpay con su factura.
- Los gastos que se asientan directo desde el banco (suscripciones del extranjero, pauta) no son una Compra:
  se listan aparte para que «sin CFDI: 0» no se lea como que no hubo gastos sin factura.
"""
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict

from django.db.models import Q, Sum

from core_erp import impuestos

CERO = Decimal('0.00')

ORIGENES_COBRO = ('PAGO_CLIENTE', 'DEPOSITO_GARANTIA')
# Pólizas que registran un gasto pagado desde el banco sin pasar por una Compra (regla o captura a mano).
ORIGENES_GASTO_BANCO = ('BANCO', 'MANUAL')


def rango_del_mes(anio: int, mes: int):
    inicio = date(anio, mes, 1)
    fin = (date(anio + (mes == 12), mes % 12 + 1, 1)) - timedelta(days=1)
    return inicio, fin


class ImpuestosMesService:

    @classmethod
    def generar(cls, anio: int, mes: int) -> Dict:
        from contabilidad.models import ConfiguracionContable, MovimientoContable, Poliza

        inicio, fin = rango_del_mes(anio, mes)
        cuenta = ConfiguracionContable.obtener_cuenta
        c_iva_t, c_iva_a = cuenta('IVA_TRASLADADO'), cuenta('IVA_ACREDITABLE')
        c_isr_ret, c_ish, c_anticipo = cuenta('ISR_RETENIDO_CLIENTES'), cuenta('IMPUESTO_HOSPEDAJE'), cuenta('ANTICIPO_CLIENTES')

        def movimientos(desde, hasta):
            return MovimientoContable.objects.filter(
                poliza__estado='APLICADA', poliza__fecha__gte=desde, poliza__fecha__lte=hasta,
            ).exclude(poliza__origen='APERTURA')

        movs = movimientos(inicio, fin)

        def neto(cuenta_obj, acreedora=True, qs=None):
            """Movimiento del mes de una cuenta: haber − debe (acreedora) o debe − haber (deudora)."""
            if not cuenta_obj:
                return CERO
            s = (qs if qs is not None else movs).filter(cuenta=cuenta_obj).aggregate(d=Sum('debe'), h=Sum('haber'))
            d, h = s['d'] or CERO, s['h'] or CERO
            return h - d if acreedora else d - h

        es_ingreso = Q(cuenta__tipo='INGRESO')
        if c_anticipo:
            es_ingreso |= Q(cuenta=c_anticipo)

        # ── Cobros del mes, póliza por póliza ────────────────────────────────
        cobros = []
        for p in Poliza.objects.filter(
            estado='APLICADA', fecha__gte=inicio, fecha__lte=fin, origen__in=ORIGENES_COBRO,
        ).prefetch_related('movimientos__cuenta').order_by('fecha', 'tipo', 'folio'):
            fila = {'poliza': p, 'base': CERO, 'iva': CERO, 'ish': CERO, 'isr_retenido': CERO}
            for m in p.movimientos.all():
                if m.cuenta_id == getattr(c_iva_t, 'pk', None):
                    fila['iva'] += m.haber - m.debe
                elif m.cuenta_id == getattr(c_ish, 'pk', None):
                    fila['ish'] += m.haber - m.debe
                elif m.cuenta_id == getattr(c_isr_ret, 'pk', None):
                    fila['isr_retenido'] += m.debe - m.haber
                elif m.cuenta_id == getattr(c_anticipo, 'pk', None) or m.cuenta.tipo == 'INGRESO':
                    fila['base'] += m.haber - m.debe
            if any(fila[k] for k in ('base', 'iva', 'ish', 'isr_retenido')):
                cobros.append(fila)

        ingresos = sum((f['base'] for f in cobros), CERO)
        isr_retenido = neto(c_isr_ret, acreedora=False)

        # Abonos a ingresos que no son cobros (intereses, sobrantes, pólizas manuales): los ve el contador.
        otros = movs.filter(es_ingreso).exclude(poliza__origen__in=ORIGENES_COBRO).aggregate(
            d=Sum('debe'), h=Sum('haber'))
        otros_ingresos = (otros['h'] or CERO) - (otros['d'] or CERO)

        # ── IVA ──────────────────────────────────────────────────────────────
        iva_trasladado = neto(c_iva_t)
        iva_acreditable = neto(c_iva_a, acreedora=False)
        iva_neto = iva_trasladado - iva_acreditable

        # ── ISR RESICO ───────────────────────────────────────────────────────
        tasa = impuestos.tasa_isr_resico(max(ingresos, CERO))
        isr_causado = impuestos.isr_resico_mensual(ingresos)
        isr_a_pagar = max(isr_causado - isr_retenido, CERO)

        inicio_anio = date(anio, 1, 1)
        acumulado = cls._ingresos_cobrados(movimientos(inicio_anio, fin), es_ingreso)

        # ── Compras (respaldo del acreditable) y retenciones a proveedores ───
        compras = cls._compras(inicio, fin)
        ret_isr_prov = sum((c.ret_isr for c in compras['lista']), CERO)
        ret_iva_prov = sum((c.ret_iva for c in compras['lista']), CERO)

        facturas = cls._facturas(inicio, fin)
        borradores = Poliza.objects.filter(estado='BORRADOR', fecha__gte=inicio, fecha__lte=fin).count()
        ish = neto(c_ish)

        avisos = cls._avisos(
            borradores=borradores, compras=compras, facturas=facturas, otros_ingresos=otros_ingresos,
            ret_isr_prov=ret_isr_prov, ret_iva_prov=ret_iva_prov, ish=ish, acumulado=acumulado,
            iva_neto=iva_neto, faltan=[n for n, c in (('IVA_TRASLADADO', c_iva_t), ('IVA_ACREDITABLE', c_iva_a),
                                                      ('ISR_RETENIDO_CLIENTES', c_isr_ret)) if not c],
        )

        return {
            'anio': anio, 'mes': mes, 'fecha_inicio': inicio, 'fecha_fin': fin,
            'iva': {
                'trasladado': iva_trasladado, 'acreditable': iva_acreditable, 'neto': iva_neto,
                'a_cargo': max(iva_neto, CERO), 'a_favor': max(-iva_neto, CERO),
                'cuenta_trasladado': c_iva_t, 'cuenta_acreditable': c_iva_a,
                'compras_con_cfdi': compras['iva_acreditable'],
            },
            'isr': {
                'ingresos': ingresos, 'tasa': tasa, 'tasa_pct': (tasa * 100).quantize(Decimal('0.01')),
                'causado': isr_causado, 'retenido': isr_retenido, 'a_pagar': isr_a_pagar,
                'acumulado_anio': acumulado, 'limite_anual': impuestos.LIMITE_ANUAL_RESICO,
                'otros_ingresos': otros_ingresos, 'cuenta_retenido': c_isr_ret,
            },
            'retenciones_proveedores': {'isr': ret_isr_prov, 'iva': ret_iva_prov,
                                        'total': ret_isr_prov + ret_iva_prov},
            'ish': {'monto': ish, 'cuenta': c_ish},
            'cobros': cobros,
            'cobros_totales': {k: sum((f[k] for f in cobros), CERO) for k in ('base', 'iva', 'ish', 'isr_retenido')},
            'compras': compras,
            'gastos_banco': cls._gastos_banco(anio, mes, movs),
            'facturas': facturas,
            'borradores': borradores,
            'avisos': avisos,
            'total_federal': max(iva_neto, CERO) + isr_a_pagar + ret_isr_prov + ret_iva_prov,
        }

    @staticmethod
    def _ingresos_cobrados(qs, es_ingreso):
        s = qs.filter(es_ingreso, poliza__origen__in=ORIGENES_COBRO).aggregate(d=Sum('debe'), h=Sum('haber'))
        return (s['h'] or CERO) - (s['d'] or CERO)

    @staticmethod
    def _compras(inicio, fin):
        from comercial.models import Compra

        lista = list(Compra.objects.filter(fecha_emision__gte=inicio, fecha_emision__lte=fin)
                     .select_related('proveedor').order_by('fecha_emision', 'id'))
        con_cfdi = [c for c in lista if c.uuid]
        sin_cfdi = [c for c in lista if not c.uuid]
        for c in lista:
            c.acreditable = c.iva if (c.uuid and c.es_deducible) else CERO
        no_acreditable = [c for c in con_cfdi if not c.es_deducible and c.iva]
        return {
            'lista': lista, 'con_cfdi': len(con_cfdi), 'sin_cfdi': len(sin_cfdi),
            'total_con_cfdi': sum((c.total for c in con_cfdi), CERO),
            'total_sin_cfdi': sum((c.total for c in sin_cfdi), CERO),
            'iva_acreditable': sum((c.acreditable for c in lista), CERO),
            'no_acreditable': len(no_acreditable),
            'iva_no_acreditable': sum((c.iva for c in no_acreditable), CERO),
            'sin_clasificar': sum(1 for c in lista if c.categoria == 'SIN_CLASIFICAR'),
        }

    @staticmethod
    def _gastos_banco(anio, mes, movs):
        """Gastos asentados directo desde el banco, sin Compra ni factura ligada, y lo que falta para que la
        lista esté completa: cargos sin póliza y cuentas sin su estado del mes. Las comisiones bancarias no
        entran: el banco las factura aparte."""
        from contabilidad.models import ConfiguracionContable, CuentaBancaria, MovimientoEstadoCuenta
        from contabilidad.services_cierre import ESTADOS_LISTOS, cuentas_del_mes

        inicio, fin = rango_del_mes(anio, mes)
        bancos = CuentaBancaria.objects.filter(cuenta_contable__isnull=False).values('cuenta_contable')
        lineas = (movs.filter(poliza__origen__in=ORIGENES_GASTO_BANCO, cuenta__tipo__in=('GASTO', 'COSTO'),
                              poliza__movimientos__cuenta__in=bancos)
                  .select_related('poliza', 'cuenta').order_by('poliza__fecha', 'poliza__folio', 'id').distinct())
        comisiones = ConfiguracionContable.obtener_cuenta('GASTO_BANCARIOS')
        if comisiones:
            lineas = lineas.exclude(cuenta=comisiones)
        lista = list(lineas)
        for m in lista:
            m.importe = m.debe - m.haber
        sin_poliza = list(MovimientoEstadoCuenta.objects.filter(
            fecha__gte=inicio, fecha__lte=fin, cargo__gt=0, movimiento_contable__isnull=True,
        ).select_related('estado_cuenta__cuenta_bancaria').order_by('fecha', 'id'))
        return {
            'lista': lista, 'cantidad': len(lista), 'total': sum((m.importe for m in lista), CERO),
            'sin_poliza': sin_poliza, 'total_sin_poliza': sum((m.cargo for m in sin_poliza), CERO),
            'cuentas_sin_estado': [c.nombre for c, estado in cuentas_del_mes(anio, mes)
                                   if estado is None or estado.estado not in ESTADOS_LISTOS],
        }

    @staticmethod
    def _facturas(inicio, fin):
        """Solicitudes de factura de los cobros del mes (por fecha de pago), por estado y tipo."""
        from facturacion.models import SolicitudFactura

        qs = SolicitudFactura.objects.filter(fecha_pago__gte=inicio, fecha_pago__lte=fin).exclude(estado='CANCELADA')
        por_estado = {e: {'nombre': n, 'cantidad': 0, 'monto': CERO} for e, n in SolicitudFactura.ESTADO_CHOICES
                      if e != 'CANCELADA'}
        pendientes = []
        for s in qs.select_related('cotizacion').order_by('fecha_pago', 'id'):
            fila = por_estado[s.estado]
            fila['cantidad'] += 1
            fila['monto'] += -s.monto if s.tipo_comprobante == 'E' else s.monto
            if s.estado != 'FACTURADA':
                pendientes.append(s)
        return {
            'por_estado': list(por_estado.values()),
            'pendientes': pendientes,
            'facturadas': por_estado['FACTURADA']['cantidad'],
            'notas_credito': qs.filter(tipo_comprobante='E').count(),
        }

    @staticmethod
    def _avisos(*, borradores, compras, facturas, otros_ingresos, ret_isr_prov, ret_iva_prov, ish, acumulado,
                iva_neto, faltan):
        avisos = []
        if faltan:
            avisos.append(('error', f"Falta configurar en Contabilidad las operaciones {', '.join(faltan)}: "
                                    "las cifras de ese impuesto salen en cero."))
        if borradores:
            avisos.append(('alerta', f"{borradores} póliza{'s' if borradores != 1 else ''} del mes en borrador: "
                                     "no entran en este reporte hasta aplicarlas."))
        if facturas['pendientes']:
            n = len(facturas['pendientes'])
            avisos.append(('alerta', f"{n} cobro{'s' if n != 1 else ''} del mes sin factura timbrada (la lista va "
                                     "al final). El IVA y el ISR se causan al cobrar, aunque no se haya timbrado."))
        if compras['sin_cfdi']:
            avisos.append(('info', f"{compras['sin_cfdi']} compra{'s' if compras['sin_cfdi'] != 1 else ''} sin CFDI "
                                   f"(${compras['total_sin_cfdi']:,.2f}): su IVA no se acredita."))
        if compras['no_acreditable']:
            avisos.append(('info', f"{compras['no_acreditable']} compra(s) con CFDI marcadas no deducibles "
                                   f"(efectivo arriba de ${impuestos.LIMITE_PAGO_EFECTIVO:,.2f} u otra razón): "
                                   f"${compras['iva_no_acreditable']:,.2f} de IVA no se acredita."))
        if compras['sin_clasificar']:
            avisos.append(('alerta', f"{compras['sin_clasificar']} compra(s) sin clasificar."))
        if ret_isr_prov or ret_iva_prov:
            avisos.append(('alerta', "Hay compras con retenciones (honorarios, arrendamiento o fletes de personas "
                                     "físicas): esas retenciones se enteran al SAT con esta declaración."))
        if otros_ingresos:
            avisos.append(('info', f"${otros_ingresos:,.2f} de otros ingresos asentados en el mes (intereses, "
                                   "sobrantes, pólizas manuales) no entran a la base de RESICO: que el contador "
                                   "decida su tratamiento."))
        if ish:
            avisos.append(('info', "Hay ISH del mes: se declara aparte, ante el estado."))
        if iva_neto < 0:
            avisos.append(('info', "El IVA del mes sale a favor. Este reporte no lleva el saldo a favor de meses "
                                   "anteriores: el contador lo acredita o compensa."))
        if acumulado > impuestos.LIMITE_ANUAL_RESICO * Decimal('0.8'):
            avisos.append(('error' if acumulado > impuestos.LIMITE_ANUAL_RESICO else 'alerta',
                           f"Ingresos cobrados del año: ${acumulado:,.2f}. El límite de RESICO es "
                           f"${impuestos.LIMITE_ANUAL_RESICO:,.2f}."))
        return [{'tono': t, 'texto': x} for t, x in avisos]
