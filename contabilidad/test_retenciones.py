"""Retenciones en las pólizas: lo que retienen los clientes (a favor) y lo que se retiene a proveedores (por enterar)."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from comercial.models import Cliente, Compra, Cotizacion, Pago
from contabilidad.models import ConfiguracionContable, CuentaBancaria, CuentaContable, Poliza, UnidadNegocio
from contabilidad.tests import _crear_cotizacion, setup_contabilidad_minima

D = Decimal


def _saldos(poliza):
    movs = list(poliza.movimientos.select_related('cuenta'))
    return sum(m.debe for m in movs), sum(m.haber for m in movs), {m.cuenta.codigo_sat: m for m in movs}


class ConfiguracionDeRetencionesTest(TestCase):
    """La migración 0048 deja las tres operaciones configuradas."""

    def test_cuentas_configuradas(self):
        for operacion, codigo, tipo in (('ISR_RETENIDO_CLIENTES', '113.02', 'ACTIVO'),
                                        ('ISR_RETENIDO_PROVEEDORES', '208.02', 'PASIVO'),
                                        ('IVA_RETENIDO_PROVEEDORES', '208.03', 'PASIVO')):
            cfg = ConfiguracionContable.objects.get(operacion=operacion)
            self.assertEqual((cfg.cuenta.codigo_sat, cfg.cuenta.tipo), (codigo, tipo), operacion)


class CompraConRetencionesTest(TestCase):

    def setUp(self):
        self.banco = CuentaContable.objects.get(codigo_sat='102.02.01')
        self.cuenta_bancaria = CuentaBancaria.objects.create(
            nombre='BBVA Principal', banco='BBVA', clabe='012345678901234569', cuenta_contable=self.banco)
        self.unidad = UnidadNegocio.objects.get(clave='QUINTA')

    def _compra(self, **campos):
        compra = Compra.objects.create(proveedor_nombre='Arrendador', cuenta_pago=self.cuenta_bancaria,
                                       unidad_negocio=self.unidad, **campos)
        return Poliza.objects.get(origen='COMPRA', object_id=compra.pk)

    def test_honorarios_con_retenciones_cuadra_y_lleva_los_pasivos(self):
        # Honorarios de persona física a persona moral: 1000 + 160 IVA − 100 ISR − 106.67 IVA retenido.
        poliza = self._compra(subtotal=D('1000.00'), iva=D('160.00'), ret_isr=D('100.00'), ret_iva=D('106.67'),
                              total=D('953.33'), uuid='aaaaaaaa-1111-2222-3333-444444444444')
        debe, haber, por_cuenta = _saldos(poliza)
        self.assertEqual(poliza.estado, 'APLICADA')
        self.assertEqual(debe, haber)
        self.assertEqual(debe, D('1160.00'))
        self.assertEqual(por_cuenta['108.01'].debe, D('160.00'))
        self.assertEqual(por_cuenta['208.02'].haber, D('100.00'))
        self.assertEqual(por_cuenta['208.03'].haber, D('106.67'))
        self.assertEqual(por_cuenta['102.02.01'].haber, D('953.33'))

    def test_descuento_del_cfdi_no_descuadra(self):
        poliza = self._compra(subtotal=D('1000.00'), descuento=D('100.00'), iva=D('144.00'), total=D('1044.00'),
                              uuid='bbbbbbbb-1111-2222-3333-444444444444')
        debe, haber, por_cuenta = _saldos(poliza)
        self.assertEqual(debe, haber)
        gasto = [m for c, m in por_cuenta.items() if c not in ('108.01', '102.02.01')][0]
        self.assertEqual(gasto.debe, D('900.00'))

    def test_sin_cfdi_el_gasto_lleva_todo_menos_las_retenciones(self):
        poliza = self._compra(subtotal=D('1000.00'), iva=D('160.00'), ret_isr=D('100.00'), total=D('1060.00'))
        debe, haber, por_cuenta = _saldos(poliza)
        self.assertEqual(debe, haber)
        self.assertNotIn('108.01', por_cuenta)
        self.assertEqual(debe, D('1160.00'))

    def test_sin_cuenta_de_retencion_queda_en_borrador(self):
        ConfiguracionContable.objects.filter(operacion='ISR_RETENIDO_PROVEEDORES').delete()
        poliza = self._compra(subtotal=D('1000.00'), iva=D('160.00'), ret_isr=D('100.00'), total=D('1060.00'),
                              uuid='cccccccc-1111-2222-3333-444444444444')
        self.assertEqual(poliza.estado, 'BORRADOR')


class PagoDeClienteMoralTest(TestCase):

    def setUp(self):
        setup_contabilidad_minima()
        self.user = User.objects.create_user('u', password='x')
        cliente = Cliente.objects.create(nombre='Empresa', tipo_persona='MORAL')
        self.cot = _crear_cotizacion(cliente, D('11600.00'))
        # Persona moral: retiene 1.25 % de 10,000 → paga 11,475.
        Cotizacion.objects.filter(pk=self.cot.pk).update(retencion_isr=D('125.00'), precio_final=D('11475.00'))
        self.cot.refresh_from_db()

    def test_la_retencion_va_al_activo_y_la_poliza_cuadra(self):
        Pago.objects.create(cotizacion=self.cot, monto=D('11475.00'), metodo='TRANSFERENCIA', usuario=self.user)
        poliza = Poliza.objects.get(origen='PAGO_CLIENTE')
        debe, haber, por_cuenta = _saldos(poliza)
        self.assertEqual(poliza.estado, 'APLICADA')
        self.assertEqual(debe, haber)
        self.assertEqual(por_cuenta['113.02'].debe, D('125.00'))

    def test_sin_cuenta_de_isr_retenido_queda_en_borrador(self):
        ConfiguracionContable.objects.filter(operacion='ISR_RETENIDO_CLIENTES').delete()
        Pago.objects.create(cotizacion=self.cot, monto=D('11475.00'), metodo='TRANSFERENCIA', usuario=self.user)
        self.assertEqual(Poliza.objects.get(origen='PAGO_CLIENTE').estado, 'BORRADOR')


class CorregirPolizasRetencionesTest(TestCase):
    """El comando cuadra lo que se asentó antes de la migración sin tocar la línea de bancos."""

    def setUp(self):
        banco = CuentaContable.objects.get(codigo_sat='102.02.01')
        self.cuenta_bancaria = CuentaBancaria.objects.create(
            nombre='BBVA Principal', banco='BBVA', clabe='012345678901234569', cuenta_contable=banco)
        compra = Compra.objects.create(
            proveedor_nombre='Arrendador', cuenta_pago=self.cuenta_bancaria,
            unidad_negocio=UnidadNegocio.objects.get(clave='QUINTA'), subtotal=D('1000.00'), iva=D('160.00'),
            ret_isr=D('100.00'), ret_iva=D('106.67'), total=D('953.33'),
            uuid='dddddddd-1111-2222-3333-444444444444')
        self.poliza = Poliza.objects.get(origen='COMPRA', object_id=compra.pk)
        # Como la dejaba el signal viejo: gasto por el subtotal y sin las retenciones.
        self.poliza.movimientos.filter(haber__in=(D('100.00'), D('106.67'))).delete()
        self.poliza.movimientos.filter(debe=D('1160.00') - D('160.00')).update(debe=D('1000.00'))
        self.banco = self.poliza.movimientos.get(cuenta=banco)

    def _correr(self, *args):
        from io import StringIO

        from django.core.management import call_command
        salida = StringIO()
        call_command('corregir_polizas_retenciones', *args, stdout=salida)
        return salida.getvalue()

    def test_simula_y_luego_cuadra(self):
        self.assertIn('Por corregir: 1', self._correr())
        self.assertNotEqual(_saldos(self.poliza)[0], _saldos(self.poliza)[1])
        self.assertIn('Corregidas: 1', self._correr('--aplicar'))
        debe, haber, por_cuenta = _saldos(self.poliza)
        self.assertEqual(debe, haber)
        self.assertEqual(por_cuenta['208.02'].haber, D('100.00'))
        self.assertTrue(self.poliza.movimientos.filter(pk=self.banco.pk, haber=D('953.33')).exists())
        self.assertIn('Por corregir: 0', self._correr())
