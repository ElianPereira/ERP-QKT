"""
Reporte «Impuestos del mes» con un febrero de 2026 armado a mano.

Cobros (pólizas de cobro):  persona física 30,000 + IVA 4,800; persona moral 2,000 + IVA 320 con ISR
retenido 25; devolución de 1,000 + IVA 160; retención del depósito por servicio 500 + IVA 80.
Compra con CFDI: 2,000 + IVA 320. Intereses del banco: 50 (otros ingresos, fuera de RESICO).
Fuera del cálculo a propósito: una póliza de apertura, el reconocimiento de anticipo a ingreso, una póliza
de marzo y un borrador de febrero.
"""
import io
import os
from datetime import date
from decimal import Decimal

import openpyxl
import pdfplumber
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core_erp import impuestos
from core_erp.test_utils import login_superuser_con_totp

D = Decimal


class TasaResicoTest(TestCase):

    def test_renglones_del_113E(self):
        for ingresos, tasa in (('0.01', '0.0100'), ('25000.00', '0.0100'), ('25000.01', '0.0110'),
                               ('50000.00', '0.0110'), ('83333.33', '0.0150'), ('83333.34', '0.0200'),
                               ('208333.34', '0.0250'), ('4000000.00', '0.0250')):
            self.assertEqual(impuestos.tasa_isr_resico(D(ingresos)), D(tasa), ingresos)

    def test_la_tasa_se_aplica_a_todo_el_importe(self):
        self.assertEqual(impuestos.isr_resico_mensual(D('31500.00')), D('346.50'))
        self.assertEqual(impuestos.isr_resico_mensual(D('-10.00')), D('0.00'))

    def test_rechaza_float(self):
        with self.assertRaises(TypeError):
            impuestos.isr_resico_mensual(1000.0)


class ImpuestosMesTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        from comercial.models import Compra
        from contabilidad.models import ConfiguracionContable, CuentaContable, MovimientoContable, Poliza, UnidadNegocio

        cls.usuario = User.objects.create_superuser('direccion', 'd@x.mx', 'clave-de-prueba-123')
        c = {k: CuentaContable.objects.get(codigo_sat=k) for k in (
            '102.02.01', '205.01', '208.01', '108.01', '113.02', '401.01.01', '402.01', '601.02.05', '205.03', '301.01')}
        unidad = UnidadNegocio.objects.get(clave='QUINTA')

        def poliza(fecha, origen, lineas, estado='APLICADA'):
            p = Poliza.objects.create(tipo='D', folio=Poliza.siguiente_folio('D', fecha), fecha=fecha,
                                      concepto=origen, unidad_negocio=unidad, estado=estado, origen=origen,
                                      created_by=cls.usuario)
            for cuenta, debe, haber in lineas:
                MovimientoContable.objects.create(poliza=p, cuenta=c[cuenta], concepto=origen,
                                                  debe=D(debe), haber=D(haber))

        poliza(date(2026, 2, 1), 'APERTURA', [('102.02.01', '999', '0'), ('208.01', '0', '999')])
        poliza(date(2026, 2, 5), 'PAGO_CLIENTE', [('102.02.01', '34800', '0'), ('205.01', '0', '30000'),
                                                  ('208.01', '0', '4800')])
        poliza(date(2026, 2, 8), 'PAGO_CLIENTE', [('102.02.01', '2295', '0'), ('113.02', '25', '0'),
                                                  ('205.01', '0', '2000'), ('208.01', '0', '320')])
        poliza(date(2026, 2, 12), 'COMPRA', [('601.02.05', '2000', '0'), ('108.01', '320', '0'),
                                             ('102.02.01', '0', '2320')])
        poliza(date(2026, 2, 15), 'PAGO_CLIENTE', [('205.01', '1000', '0'), ('208.01', '160', '0'),
                                                   ('102.02.01', '0', '1160')])
        poliza(date(2026, 2, 20), 'DEPOSITO_GARANTIA', [('205.03', '580', '0'), ('401.01.01', '0', '500'),
                                                        ('208.01', '0', '80')])
        poliza(date(2026, 2, 25), 'AJUSTE', [('205.01', '9000', '0'), ('401.01.01', '0', '9000')])
        poliza(date(2026, 2, 28), 'BANCO', [('102.02.01', '50', '0'), ('402.01', '0', '50')])
        poliza(date(2026, 2, 27), 'PAGO_CLIENTE', [('102.02.01', '1160', '0'), ('205.01', '0', '1000'),
                                                   ('208.01', '0', '160')], estado='BORRADOR')
        poliza(date(2026, 3, 2), 'PAGO_CLIENTE', [('102.02.01', '1160', '0'), ('205.01', '0', '1000'),
                                                  ('208.01', '0', '160')])

        Compra.objects.bulk_create([
            Compra(proveedor_nombre='Abarrotes', categoria='INSUMOS', fecha_emision=date(2026, 2, 12),
                   subtotal=D('2000.00'), iva=D('320.00'), total=D('2320.00'), uuid='aaaaaaaa-1111-2222-3333-444444444444'),
            Compra(proveedor_nombre='Arquitecta', rfc_emisor='XAXX010101000', categoria='INSUMOS',
                   fecha_emision=date(2026, 2, 14), subtotal=D('1000.00'), iva=D('160.00'), ret_isr=D('100.00'),
                   ret_iva=D('106.67'), total=D('953.33'), uuid='bbbbbbbb-1111-2222-3333-444444444444'),
            Compra(proveedor_nombre='Tianguis', categoria='INSUMOS', fecha_emision=date(2026, 2, 16),
                   subtotal=D('300.00'), total=D('300.00')),
        ])

    def setUp(self):
        login_superuser_con_totp(self.client, self.usuario)

    def _datos(self):
        from reportes.services.impuestos import ImpuestosMesService
        return ImpuestosMesService.generar(2026, 2)

    def test_iva(self):
        iva = self._datos()['iva']
        self.assertEqual((iva['trasladado'], iva['acreditable'], iva['a_cargo'], iva['a_favor']),
                         (D('5040.00'), D('320.00'), D('4720.00'), D('0.00')))

    def test_isr_resico(self):
        isr = self._datos()['isr']
        self.assertEqual((isr['ingresos'], isr['tasa'], isr['causado'], isr['retenido'], isr['a_pagar']),
                         (D('31500.00'), D('0.0110'), D('346.50'), D('25.00'), D('321.50')))
        self.assertEqual(isr['otros_ingresos'], D('50.00'))
        self.assertEqual(isr['acumulado_anio'], D('31500.00'))

    def test_retenciones_compras_y_avisos(self):
        datos = self._datos()
        self.assertEqual(datos['retenciones_proveedores'], {'isr': D('100.00'), 'iva': D('106.67'),
                                                            'total': D('206.67')})
        self.assertEqual(datos['total_federal'], D('4720.00') + D('321.50') + D('206.67'))
        self.assertEqual((datos['compras']['con_cfdi'], datos['compras']['sin_cfdi']), (2, 1))
        self.assertEqual(datos['borradores'], 1)
        self.assertEqual(len(datos['cobros']), 4)
        textos = ' '.join(a['texto'] for a in datos['avisos'])
        self.assertIn('1 póliza del mes en borrador', textos)
        self.assertIn('retenciones', textos)
        self.assertIn('$50.00 de otros ingresos', textos)

    def test_gastos_pagados_desde_el_banco(self):
        from contabilidad.models import (
            ConfiguracionContable,
            CuentaBancaria,
            CuentaContable,
            EstadoCuentaBancario,
            MovimientoContable,
            MovimientoEstadoCuenta,
            Poliza,
            UnidadNegocio,
        )

        CuentaBancaria.objects.all().delete()
        unidad = UnidadNegocio.objects.get(clave='QUINTA')
        banco = CuentaContable.objects.get(codigo_sat='102.02.01')
        gasto = ConfiguracionContable.obtener_cuenta('GASTO_NO_DEDUCIBLE')
        comision = ConfiguracionContable.obtener_cuenta('GASTO_BANCARIOS')
        ingresos = CuentaBancaria.objects.create(
            nombre='Ingresos', numero_cuenta='0000000001', clabe='000000000000000001', cuenta_contable=banco, unidad_negocio=unidad,
            fecha_saldo_inicial=date(2026, 1, 1))
        CuentaBancaria.objects.create(
            nombre='Egresos', numero_cuenta='0000000002', clabe='000000000000000002', cuenta_contable=CuentaContable.objects.get(codigo_sat='102.02.04'),
            unidad_negocio=unidad, fecha_saldo_inicial=date(2026, 1, 1))
        estado = EstadoCuentaBancario.objects.create(cuenta_bancaria=ingresos, periodo_anio=2026, periodo_mes=2,
                                                     estado='PROCESADO')
        MovimientoEstadoCuenta.objects.create(estado_cuenta=estado, fecha=date(2026, 2, 22), descripcion='SIN REGLA',
                                              cargo=D('99.00'))

        def egreso(origen, concepto, cuenta, monto, contra=banco, estado='APLICADA', fecha=date(2026, 2, 10)):
            p = Poliza.objects.create(tipo='E', folio=Poliza.siguiente_folio('E', fecha), fecha=fecha, concepto=concepto,
                                      unidad_negocio=unidad, estado=estado, origen=origen, created_by=self.usuario)
            MovimientoContable.objects.create(poliza=p, cuenta=cuenta, concepto=concepto, debe=D(monto), haber=D('0'))
            MovimientoContable.objects.create(poliza=p, cuenta=contra, concepto=concepto, debe=D('0'), haber=D(monto))

        antes = self._datos()
        egreso('BANCO', 'RAILWAY', gasto, '350.10')
        egreso('MANUAL', 'CLAUDE', gasto, '400.20')
        egreso('BANCO', 'COMISION', comision, '10')
        egreso('COMPRA', 'CON FACTURA', gasto, '11')
        egreso('MANUAL', 'EN EFECTIVO', gasto, '12', contra=ConfiguracionContable.obtener_cuenta('CAJA'))
        egreso('BANCO', 'BORRADOR', gasto, '13', estado='BORRADOR')
        egreso('BANCO', 'MARZO', gasto, '14', fecha=date(2026, 3, 1))

        datos = self._datos()
        g = datos['gastos_banco']
        self.assertEqual([m.poliza.concepto for m in g['lista']], ['RAILWAY', 'CLAUDE'])
        self.assertEqual((g['cantidad'], g['total']), (2, D('750.30')))
        self.assertEqual((len(g['sin_poliza']), g['total_sin_poliza']), (1, D('99.00')))
        self.assertEqual(g['cuentas_sin_estado'], ['Egresos'])
        self.assertEqual((datos['iva'], datos['isr'], datos['total_federal']),
                         (antes['iva'], antes['isr'], antes['total_federal']))

        r = self.client.get(reverse('reportes:impuestos'), {'mes': '2026-02'})
        with pdfplumber.open(io.BytesIO(r.content)) as pdf:
            texto = '\n'.join(p.extract_text() or '' for p in pdf.pages)
        for esperado in ('Gastos sin factura, no deducibles', 'RAILWAY', '$350.10', 'CLAUDE', '$750.30', '$99.00', 'Egresos'):
            self.assertIn(esperado, texto)
        r = self.client.get(reverse('reportes:impuestos'), {'mes': '2026-02', 'formato': 'excel'})
        libro = openpyxl.load_workbook(io.BytesIO(r.content))
        self.assertEqual([f[2].value for f in libro['Gastos sin factura'].iter_rows(min_row=2)], ['RAILWAY', 'CLAUDE'])
        self.assertEqual([f[1].value for f in libro['Cargos sin póliza'].iter_rows(min_row=2)], ['SIN REGLA'])
        if ruta := os.environ.get('PDF_PRUEBA'):
            open(ruta, 'wb').write(self.client.get(reverse('reportes:impuestos'), {'mes': '2026-02'}).content)

    def test_sin_cuenta_de_isr_retenido_avisa(self):
        from contabilidad.models import ConfiguracionContable

        ConfiguracionContable.objects.filter(operacion='ISR_RETENIDO_CLIENTES').update(activa=False)
        datos = self._datos()
        self.assertEqual(datos['isr']['retenido'], D('0.00'))
        self.assertIn('ISR_RETENIDO_CLIENTES', datos['avisos'][0]['texto'])

    def test_pdf_excel_y_registro(self):
        from reportes.models import ReporteGenerado

        r = self.client.get(reverse('reportes:impuestos'), {'mes': '2026-02'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('QKT_Impuestos_20260201_20260228.pdf', r['Content-Disposition'])
        with pdfplumber.open(io.BytesIO(r.content)) as pdf:
            texto = '\n'.join(p.extract_text() or '' for p in pdf.pages)
        self.assertIn('Febrero 2026', texto)
        self.assertIn('ISR a pagar $321.50', texto)
        self.assertIn('$4,720.00', texto)

        r = self.client.get(reverse('reportes:impuestos'), {'mes': '2026-02', 'formato': 'excel'})
        libro = openpyxl.load_workbook(io.BytesIO(r.content))
        resumen = {f[0].value: f[1].value for f in libro['Resumen'].iter_rows(min_row=2)}
        self.assertEqual(resumen['ISR a pagar'], 321.5)
        self.assertEqual(libro['Cobros'].max_row, 5)
        self.assertEqual(libro['Compras'].max_row, 4)
        self.assertEqual(ReporteGenerado.objects.filter(tipo='IMPUESTOS').count(), 2)

    def test_mes_invalido_cae_al_anterior(self):
        self.assertEqual(self.client.get(reverse('reportes:impuestos'), {'mes': 'x'}).status_code, 200)

    def test_staff_sin_permiso_recibe_403(self):
        self.client.force_login(User.objects.create_user('ventas', is_staff=True))
        self.assertEqual(self.client.get(reverse('reportes:impuestos')).status_code, 403)

    def test_el_selector_lo_ofrece(self):
        self.assertIn(reverse('reportes:impuestos'), self.client.get(reverse('reportes:selector')).content.decode())
