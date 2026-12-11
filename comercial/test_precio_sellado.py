"""
Precio sellado de una venta confirmada (Rutina Operativa 2026-12-01, R1).

Fuera de Borrador/Cotizada:
1. reguardar la cotización no recotiza la barra con los costos de hoy;
2. la retención de ISR usa el tipo de persona sellado, no el del cliente vivo;
3. si el precio de una venta confirmada cambia a propósito, Dirección recibe un pendiente.

Ejecutar: python manage.py test comercial.test_precio_sellado
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from comercial.models import Cliente, ConstanteSistema, Cotizacion, ItemCotizacion
from comunicacion.models import Pendiente


class PrecioSelladoTest(TestCase):

    def setUp(self):
        enviar = patch('comunicacion.services_pendientes._enviar_aviso')
        enviar.start()
        self.addCleanup(enviar.stop)
        self.cliente = Cliente.objects.create(nombre='Cliente Sello', email='sello@example.com')
        self.cot = Cotizacion.objects.create(
            cliente=self.cliente, tipo_servicio='EVENTO', nombre_evento='Boda',
            fecha_evento=timezone.localdate() + timedelta(days=60),
            num_personas=50, horas_servicio=5, incluye_cerveza=True,
        )
        ItemCotizacion.objects.create(cotizacion=self.cot, descripcion='Renta', cantidad=1,
                                      precio_unitario=Decimal('10000.00'))
        self.cot.refresh_from_db()

    def _barra(self):
        return self.cot.items.get(descripcion__startswith='Servicio de Barra').precio_unitario

    def _confirmar(self):
        Cotizacion.objects.filter(pk=self.cot.pk).update(estado='CONFIRMADA')
        self.cot.refresh_from_db()

    def _subir_costo_hielo(self):
        ConstanteSistema.objects.update_or_create(clave='PRECIO_HIELO_20KG', defaults={'valor': Decimal('900.00')})

    def test_borrador_sigue_a_los_costos_de_hoy(self):
        barra = self._barra()
        self._subir_costo_hielo()
        self.cot.save()
        self.assertGreater(self._barra(), barra)

    def test_confirmada_no_se_recotiza_por_el_costo_del_insumo(self):
        self._confirmar()
        barra, precio = self._barra(), self.cot.precio_final
        self._subir_costo_hielo()
        self.cot.notas_cliente = 'Cambio solo de notas'
        self.cot.save()
        self.cot.refresh_from_db()
        self.assertEqual(self._barra(), barra)
        self.assertEqual(self.cot.precio_final, precio)
        self.assertFalse(Pendiente.objects.exists())

    def test_confirmada_si_se_recotiza_al_cambiar_personas_y_avisa(self):
        self._confirmar()
        precio = self.cot.precio_final
        self.cot.num_personas = 80
        self.cot.save()
        self.cot.refresh_from_db()
        self.assertGreater(self.cot.precio_final, precio)
        pendiente = Pendiente.objects.get()
        self.assertEqual(pendiente.rol, 'DIRECCION')
        self.assertIn(f'COT-{self.cot.pk:03d}', pendiente.titulo)
        self.assertIn(f'${precio:,.2f}', pendiente.detalle)

    def test_concepto_nuevo_en_una_confirmada_avisa_una_vez(self):
        self._confirmar()
        ItemCotizacion.objects.create(cotizacion=self.cot, descripcion='Extra', cantidad=1,
                                      precio_unitario=Decimal('500.00'))
        self.cot.persistir_totales()
        self.assertEqual(Pendiente.objects.count(), 1)

    def test_retencion_queda_sellada_tras_confirmar(self):
        self.assertEqual(self.cot.tipo_persona_aplicada, 'FISICA')
        self._confirmar()
        precio = self.cot.precio_final
        self.cliente.tipo_persona = 'MORAL'
        self.cliente.save()
        self.cot.refresh_from_db()
        self.cot.save()
        self.cot.refresh_from_db()
        self.assertEqual(self.cot.retencion_isr, Decimal('0.00'))
        self.assertEqual(self.cot.precio_final, precio)
        self.assertEqual(self.cot.tipo_persona_aplicada, 'FISICA')

    def test_cotizada_todavia_sigue_al_cliente(self):
        Cotizacion.objects.filter(pk=self.cot.pk).update(estado='COTIZADA')
        self.cliente.tipo_persona = 'MORAL'
        self.cliente.save()
        self.cot.refresh_from_db()
        self.cot.save()
        self.cot.refresh_from_db()
        self.assertEqual(self.cot.tipo_persona_aplicada, 'MORAL')
        self.assertGreater(self.cot.retencion_isr, Decimal('0.00'))
