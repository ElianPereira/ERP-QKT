"""
Hospedaje: servicio retirado de la venta (Issue #567) cuyas reservaciones ya
hechas se siguen respetando: rango de noches, exclusividad de fechas en ambos
sentidos y mínimo a pagar. El cierre de la venta vive en
`test_retiro_hospedaje.py`.

Ejecutar: python manage.py test comercial.test_hospedaje --verbosity=2
"""
from datetime import date, timedelta
from datetime import time as dt_time
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.disponibilidad import (
    verificar_disponibilidad_fecha,
    verificar_disponibilidad_rango,
)
from comercial.models import Cliente, Cotizacion
from core_erp.horarios import formato_hora_ampm


class FormatoHoraAmPmTest(TestCase):
    def test_mediodia_y_medianoche(self):
        self.assertEqual(formato_hora_ampm(dt_time(14, 0)), '2:00 p.m.')
        self.assertEqual(formato_hora_ampm(dt_time(10, 0)), '10:00 a.m.')
        self.assertEqual(formato_hora_ampm(dt_time(0, 0)), '12:00 a.m.')
        self.assertEqual(formato_hora_ampm(dt_time(12, 0)), '12:00 p.m.')

    def test_sin_hora(self):
        self.assertEqual(formato_hora_ampm(None), '')

    def test_datetime_de_la_base_sale_en_hora_local(self):
        from datetime import datetime
        from datetime import timezone as tz

        # 18:30 UTC son las 12:30 p.m. en Mérida (UTC−6).
        self.assertEqual(formato_hora_ampm(datetime(2026, 10, 9, 18, 30, tzinfo=tz.utc)), '12:30 p.m.')


class CotizacionRangoOcupadoTest(TestCase):
    def setUp(self):
        self.cliente = Cliente.objects.create(nombre='C', tipo_persona='FISICA')

    def test_servicio_de_un_dia_ocupa_un_dia(self):
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='E', tipo_servicio='EVENTO',
            fecha_evento=date(2026, 12, 10),
        )
        self.assertIsNone(cot.noches)
        self.assertEqual(cot.rango_ocupado(), (date(2026, 12, 10), date(2026, 12, 11)))

    def test_hospedaje_ocupa_el_rango_real(self):
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='H', tipo_servicio='HOSPEDAJE',
            fecha_evento=date(2026, 12, 10), fecha_salida=date(2026, 12, 13),
        )
        self.assertEqual(cot.noches, 3)
        self.assertEqual(cot.rango_ocupado(), (date(2026, 12, 10), date(2026, 12, 13)))


class DisponibilidadBidireccionalTest(TestCase):
    """El núcleo del requisito: Hospedaje no convive en fechas con ninguna
    otra línea, y viceversa — en cualquier combinación, incluida una noche
    intermedia de la estancia (no solo el primer/último día)."""

    def setUp(self):
        self.cliente = Cliente.objects.create(nombre='C', tipo_persona='FISICA')

    def _cot(self, tipo, fecha_evento, fecha_salida=None, estado='CONFIRMADA'):
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='X', tipo_servicio=tipo,
            fecha_evento=fecha_evento, fecha_salida=fecha_salida,
        )
        # .update() en vez de .save(): evita que Cotizacion.clean() (que ya
        # usa esta misma validación) rechace el fixture al crear a propósito
        # dos reservas que se traslapan.
        Cotizacion.objects.filter(pk=cot.pk).update(estado=estado)
        cot.refresh_from_db()
        return cot

    def test_hospedaje_vs_evento_confirmado(self):
        self._cot('EVENTO', date(2026, 12, 12))
        disponible, msg = verificar_disponibilidad_rango(date(2026, 12, 10), date(2026, 12, 14))
        self.assertFalse(disponible)
        self.assertIn('evento', msg.lower())

    def test_hospedaje_vs_pasadia_confirmada(self):
        self._cot('PASADIA', date(2026, 12, 12))
        disponible, _ = verificar_disponibilidad_rango(date(2026, 12, 10), date(2026, 12, 14))
        self.assertFalse(disponible)

    def test_hospedaje_vs_arrendamiento_confirmado(self):
        self._cot('ARRENDAMIENTO', date(2026, 12, 12))
        disponible, _ = verificar_disponibilidad_rango(date(2026, 12, 10), date(2026, 12, 14))
        self.assertFalse(disponible)

    def test_hospedaje_vs_otro_hospedaje_en_noche_intermedia(self):
        # La reserva existente cubre 10-15 dic; la nueva pide 13-17 — se
        # traslapan solo a mitad de estancia, no en el día de entrada/salida
        # de ninguna de las dos.
        self._cot('HOSPEDAJE', date(2026, 12, 10), fecha_salida=date(2026, 12, 15))
        disponible, msg = verificar_disponibilidad_rango(date(2026, 12, 13), date(2026, 12, 17))
        self.assertFalse(disponible)
        self.assertIn('Hospedaje', msg)

    def test_hospedaje_no_bloquea_fechas_que_no_se_tocan(self):
        self._cot('HOSPEDAJE', date(2026, 12, 10), fecha_salida=date(2026, 12, 13))
        # Empieza justo el día de checkout de la anterior — no hay traslape.
        disponible, _ = verificar_disponibilidad_rango(date(2026, 12, 13), date(2026, 12, 16))
        self.assertTrue(disponible)

    def test_direccion_inversa_evento_vs_hospedaje_confirmado(self):
        self._cot('HOSPEDAJE', date(2026, 12, 10), fecha_salida=date(2026, 12, 15))
        # Un Evento de un solo día, a mitad de una estancia de Hospedaje ya
        # confirmada, también debe verse bloqueado.
        disponible, msg = verificar_disponibilidad_fecha(date(2026, 12, 12))
        self.assertFalse(disponible)
        self.assertIn('Hospedaje', msg)

    def test_direccion_inversa_pasadia_vs_hospedaje_confirmado(self):
        self._cot('HOSPEDAJE', date(2026, 12, 10), fecha_salida=date(2026, 12, 15))
        disponible, _ = verificar_disponibilidad_fecha(date(2026, 12, 14))
        self.assertFalse(disponible)

    def test_cotizacion_borrador_no_bloquea_ninguna_direccion(self):
        self._cot('HOSPEDAJE', date(2026, 12, 10), fecha_salida=date(2026, 12, 15), estado='BORRADOR')
        disponible_evento, _ = verificar_disponibilidad_fecha(date(2026, 12, 12))
        disponible_hosp, _ = verificar_disponibilidad_rango(date(2026, 12, 12), date(2026, 12, 14))
        self.assertTrue(disponible_evento)
        self.assertTrue(disponible_hosp)

    def test_excluye_la_propia_cotizacion(self):
        cot = self._cot('HOSPEDAJE', date(2026, 12, 10), fecha_salida=date(2026, 12, 15))
        disponible, _ = verificar_disponibilidad_rango(
            date(2026, 12, 10), date(2026, 12, 15), cotizacion_id=cot.pk,
        )
        self.assertTrue(disponible)

    def test_dias_libres_de_evento_no_se_bloquean(self):
        disponible, msg = verificar_disponibilidad_fecha(date(2026, 12, 12))
        self.assertTrue(disponible)
        self.assertIsNone(msg)


class ApiFechasOcupadasTest(TestCase):
    """El calendario público marca solo los días realmente ocupados: la
    fecha fin de cada bloqueo es exclusiva (el día siguiente a un evento y el
    checkout de un hospedaje quedan libres)."""

    def setUp(self):
        cache.clear()
        self.cliente = Cliente.objects.create(nombre='C', tipo_persona='FISICA')
        self.hoy = timezone.localdate()

    def _confirmada(self, tipo, fecha_evento, fecha_salida=None):
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='X', tipo_servicio=tipo,
            fecha_evento=fecha_evento, fecha_salida=fecha_salida,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(estado='CONFIRMADA')

    def test_evento_ocupa_solo_su_dia_y_hospedaje_sus_noches(self):
        evento = self.hoy + timedelta(days=10)
        entrada = self.hoy + timedelta(days=20)
        self._confirmada('EVENTO', evento)
        self._confirmada('HOSPEDAJE', entrada, entrada + timedelta(days=2))

        fechas = self.client.get(reverse('api_fechas_ocupadas')).json()['fechas_ocupadas']

        self.assertEqual(fechas, [
            evento.strftime('%Y-%m-%d'),
            entrada.strftime('%Y-%m-%d'),
            (entrada + timedelta(days=1)).strftime('%Y-%m-%d'),
        ])


class MontoMinimoHospedajeTest(TestCase):
    """DIAS_PAGO_TOTAL['HOSPEDAJE'] = 15, el mismo umbral para todos los servicios."""

    def _crear(self, dias_para_checkin):
        cliente = Cliente.objects.create(nombre='C', tipo_persona='FISICA')
        cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='H', tipo_servicio='HOSPEDAJE',
            fecha_evento=date.today() + timedelta(days=dias_para_checkin),
            fecha_salida=date.today() + timedelta(days=dias_para_checkin + 2),
        )
        from comercial.models import ItemCotizacion
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Habitación', cantidad=2,
            precio_unitario=Decimal('780.00'),
        )
        cot.save()
        cot.refresh_from_db()
        return cot

    def test_a_quince_dias_o_mas_admite_anticipo(self):
        cot = self._crear(15)
        minimo, _ = cot.monto_minimo_pago_detalle()
        self.assertEqual(minimo, cot.precio_final * Decimal('0.50'))

    def test_a_menos_de_quince_dias_exige_el_total(self):
        cot = self._crear(14)
        minimo, motivo = cot.monto_minimo_pago_detalle()
        self.assertEqual(minimo, cot.precio_final)
        self.assertIn('15 días', motivo)
        self.assertIn('tu estancia', motivo)
