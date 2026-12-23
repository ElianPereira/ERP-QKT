"""
ISH (impuesto estatal al hospedaje) de las reservaciones hechas antes de retirar
Hospedaje (Issue #567): cada una conserva la tasa con la que se cotizó
(`tasa_ish_aplicada`) y ninguna cotización nueva la lleva.

Ejecutar: python manage.py test comercial.test_ish --verbosity=2
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, ItemCotizacion, Producto
from comercial.services import calcular_desglose_proporcional
from core_erp import impuestos


def _cotizacion(tipo_servicio='HOSPEDAJE', *, precio_base='1000.00',
                tipo_persona='FISICA', tasa='0.05'):
    cliente = Cliente.objects.create(
        nombre='Huésped Prueba', email='huesped@example.com',
        tipo_persona=tipo_persona,
    )
    cot = Cotizacion.objects.create(
        cliente=cliente,
        tipo_servicio=tipo_servicio,
        nombre_evento='Prueba ISH',
        fecha_evento=timezone.localdate() + timedelta(days=30),
        num_personas=2,
        tasa_ish_aplicada=Decimal(tasa),
    )
    producto = Producto.objects.create(
        nombre=f'Habitación prueba {tipo_servicio}',
        precio_venta_fijo=Decimal(precio_base),
    )
    ItemCotizacion.objects.create(
        cotizacion=cot, producto=producto, cantidad=1,
        precio_unitario=Decimal(precio_base),
    )
    cot.save()
    cot.refresh_from_db()
    return cot


class CotizacionISHTest(TestCase):
    """`calcular_totales()` con y sin ISH."""

    def test_sin_tasa_el_total_es_identico_al_de_siempre(self):
        cot = _cotizacion('HOSPEDAJE', tasa='0')
        self.assertEqual(cot.impuesto_hospedaje, Decimal('0.00'))
        self.assertEqual(cot.subtotal, Decimal('1000.00'))
        self.assertEqual(cot.iva, Decimal('160.00'))
        self.assertEqual(cot.precio_final, Decimal('1160.00'))

    def test_hospedaje_directo_causa_ish_y_sube_el_precio_final(self):
        cot = _cotizacion('HOSPEDAJE')
        self.assertEqual(cot.impuesto_hospedaje, Decimal('50.00'))
        self.assertEqual(cot.iva, Decimal('160.00'))
        # base + IVA + ISH
        self.assertEqual(cot.precio_final, Decimal('1210.00'))

    def test_evento_pasadia_y_arrendamiento_nunca_causan_ish(self):
        for servicio in ('EVENTO', 'PASADIA', 'ARRENDAMIENTO'):
            with self.subTest(servicio=servicio):
                cot = _cotizacion(servicio)
                self.assertEqual(cot.impuesto_hospedaje, Decimal('0.00'))
                self.assertEqual(cot.precio_final, Decimal('1160.00'))

    def test_el_ish_no_se_calcula_sobre_el_iva(self):
        cot = _cotizacion('HOSPEDAJE')
        # Si se calculara sobre el total con IVA (1160), daría 58.00.
        self.assertNotEqual(cot.impuesto_hospedaje, Decimal('58.00'))
        self.assertEqual(cot.impuesto_hospedaje, Decimal('50.00'))

    def test_persona_moral_conserva_su_retencion_ademas_del_ish(self):
        cot = _cotizacion('HOSPEDAJE', tipo_persona='MORAL')
        self.assertEqual(cot.retencion_isr, Decimal('12.50'))  # 1.25% RESICO
        self.assertEqual(cot.impuesto_hospedaje, Decimal('50.00'))
        # 1000 + 160 + 50 - 12.50
        self.assertEqual(cot.precio_final, Decimal('1197.50'))

    def test_el_descuento_reduce_tambien_la_base_del_ish(self):
        cot = _cotizacion('HOSPEDAJE')
        cot.descuento = Decimal('200.00')
        cot.save()
        cot.refresh_from_db()
        # Base 800 -> ISH 40, IVA 128
        self.assertEqual(cot.impuesto_hospedaje, Decimal('40.00'))
        self.assertEqual(cot.precio_final, Decimal('968.00'))


class TasaSelladaTest(TestCase):
    """La tasa vive en la cotización: reguardarla no le quita ni le agrega ISH."""

    def test_una_cotizacion_nueva_no_lleva_ish(self):
        cot = _cotizacion('HOSPEDAJE', tasa='0')
        self.assertEqual(cot.tasa_ish_aplicada, Decimal('0'))
        self.assertEqual(cot.precio_final, Decimal('1160.00'))

    def test_reguardar_conserva_el_ish_en_cualquier_estado(self):
        cot = _cotizacion('HOSPEDAJE')
        for estado in ('BORRADOR', 'COTIZADA', 'CERRADA'):
            with self.subTest(estado=estado):
                Cotizacion.objects.filter(pk=cot.pk).update(estado=estado)
                cot.refresh_from_db()
                cot.save()
                cot.refresh_from_db()
                self.assertEqual(cot.impuesto_hospedaje, Decimal('50.00'))
                self.assertEqual(cot.precio_final, Decimal('1210.00'))


class DesgloseProporcionalISHTest(TestCase):
    """Cada abono parcial lleva su parte proporcional de ISH."""

    def test_sin_ish_el_desglose_cuadra_como_siempre(self):
        cot = _cotizacion('HOSPEDAJE', tasa='0')
        d = calcular_desglose_proporcional(Decimal('1160.00'), cot)
        self.assertEqual(d['impuesto_hospedaje'], Decimal('0.00'))
        self.assertEqual(
            d['subtotal'] + d['iva'] - d['retencion_isr'] - d['retencion_iva'],
            Decimal('1160.00'),
        )

    def test_pago_total_reparte_el_ish_completo(self):
        cot = _cotizacion('HOSPEDAJE')
        d = calcular_desglose_proporcional(cot.precio_final, cot)
        self.assertEqual(d['impuesto_hospedaje'], Decimal('50.00'))
        self.assertEqual(d['subtotal'], Decimal('1000.00'))
        self.assertEqual(d['iva'], Decimal('160.00'))

    def test_anticipo_del_50_por_ciento_lleva_la_mitad_del_ish(self):
        cot = _cotizacion('HOSPEDAJE')
        mitad = Decimal('605.00')  # 1210 / 2
        d = calcular_desglose_proporcional(mitad, cot)
        self.assertEqual(d['impuesto_hospedaje'], Decimal('25.00'))
        # El desglose completo sigue cuadrando contra el importe cobrado.
        suma = (d['subtotal'] + d['iva'] + d['impuesto_hospedaje']
                - d['retencion_isr'] - d['retencion_iva'])
        self.assertEqual(suma, mitad)

    def test_un_abono_de_importe_arbitrario_sigue_cuadrando_al_centavo(self):
        cot = _cotizacion('HOSPEDAJE')
        for monto in ('100.00', '333.33', '0.07', '1209.99'):
            with self.subTest(monto=monto):
                d = calcular_desglose_proporcional(Decimal(monto), cot)
                suma = (d['subtotal'] + d['iva'] + d['impuesto_hospedaje']
                        - d['retencion_isr'] - d['retencion_iva'])
                self.assertEqual(suma, Decimal(monto))

    def test_el_iva_del_desglose_se_mantiene_dentro_de_la_tolerancia_sat(self):
        # El ISH se aparta primero justamente para no contaminar esta
        # invariante, que es la que valida el PAC al timbrar.
        cot = _cotizacion('HOSPEDAJE')
        for monto in ('100.00', '333.33', '777.77', '1209.99'):
            with self.subTest(monto=monto):
                d = calcular_desglose_proporcional(Decimal(monto), cot)
                esperado = impuestos.iva_de(d['subtotal'])
                self.assertLessEqual(abs(d['iva'] - esperado), Decimal('0.01'))
