"""
Calendario de cobro de una venta confirmada: qué recordarle al cliente hoy.

Regla (decisión del propietario, 2026-12-16): toda fecha apartada se liquida a
más tardar `Cotizacion.DIAS_PAGO_TOTAL` días antes del servicio (15 para todos),
con plan de pagos o sin él. Todo se mide contra el **saldo real**
(`saldo_pendiente()`), nunca contra `ParcialidadPago.pagada`, que se marca a
mano: con saldo en cero no hay nada que recordar, y si después se agrega un
servicio y el saldo vuelve a subir, la venta regresa sola al calendario.

Días contados desde el día del servicio (E) y la fecha límite (L = E − 15):

- Sin plan: «puedes abonar» en E − 45 y E − 30 (si aún faltan más de 3 días para L).
- Con plan: cada parcialidad anterior a L, 3 días antes, el día y 1 día después
  de su fecha límite, solo si lo cobrado no alcanza lo programado hasta esa fecha.
- Liquidación: L − 3, L y, ya vencida, cada 3 días desde L + 1 hasta la víspera.

A lo más un recordatorio por venta al día; la liquidación manda sobre los demás.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

AVISOS_ABONO = (45, 30)          # días antes del servicio, solo sin plan de pagos
DIAS_AVISO_PARCIALIDAD = (3, 0, -1)
DIAS_AVISO_LIQUIDACION = (3, 0)
CADA_DIAS_VENCIDO = 3

ABONO, PARCIALIDAD, LIQUIDACION, VENCIDO = 'ABONO', 'PARCIALIDAD', 'LIQUIDACION', 'VENCIDO'


@dataclass(frozen=True)
class Recordatorio:
    tipo: str
    monto: Decimal        # lo que se le pide ahora
    fecha_limite: date
    saldo: Decimal        # saldo total de la venta


# Hasta el 2026-12-16 Pasadía y Hospedaje se liquidaban 7 días antes y así lo
# imprimía su contrato. Las ventas de antes conservan ese plazo en los
# recordatorios: no se le dice «ya venció» a quien firmó 7 días. Se borra en
# cuanto pase el último de esos servicios.
CAMBIO_A_15_DIAS = date(2026, 12, 17)
DIAS_ANTES_DEL_CAMBIO = {'PASADIA': 7, 'HOSPEDAJE': 7}


def fecha_liquidacion(cotizacion) -> date:
    from .models import Cotizacion
    dias = Cotizacion.DIAS_PAGO_TOTAL.get(cotizacion.tipo_servicio, Cotizacion.DIAS_PAGO_TOTAL['EVENTO'])
    creada = getattr(cotizacion, 'created_at', None)
    if creada and timezone.localdate(creada) < CAMBIO_A_15_DIAS:
        dias = DIAS_ANTES_DEL_CAMBIO.get(cotizacion.tipo_servicio, dias)
    return cotizacion.fecha_evento - timedelta(days=dias)


def cotizaciones_por_cobrar(hoy):
    """Ventas con fecha apartada y servicio por venir: las únicas que se cobran
    con recordatorios (las no confirmadas tienen su propio seguimiento)."""
    from .models import Cotizacion
    return (Cotizacion.objects
            .filter(estado='CONFIRMADA', es_historica=False, fecha_evento__gt=hoy)
            .select_related('cliente', 'plan_pago'))


def _plan_activo(cotizacion):
    # El acceso inverso sin plan lanza RelatedObjectDoesNotExist, que también es AttributeError.
    plan = getattr(cotizacion, 'plan_pago', None)
    return plan if plan is not None and plan.activo else None


def recordatorio_del_dia(cotizacion, hoy) -> Recordatorio | None:
    if not cotizacion.fecha_evento or cotizacion.fecha_evento <= hoy:
        return None
    saldo = cotizacion.saldo_pendiente()
    if saldo <= 0:
        return None

    limite = fecha_liquidacion(cotizacion)
    dias_a_limite = (limite - hoy).days
    if dias_a_limite in DIAS_AVISO_LIQUIDACION:
        return Recordatorio(LIQUIDACION, saldo, limite, saldo)
    if dias_a_limite < 0:
        if (-dias_a_limite - 1) % CADA_DIAS_VENCIDO == 0:
            return Recordatorio(VENCIDO, saldo, limite, saldo)
        return None

    plan = _plan_activo(cotizacion)
    if plan is not None:
        pagado = cotizacion.total_pagado()
        for parcialidad in plan.parcialidades.filter(fecha_limite__lt=limite).order_by('fecha_limite', 'numero'):
            if (parcialidad.fecha_limite - hoy).days not in DIAS_AVISO_PARCIALIDAD:
                continue
            programado = plan.parcialidades.filter(fecha_limite__lte=parcialidad.fecha_limite).aggregate(
                total=Sum('monto'))['total'] or Decimal('0.00')
            faltante = min(programado - pagado, saldo)
            if faltante > 0:
                return Recordatorio(PARCIALIDAD, faltante, parcialidad.fecha_limite, saldo)
        return None

    if (cotizacion.fecha_evento - hoy).days in AVISOS_ABONO and dias_a_limite > max(DIAS_AVISO_LIQUIDACION):
        return Recordatorio(ABONO, saldo, limite, saldo)
    return None
