"""Calendario de cobro de las ventas confirmadas (`comercial.services_cobranza`).

Ejecutar: python manage.py test comercial.test_cobranza
"""
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, Pago, PlanPago
from comercial.services_cobranza import (
    ABONO,
    CAMBIO_A_15_DIAS,
    LIQUIDACION,
    PARCIALIDAD,
    VENCIDO,
    cotizaciones_por_cobrar,
    fecha_liquidacion,
    recordatorio_del_dia,
)

PRECIO = Decimal('40000.00')
DESPUES_DEL_CAMBIO = timezone.make_aware(datetime.combine(CAMBIO_A_15_DIAS, time(12)))


def _venta(dias_para_evento, tipo='EVENTO', estado='CONFIRMADA'):
    hoy = timezone.localdate()
    cliente = Cliente.objects.create(nombre='Ana Ruiz', email='ana@example.com', telefono='5555550001')
    cot = Cotizacion.objects.create(cliente=cliente, nombre_evento='Boda', tipo_servicio=tipo,
                                    fecha_evento=hoy + timedelta(days=dias_para_evento))
    # Creada después del cambio a 15 días (ver `CAMBIO_A_15_DIAS`).
    Cotizacion.objects.filter(pk=cot.pk).update(precio_final=PRECIO, estado=estado, created_at=DESPUES_DEL_CAMBIO)
    cot.refresh_from_db()
    return cot


def _pagar(cot, monto):
    # bulk_create: sin señales de póliza, factura ni confirmación.
    Pago.objects.bulk_create([Pago(cotizacion=cot, tipo='INGRESO', concepto='VENTA',
                                   monto=Decimal(monto), metodo='EFECTIVO')])


def _dia_con_evento_en(dias, cot):
    """El «hoy» en que al servicio le faltan `dias` días."""
    return cot.fecha_evento - timedelta(days=dias)


class FechaLimiteTest(TestCase):
    def test_quince_dias_antes_para_todos_los_servicios(self):
        for tipo in ('EVENTO', 'PASADIA', 'HOSPEDAJE'):
            cot = _venta(60, tipo=tipo)
            self.assertEqual(fecha_liquidacion(cot), cot.fecha_evento - timedelta(days=15), tipo)

    def test_pasadia_vendida_antes_del_cambio_conserva_sus_siete_dias(self):
        cot = _venta(10, tipo='PASADIA')
        Cotizacion.objects.filter(pk=cot.pk).update(created_at=DESPUES_DEL_CAMBIO - timedelta(days=3))
        cot.refresh_from_db()
        self.assertEqual(fecha_liquidacion(cot), cot.fecha_evento - timedelta(days=7))
        # A 10 días de su pasadía no se le dice que ya venció: su contrato dice 7.
        rec = recordatorio_del_dia(cot, timezone.localdate())
        self.assertEqual(rec.tipo, LIQUIDACION)  # faltan 3 días para su límite (E − 7)


class SinPlanTest(TestCase):
    def setUp(self):
        self.cot = _venta(60)

    def test_avisos_de_abono_a_45_y_30_dias(self):
        for dias in (45, 30):
            rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(dias, self.cot))
            self.assertEqual(rec.tipo, ABONO, dias)
            self.assertEqual(rec.monto, PRECIO)

    def test_otros_dias_antes_del_limite_no_avisan(self):
        for dias in (60, 44, 31, 29, 19):
            self.assertIsNone(recordatorio_del_dia(self.cot, _dia_con_evento_en(dias, self.cot)), dias)

    def test_liquidacion_tres_dias_antes_y_el_dia_limite(self):
        for dias in (18, 15):
            rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(dias, self.cot))
            self.assertEqual(rec.tipo, LIQUIDACION, dias)
            self.assertEqual(rec.fecha_limite, self.cot.fecha_evento - timedelta(days=15))

    def test_vencido_cada_tres_dias_hasta_la_vispera(self):
        avisos = [d for d in range(14, 0, -1)
                  if recordatorio_del_dia(self.cot, _dia_con_evento_en(d, self.cot)) is not None]
        self.assertEqual(avisos, [14, 11, 8, 5, 2])
        rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(14, self.cot))
        self.assertEqual(rec.tipo, VENCIDO)

    def test_el_dia_del_evento_ya_no_avisa(self):
        self.assertIsNone(recordatorio_del_dia(self.cot, self.cot.fecha_evento))

    def test_pide_solo_el_saldo(self):
        _pagar(self.cot, '30000.00')
        rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(15, self.cot))
        self.assertEqual(rec.monto, Decimal('10000.00'))
        self.assertEqual(rec.saldo, Decimal('10000.00'))

    def test_liquidada_no_recibe_nada(self):
        _pagar(self.cot, PRECIO)
        for dias in (45, 30, 18, 15, 14):
            self.assertIsNone(recordatorio_del_dia(self.cot, _dia_con_evento_en(dias, self.cot)), dias)

    def test_si_vuelve_a_tener_saldo_vuelve_al_calendario(self):
        _pagar(self.cot, PRECIO)
        Cotizacion.objects.filter(pk=self.cot.pk).update(precio_final=PRECIO + Decimal('5000.00'))
        self.cot.refresh_from_db()
        rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(14, self.cot))
        self.assertEqual(rec.tipo, VENCIDO)
        self.assertEqual(rec.monto, Decimal('5000.00'))


class ConPlanTest(TestCase):
    def setUp(self):
        self.cot = _venta(120)
        self.hoy = timezone.localdate()
        self.plan = PlanPago.objects.create(cotizacion=self.cot, activo=True)
        for numero, (monto, dias_al_evento) in enumerate(
                [('12000.00', 100), ('14000.00', 60), ('14000.00', 15)], start=1):
            self.plan.parcialidades.create(
                numero=numero, concepto=f'Pago {numero}', monto=Decimal(monto), porcentaje=Decimal('0'),
                fecha_limite=self.cot.fecha_evento - timedelta(days=dias_al_evento))

    def test_avisa_cada_parcialidad_tres_dias_antes_el_dia_y_un_dia_despues(self):
        for dias in (63, 60, 59):
            rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(dias, self.cot))
            self.assertEqual(rec.tipo, PARCIALIDAD, dias)
            self.assertEqual(rec.monto, Decimal('26000.00'))  # 1.º y 2.º pago, sin nada cobrado

    def test_cuenta_lo_cobrado_no_la_casilla_pagada(self):
        _pagar(self.cot, '12000.00')
        rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(60, self.cot))
        self.assertEqual(rec.monto, Decimal('14000.00'))

    def test_al_corriente_no_recibe_aviso_de_parcialidad(self):
        _pagar(self.cot, '26000.00')
        self.assertIsNone(recordatorio_del_dia(self.cot, _dia_con_evento_en(60, self.cot)))

    def test_sin_avisos_de_abono_con_plan(self):
        self.assertIsNone(recordatorio_del_dia(self.cot, _dia_con_evento_en(45, self.cot)))

    def test_la_ultima_parcialidad_la_cubre_la_liquidacion(self):
        rec = recordatorio_del_dia(self.cot, _dia_con_evento_en(15, self.cot))
        self.assertEqual(rec.tipo, LIQUIDACION)
        self.assertEqual(rec.monto, PRECIO)


class QueVentasSeCobranTest(TestCase):
    def test_solo_confirmadas_vigentes_y_no_historicas(self):
        hoy = timezone.localdate()
        confirmada = _venta(30)
        _venta(30, estado='COTIZADA')
        _venta(30, estado='CANCELADA')
        historica = _venta(30)
        Cotizacion.objects.filter(pk=historica.pk).update(es_historica=True)
        pasada = _venta(30)
        Cotizacion.objects.filter(pk=pasada.pk).update(fecha_evento=hoy)
        self.assertEqual(list(cotizaciones_por_cobrar(hoy)), [confirmada])
