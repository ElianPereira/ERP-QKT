"""Conciliación mensual del gasto publicitario contra el banco (Issue #468, fase 2).

Solo LECTURA de contabilidad. Criterio:

* Gasto esperado = suma del mes de `GastoPublicitario` de la plataforma (Meta y Google lo reportan sin IVA).
  Meta factura con IVA 0 % (Meta Platforms Ireland: el informe de facturación trae «VAT Rate: 0%»), así que el
  cargo a la tarjeta es igual al gasto; Google sí lleva IVA (`core_erp.impuestos.con_iva`, aún sin verificar
  con una factura real).
* Cargo bancario = cargos del mes de `MovimientoEstadoCuenta` cuyo concepto
  menciona Meta/Facebook y cuya póliza APLICADA ya pasó por la cuenta de la
  operación `GASTO_PUBLICIDAD` (o una subcuenta). Los cargos de Meta que aún no
  están clasificados no cuentan, pero se reportan en `sin_clasificar`. A los cargos del banco se suman los
  pagos hechos con una tarjeta que no es de la cuenta bancaria del ERP (`registrar_pauta_externa`): pólizas
  APLICADAS cuyo concepto empieza con `PREFIJOS_EXTERNOS[plataforma]` y que cargan la cuenta de publicidad.
* Meta no cobra por día: cobra al llegar a un umbral de gasto o por recarga de
  saldo prepagado, así que el cobro de un mes paga gasto de otro. Por eso la
  diferencia se mide en ACUMULADO (desde el primer mes con gasto; un mes sin
  estado de cuenta se omite de los dos lados) y se tolera el MAYOR entre un
  porcentaje del esperado del mes y un piso en pesos (ambos parámetros; ver
  settings). Solo se concilian meses ya cerrados; gasto y cargos del mes en
  cero, o sin estado de cuenta del mes, no se evalúan.
"""
import calendar
import re
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.db.models import Sum

from comunicacion.services_pendientes import registrar_pendiente
from contabilidad.models import (
    ConfiguracionContable,
    CuentaBancaria,
    EstadoCuentaBancario,
    MovimientoContable,
    MovimientoEstadoCuenta,
    normalizar_texto_banco,
)
from core_erp import impuestos

from ..models import GastoPublicitario

PATRON_META = re.compile(r'\b(FACEBOOK|FACEBK|META)\b')
# «GOOGLE *ADS123», «GOOGLE ADS», «GOOGLEADS»; no atrapa Workspace ni Cloud.
PATRON_GOOGLE = re.compile(r'GOOGLE\s*\*?\s*ADS')
PATRONES = {'META': PATRON_META, 'GOOGLE': PATRON_GOOGLE}
NOMBRES = {'META': 'Meta', 'GOOGLE': 'Google Ads'}
# Meta factura con IVA 0 % (informe de facturación de Meta Platforms Ireland); Google, con IVA.
PLATAFORMAS_CON_IVA = {'META': False, 'GOOGLE': True}
# Concepto de las pólizas de pauta pagada con una tarjeta ajena a la cuenta bancaria del ERP.
PREFIJOS_EXTERNOS = {'META': 'Pauta Meta pagada fuera de BBVA', 'GOOGLE': 'Pauta Google Ads pagada fuera de BBVA'}


def _decimal(valor) -> Decimal:
    return Decimal(str(valor))


def _hay_estados_del_mes(anio: int, mes: int, inicio: date, fin: date) -> bool:
    """Hay movimientos del mes y el estado procesado del mes de **cada** cuenta bancaria activa que ya operaba ese mes. Con dos
    cuentas, si llegó el estado de una y no el de la otra, faltan cargos y evaluar daría diferencias falsas."""
    if not MovimientoEstadoCuenta.objects.filter(fecha__range=(inicio, fin)).exists():
        return False
    con_estado = set(EstadoCuentaBancario.objects.filter(
        periodo_anio=anio, periodo_mes=mes, estado='PROCESADO').values_list('cuenta_bancaria_id', flat=True))
    return all(c.pk in con_estado for c in CuentaBancaria.objects.filter(activa=True) if c.operaba_en(anio, mes))


def cargos_bancarios(anio: int, mes: int, plataforma: str = 'META') -> dict:
    patron = PATRONES[plataforma]
    inicio, fin = date(anio, mes, 1), date(anio, mes, calendar.monthrange(anio, mes)[1])
    config = ConfiguracionContable.objects.filter(operacion='GASTO_PUBLICIDAD', activa=True).select_related('cuenta').first()
    total, cantidad, sin_clasificar = Decimal('0.00'), 0, 0
    movimientos = MovimientoEstadoCuenta.objects.filter(fecha__range=(inicio, fin), cargo__gt=0) \
        .select_related('movimiento_contable__poliza')
    for mov in movimientos:
        if not patron.search(normalizar_texto_banco(mov.descripcion)):
            continue
        poliza = mov.movimiento_contable.poliza if mov.movimiento_contable_id else None
        clasificado = bool(config and poliza and poliza.estado == 'APLICADA' and MovimientoContable.objects.filter(
            poliza=poliza, cuenta__codigo_sat__startswith=config.cuenta.codigo_sat).exists())
        if clasificado:
            total += mov.cargo
            cantidad += 1
        else:
            sin_clasificar += 1
    return {'total': impuestos.centavos(total), 'cantidad': cantidad, 'sin_clasificar': sin_clasificar,
            'hay_movimientos': _hay_estados_del_mes(anio, mes, inicio, fin)}


def pagos_externos(anio: int, mes: int, plataforma: str = 'META') -> Decimal:
    """Pauta del mes pagada con una tarjeta que no es de la cuenta bancaria del ERP: lo que cargan a la cuenta
    de publicidad no deducible (`NO_DEDUCIBLE_VENTA`, 601.05.03: sin CFDI) las pólizas APLICADAS con el concepto
    de `PREFIJOS_EXTERNOS`."""
    config = ConfiguracionContable.objects.filter(operacion='NO_DEDUCIBLE_VENTA', activa=True).select_related('cuenta').first()
    if not config:
        return Decimal('0.00')
    inicio, fin = date(anio, mes, 1), date(anio, mes, calendar.monthrange(anio, mes)[1])
    total = MovimientoContable.objects.filter(
        poliza__estado='APLICADA', poliza__fecha__range=(inicio, fin),
        poliza__concepto__startswith=PREFIJOS_EXTERNOS[plataforma],
        cuenta__codigo_sat__startswith=config.cuenta.codigo_sat,
    ).aggregate(t=Sum('debe'))['t'] or Decimal('0.00')
    return impuestos.centavos(total)


def _mes_esperado_pagado(anio: int, mes: int, plataforma: str) -> dict:
    """Gasto esperado (con IVA si la plataforma lo cobra) y pagado (banco + otra tarjeta) de un mes."""
    filas = GastoPublicitario.objects.filter(fecha__year=anio, fecha__month=mes, campana__plataforma=plataforma)
    gasto = impuestos.centavos(filas.aggregate(t=Sum('monto'))['t'] or 0)
    esperado = impuestos.con_iva(gasto) if PLATAFORMAS_CON_IVA[plataforma] else gasto
    banco = cargos_bancarios(anio, mes, plataforma)
    externos = pagos_externos(anio, mes, plataforma)
    return {'filas': filas, 'gasto': gasto, 'esperado': esperado, 'banco': banco, 'externos': externos,
            'pagado': impuestos.centavos(banco['total'] + externos)}


def _meses(desde: date, anio: int, mes: int):
    a, m = desde.year, desde.month
    while (a, m) <= (anio, mes):
        yield a, m
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)


def acumulado(anio: int, mes: int, plataforma: str = 'META') -> dict:
    """Esperado y pagado sumados desde el primer mes con gasto de la plataforma hasta `mes`. Un mes sin estado de cuenta
    completo se omite de los dos lados (sin sus cargos, contar su gasto daría un faltante falso)."""
    primero = GastoPublicitario.objects.filter(campana__plataforma=plataforma).order_by('fecha').values_list(
        'fecha', flat=True).first()
    esperado = pagado = Decimal('0.00')
    desde, omitidos = None, []
    for a, m in _meses(primero or date(anio, mes, 1), anio, mes):
        datos = _mes_esperado_pagado(a, m, plataforma)
        if not datos['banco']['hay_movimientos']:
            omitidos.append(f'{m:02d}/{a}')
            continue
        desde = desde or date(a, m, 1)
        esperado += datos['esperado']
        pagado += datos['pagado']
    return {'desde': desde, 'esperado': impuestos.centavos(esperado), 'pagado': impuestos.centavos(pagado),
            'omitidos': omitidos}


def conciliar_mes(anio: int, mes: int, tolerancia_pct=None, tolerancia_minima=None, plataforma: str = 'META') -> dict:
    """Concilia la pauta del mes contra el banco **en acumulado**: suma gasto y pagos desde el primer mes con gasto, porque
    Meta cobra por umbral o por recarga de saldo y un cobro de un mes paga gasto de otro. `diferencia` es la acumulada
    (positiva = pagado de más, p. ej. saldo prepagado aún sin gastar); `diferencia_mes` queda solo como dato. Deja
    `estado_conciliacion` en las filas del mes y, fuera de tolerancia, abre un pendiente para DIRECCION (uno por mes)."""
    pct = _decimal(settings.ERP_MARKETING_TOLERANCIA_PCT if tolerancia_pct is None else tolerancia_pct)
    piso = _decimal(settings.ERP_MARKETING_TOLERANCIA_MINIMA if tolerancia_minima is None else tolerancia_minima)
    m = _mes_esperado_pagado(anio, mes, plataforma)
    banco = m['banco']
    resultado = {'anio': anio, 'mes': mes, 'gasto': m['gasto'], 'esperado': m['esperado'], 'banco': banco['total'],
                 'externos': m['externos'], 'sin_clasificar': banco['sin_clasificar'], 'estado': GastoPublicitario.PENDIENTE,
                 'diferencia_mes': impuestos.centavos(m['pagado'] - m['esperado']),
                 'diferencia': impuestos.centavos(m['pagado'] - m['esperado'])}
    if (m['gasto'] == 0 and m['pagado'] == 0) or not banco['hay_movimientos']:
        return resultado
    acum = acumulado(anio, mes, plataforma)
    resultado.update(desde=acum['desde'], esperado_acumulado=acum['esperado'], pagado_acumulado=acum['pagado'],
                     omitidos=acum['omitidos'], diferencia=impuestos.centavos(acum['pagado'] - acum['esperado']))
    tolerancia = max(piso, impuestos.centavos(m['esperado'] * pct))
    cuadra = abs(resultado['diferencia']) <= tolerancia
    resultado['estado'] = GastoPublicitario.CONCILIADO if cuadra else GastoPublicitario.DIFERENCIA
    m['filas'].update(estado_conciliacion=resultado['estado'])
    if not cuadra:
        nombre = NOMBRES[plataforma]
        omitidos = f"\nMeses sin estado de cuenta (fuera de la suma): {', '.join(acum['omitidos'])}" if acum['omitidos'] else ''
        registrar_pendiente(
            titulo=f'Pauta de {nombre} no cuadra con el banco ({mes:02d}/{anio})', rol='DIRECCION', tipo='CRON',
            detalle=(f'Acumulado desde {acum["desde"]:%m/%Y}: gasto{" con IVA" if PLATAFORMAS_CON_IVA[plataforma] else ""} '
                     f'${acum["esperado"]}, pagado ${acum["pagado"]}\n'
                     f'Diferencia acumulada: ${resultado["diferencia"]} (positiva = pagado de más o saldo a favor)\n'
                     f'Del mes: gasto ${m["esperado"]}, banco ${banco["total"]}, otra tarjeta ${m["externos"]}\n'
                     f'Cargos de {nombre} sin clasificar: {banco["sin_clasificar"]}{omitidos}'),
            clave_idempotencia=(f'marketing_conciliacion:{anio}-{mes:02d}' if plataforma == 'META'
                                else f'marketing_conciliacion:{plataforma.lower()}:{anio}-{mes:02d}'))
    return resultado
