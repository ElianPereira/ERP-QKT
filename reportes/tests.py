"""
Funcionamiento de los reportes con un mes contable real (Issue #373).

No basta con que el PDF se genere: se arma un mes con pólizas sobre las
cuentas reales del catálogo sembrado (banco de nivel 4, IVA, capital,
costo, gasto, ingreso financiero 402) y se comprueban las cifras tanto en
el servicio como en el texto del PDF que entrega la vista.

Mes de prueba (todo en la unidad QUINTA, enero 2026):
  - Aportación de capital ............ Banco 100,000.00 / Capital social
  - Venta de evento con IVA .......... Banco 11,600.00 / Ingreso 10,000.00 + IVA 1,600.00
  - Costo de alimentos ............... Costo 3,000.00 / Banco
  - Gasto con IVA acreditable ........ Gasto 2,000.00 + IVA 320.00 / Banco 2,320.00
  - Intereses bancarios .............. Banco 50.00 / Ingresos financieros (402.01)

Resultado esperado: ingresos 10,000.00, otros 50.00, costos 3,000.00,
gastos 2,000.00 → utilidad antes de impuestos 5,050.00. Activo 106,650.00
(banco 106,330.00 + IVA acreditable 320.00) = pasivo 1,600.00 + capital
100,000.00 + resultado 5,050.00.
"""
import io
from datetime import date, timedelta
from decimal import Decimal

import pdfplumber
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from contabilidad.models import CuentaContable, MovimientoContable, Poliza, UnidadNegocio
from core_erp.test_utils import login_superuser_con_totp

D = Decimal


class MesContableTest(TestCase):

    FECHA = date(2026, 1, 15)
    PERIODO = {'fecha_inicio': '2026-01-01', 'fecha_fin': '2026-01-31'}

    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser('direccion', 'd@x.mx', 'clave-de-prueba-123')
        cls.unidad = UnidadNegocio.objects.get(clave='QUINTA')
        c = {codigo: CuentaContable.objects.get(codigo_sat=codigo) for codigo in (
            '102.02.01', '108.01', '208.01', '301.01', '401.01.01', '402.01', '501.01', '601.02.05',
        )}
        cls.cuentas = c
        cls._poliza('I', 'Aportación de capital', [
            (c['102.02.01'], '100000.00', '0'), (c['301.01'], '0', '100000.00')])
        cls._poliza('I', 'Venta evento COT-001', [
            (c['102.02.01'], '11600.00', '0'), (c['401.01.01'], '0', '10000.00'),
            (c['208.01'], '0', '1600.00')])
        cls._poliza('E', 'Compra de alimentos', [
            (c['501.01'], '3000.00', '0'), (c['102.02.01'], '0', '3000.00')])
        cls._poliza('E', 'Gasto con factura', [
            (c['601.02.05'], '2000.00', '0'), (c['108.01'], '320.00', '0'),
            (c['102.02.01'], '0', '2320.00')])
        cls._poliza('I', 'Intereses bancarios', [
            (c['102.02.01'], '50.00', '0'), (c['402.01'], '0', '50.00')])

    @classmethod
    def _poliza(cls, tipo, concepto, lineas):
        poliza = Poliza.objects.create(
            tipo=tipo, folio=Poliza.siguiente_folio(tipo, cls.FECHA), fecha=cls.FECHA,
            concepto=concepto, unidad_negocio=cls.unidad, estado='APLICADA',
            origen='MANUAL', created_by=cls.usuario,
        )
        for cuenta, debe, haber in lineas:
            MovimientoContable.objects.create(
                poliza=poliza, cuenta=cuenta, concepto=concepto, debe=D(debe), haber=D(haber),
            )

    def setUp(self):
        login_superuser_con_totp(self.client, self.usuario)

    def _texto_pdf(self, nombre_url, **params):
        respuesta = self.client.get(reverse(f'reportes:{nombre_url}'), params)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'application/pdf')
        with pdfplumber.open(io.BytesIO(respuesta.content)) as pdf:
            return '\n'.join(pagina.extract_text() or '' for pagina in pdf.pages)

    # ----- Estado de resultados -----

    def test_estado_de_resultados_cifras(self):
        from reportes.services.contabilidad import EstadoResultadosService
        datos = EstadoResultadosService.generar(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(datos['total_ingresos'], D('10000.00'))
        self.assertEqual(datos['total_costos'], D('3000.00'))
        self.assertEqual(datos['total_gastos'], D('2000.00'))
        self.assertEqual(datos['total_otros'], D('50.00'))
        self.assertEqual(datos['utilidad_antes_impuestos'], D('5050.00'))

    def test_estado_de_resultados_pdf(self):
        texto = self._texto_pdf('estado_resultados', **self.PERIODO)
        self.assertIn('Estado de resultados', texto)
        self.assertIn('Periodo: 01/01/2026 al 31/01/2026', texto)
        self.assertIn('Total ingresos $10,000.00', texto)
        self.assertIn('Utilidad bruta $7,000.00', texto)
        self.assertIn('Utilidad de operación $5,000.00', texto)
        self.assertIn('Utilidad antes de impuestos $5,050.00', texto)

    def test_estado_de_resultados_fuera_del_periodo_sale_en_cero(self):
        texto = self._texto_pdf('estado_resultados', fecha_inicio='2026-02-01', fecha_fin='2026-02-28')
        self.assertIn('Utilidad antes de impuestos $0.00', texto)

    # ----- Balance general -----

    def test_balance_general_cuadra_e_incluye_el_banco(self):
        from reportes.services.contabilidad import BalanceGeneralService
        datos = BalanceGeneralService.generar(date(2026, 1, 31))
        self.assertIn('102.02.01', [l['codigo'] for l in datos['activos']])
        self.assertEqual(datos['total_activo'], D('106650.00'))
        self.assertEqual(datos['total_pasivo'], D('1600.00'))
        self.assertEqual(datos['resultado_ejercicio'], D('5050.00'))
        self.assertTrue(datos['cuadra'], datos['diferencia'])

    def test_balance_general_pdf(self):
        texto = self._texto_pdf('balance_general', fecha_fin='2026-01-31')
        self.assertIn('Total activo $106,650.00', texto)
        self.assertIn('Total pasivo + capital $106,650.00', texto)
        self.assertIn('La ecuación contable cuadra', texto)

    # ----- Balanza, libro mayor y auxiliar -----

    def test_balanza_pdf_cuadra_cargos_y_abonos(self):
        texto = self._texto_pdf('balanza', nivel='4', **self.PERIODO)
        self.assertIn('Balanza de comprobación', texto)
        # Cargos = abonos = suma de todas las pólizas del mes.
        self.assertIn('$116,970.00 $116,970.00', texto)

    def test_balanza_por_defecto_incluye_el_banco(self):
        # Sin elegir nivel (como llega desde el selector) el banco de nivel 4 cuenta.
        texto = self._texto_pdf('balanza', **self.PERIODO)
        self.assertIn('102.02.01', texto)
        self.assertIn('$116,970.00 $116,970.00', texto)

    def test_balanza_mismos_totales_en_cualquier_nivel(self):
        from contabilidad.services import BalanzaComprobacionService
        for nivel in (1, 2, 3, 4):
            with self.subTest(nivel=nivel):
                datos = BalanzaComprobacionService.generar(
                    date(2026, 1, 1), date(2026, 1, 31), nivel_detalle=nivel)
                raices = [r for r in datos if r['es_raiz']]
                self.assertEqual(sum(r['cargos'] for r in raices), D('116970.00'))
                self.assertEqual(sum(r['abonos'] for r in raices), D('116970.00'))
                self.assertEqual(
                    sum(r['saldo_final_debe'] for r in raices),
                    sum(r['saldo_final_haber'] for r in raices),
                )

    def test_balanza_nivel_2_acumula_el_banco_en_su_grupo(self):
        from contabilidad.services import BalanzaComprobacionService
        datos = BalanzaComprobacionService.generar(
            date(2026, 1, 1), date(2026, 1, 31), nivel_detalle=2)
        grupo = next(r for r in datos if r['codigo'] == '102')
        self.assertEqual(grupo['saldo_final_debe'], D('106330.00'))
        activo = next(r for r in datos if r['codigo'] == '100')
        self.assertEqual(activo['saldo_final_debe'], D('106650.00'))  # banco + IVA acreditable

    def test_balanza_pdf_nivel_2(self):
        texto = self._texto_pdf('balanza', nivel='2', **self.PERIODO)
        self.assertIn('$116,970.00 $116,970.00', texto)
        self.assertNotIn('102.02.01', texto)  # nivel 4 no se muestra, pero se suma

    def test_libro_mayor_del_banco(self):
        texto = self._texto_pdf('libro_mayor', cuenta_id=self.cuentas['102.02.01'].pk, **self.PERIODO)
        self.assertIn('Venta evento COT-001', texto)
        self.assertIn('$111,650.00', texto)   # cargos
        self.assertIn('$5,320.00', texto)     # abonos
        self.assertIn('$106,330.00', texto)   # saldo final

    def test_auxiliar_de_ingresos(self):
        padre = CuentaContable.objects.get(codigo_sat='401.01')
        texto = self._texto_pdf('auxiliar', cuenta_padre_id=padre.pk, **self.PERIODO)
        self.assertIn('401.01.01', texto)
        self.assertIn('$10,000.00', texto)

    # ----- Registro de auditoría -----

    def test_cada_reporte_queda_registrado(self):
        from reportes.models import ReporteGenerado
        self._texto_pdf('estado_resultados', **self.PERIODO)
        registro = ReporteGenerado.objects.latest('pk')
        self.assertEqual(registro.tipo, 'EDO_RESULTADOS')
        self.assertEqual(registro.created_by, self.usuario)


class ReportesComercialesTest(TestCase):
    """Cartera, cotizaciones y facturas con una cotización y un pago reales."""

    @classmethod
    def setUpTestData(cls):
        from datetime import timedelta

        from django.utils import timezone

        from comercial.models import Cliente, Cotizacion, ItemCotizacion, Pago

        cls.usuario = User.objects.create_superuser('direccion', 'd@x.mx', 'clave-de-prueba-123')
        cls.hoy = timezone.localdate()
        cliente = Cliente.objects.create(nombre='Ana Pech Canul', telefono='5555550001')
        cls.cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Boda Pech', tipo_servicio='EVENTO',
            fecha_evento=cls.hoy + timedelta(days=20), incluye_refrescos=False,
        )
        ItemCotizacion.objects.create(
            cotizacion=cls.cot, descripcion='Servicio', cantidad=1, precio_unitario=D('10000.00'),
        )
        # 50% de anticipo: la confirma y genera su solicitud de factura (signal).
        Pago.objects.create(cotizacion=cls.cot, monto=D('5800.00'), metodo='TRANSFERENCIA')
        cls.cot.refresh_from_db()

    def setUp(self):
        login_superuser_con_totp(self.client, self.usuario)

    def _texto_pdf(self, nombre_url, **params):
        respuesta = self.client.get(reverse(f'reportes:{nombre_url}'), params)
        self.assertEqual(respuesta.status_code, 200)
        with pdfplumber.open(io.BytesIO(respuesta.content)) as pdf:
            return '\n'.join(pagina.extract_text() or '' for pagina in pdf.pages)

    def _periodo(self):
        return {'fecha_inicio': f'{self.hoy.year}-01-01', 'fecha_fin': f'{self.hoy.year + 1}-12-31'}

    def test_la_cotizacion_quedo_confirmada(self):
        self.assertEqual(self.cot.estado, 'CONFIRMADA')
        self.assertEqual(self.cot.precio_final, D('11600.00'))

    def test_cartera_muestra_el_saldo(self):
        texto = self._texto_pdf('cxc', fecha_corte=self.hoy.isoformat())
        self.assertIn('Ana Pech Canul', texto)
        self.assertIn('$11,600.00 $5,800.00 $5,800.00 50%', texto)
        self.assertIn('Próximo', texto)  # faltan 20 días
        self.assertIn('Total (1 cotizaciones) $5,800.00', texto)

    def test_cotizaciones_por_periodo(self):
        texto = self._texto_pdf('cotizaciones', **self._periodo())
        self.assertIn('Boda Pech', texto)
        self.assertIn('Evento', texto)       # tipo de servicio, no el nombre del evento
        self.assertIn('Confirmada', texto)
        self.assertIn('Totales (1) $11,600.00 $5,800.00 $5,800.00', texto)

    def test_cotizaciones_filtradas_por_estado(self):
        texto = self._texto_pdf('cotizaciones', estado_cotizacion='CANCELADA', **self._periodo())
        self.assertIn('Estado: Cancelada', texto)
        self.assertIn('Sin cotizaciones en el periodo.', texto)

    def test_facturas_excluye_las_canceladas(self):
        from facturacion.models import SolicitudFactura
        solicitud = SolicitudFactura.objects.get(cotizacion=self.cot)
        self.assertEqual(solicitud.monto, D('5800.00'))
        texto = self._texto_pdf('facturas', **self._periodo())
        self.assertIn('Total (1 facturas) $5,800.00', texto)
        self.assertIn('XAXX010101000', texto)  # RFC de la solicitud, no «None»
        self.assertNotIn('None', texto)

        SolicitudFactura.objects.filter(pk=solicitud.pk).update(estado='CANCELADA')
        texto = self._texto_pdf('facturas', **self._periodo())
        self.assertIn('Sin facturas en el periodo.', texto)


class RentabilidadYPagosTest(TestCase):
    """Rentabilidad por evento y pagos recibidos (Issue #373, fase 3).

    Evento confirmado de 10,000.00 + IVA, con una compra facturada ligada de
    1,000.00 + IVA 160.00; un gasto operativo sin factura de 500.00; un borrador
    que no debe contar como venta; un anticipo de 5,800.00 y un reembolso de
    1,000.00. Esperado: utilidad bruta 9,000.00, neta 8,500.00, IVA por pagar
    1,440.00 y cobrado neto 4,800.00.
    """

    @classmethod
    def setUpTestData(cls):
        from datetime import timedelta

        from django.utils import timezone

        from comercial.models import Cliente, Compra, Cotizacion, Gasto, ItemCotizacion, Pago

        cls.usuario = User.objects.create_superuser('direccion', 'd@x.mx', 'clave-de-prueba-123')
        cls.hoy = timezone.localdate()
        cliente = Cliente.objects.create(nombre='Luis Chan Uc', telefono='5555550002')
        cls.cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='XV Chan', tipo_servicio='EVENTO',
            fecha_evento=cls.hoy + timedelta(days=20), incluye_refrescos=False,
        )
        ItemCotizacion.objects.create(cotizacion=cls.cot, descripcion='Servicio', cantidad=1,
                                      precio_unitario=D('10000.00'))
        Pago.objects.create(cotizacion=cls.cot, monto=D('5800.00'), metodo='TRANSFERENCIA')
        Pago.objects.create(cotizacion=cls.cot, monto=D('1000.00'), metodo='TRANSFERENCIA', tipo='REEMBOLSO')

        borrador = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Borrador sin pagar', tipo_servicio='EVENTO',
            fecha_evento=cls.hoy + timedelta(days=40), incluye_refrescos=False,
        )
        ItemCotizacion.objects.create(cotizacion=borrador, descripcion='Servicio', cantidad=1,
                                      precio_unitario=D('50000.00'))

        unidad = UnidadNegocio.objects.get(clave='QUINTA')
        facturada = Compra.objects.create(
            proveedor_nombre='Banquetes Test', subtotal=D('1000.00'), iva=D('160.00'), total=D('1160.00'),
            uuid='11111111-2222-3333-4444-555555555555', fecha_emision=cls.hoy, unidad_negocio=unidad,
        )
        Gasto.objects.create(compra=facturada, descripcion='Banquete', total_linea=D('1160.00'),
                             evento_relacionado=cls.cot, fecha_gasto=cls.hoy)
        nota = Compra.objects.create(
            proveedor_nombre='Tlapalería', subtotal=D('500.00'), iva=D('0'), total=D('500.00'),
            uuid=None, fecha_emision=cls.hoy, unidad_negocio=unidad,
        )
        Gasto.objects.create(compra=nota, descripcion='Material', total_linea=D('500.00'), fecha_gasto=cls.hoy)

    def setUp(self):
        login_superuser_con_totp(self.client, self.usuario)

    def _periodo(self):
        return {'fecha_inicio': f'{self.hoy.year}-01-01', 'fecha_fin': f'{self.hoy.year + 1}-12-31'}

    def _texto_pdf(self, nombre_url, **params):
        respuesta = self.client.get(reverse(f'reportes:{nombre_url}'), params)
        self.assertEqual(respuesta.status_code, 200)
        with pdfplumber.open(io.BytesIO(respuesta.content)) as pdf:
            return '\n'.join(pagina.extract_text() or '' for pagina in pdf.pages)

    def test_rentabilidad_servicio(self):
        from reportes.services.comercial import RentabilidadEventosService

        p = self._periodo()
        datos = RentabilidadEventosService.generar(
            date.fromisoformat(p['fecha_inicio']), date.fromisoformat(p['fecha_fin']))
        self.assertEqual(len(datos['eventos']), 1, 'El borrador no es venta')
        self.assertEqual(datos['totales']['base'], D('10000.00'))
        self.assertEqual(datos['totales']['gasto_fiscal'], D('1000.00'))
        self.assertEqual(datos['totales']['iva_acreditable'], D('160.00'))
        self.assertEqual(datos['totales']['utilidad'], D('9000.00'))
        self.assertEqual(datos['op_nofiscal'], D('500.00'))
        self.assertEqual(datos['utilidad_neta'], D('8500.00'))
        self.assertEqual(datos['iva_por_pagar'], D('1440.00'))

    def test_rentabilidad_pdf(self):
        texto = self._texto_pdf('rentabilidad', **self._periodo())
        self.assertIn('Estado: Ventas reales', texto)
        self.assertIn('Luis', texto)   # el nombre se parte en dos renglones con la columna de comisión
        self.assertIn('Chan Uc', texto)
        self.assertNotIn('Borrador sin pagar', texto)
        self.assertIn('Utilidad neta $8,500.00', texto)
        self.assertIn('IVA por pagar $1,440.00', texto)

    def test_rentabilidad_por_servicio(self):
        """Evento 10,000 − 1,000 = 9,000 (90 %); pasadía 2,000 sin gasto (100 %). Suman el total."""
        import openpyxl

        from comercial.models import Cotizacion, ItemCotizacion
        from reportes.services.comercial import RentabilidadEventosService

        pasadia = Cotizacion.objects.create(
            cliente=self.cot.cliente, nombre_evento='Alberca', tipo_servicio='PASADIA',
            fecha_evento=self.cot.fecha_evento + timedelta(days=1), incluye_refrescos=False)
        ItemCotizacion.objects.create(cotizacion=pasadia, descripcion='Pasadía', cantidad=1,
                                      precio_unitario=D('2000.00'))
        Cotizacion.objects.filter(pk=pasadia.pk).update(estado='CONFIRMADA')

        p = self._periodo()
        datos = RentabilidadEventosService.generar(
            date.fromisoformat(p['fecha_inicio']), date.fromisoformat(p['fecha_fin']))
        filas = datos['por_servicio']
        self.assertEqual(
            [(f['servicio'], f['ventas'], f['base'], f['utilidad'], f['margen']) for f in filas],
            [('Evento', 1, D('10000.00'), D('9000.00'), D('90.0')),
             ('Pasadía', 1, D('2000.00'), D('2000.00'), D('100.0'))])
        self.assertEqual(sum(f['utilidad'] for f in filas), datos['totales']['utilidad'])

        self.assertIn('2. Por servicio', self._texto_pdf('rentabilidad', **p))
        respuesta = self.client.get(reverse('reportes:rentabilidad'), {**p, 'formato': 'excel'})
        libro = openpyxl.load_workbook(io.BytesIO(respuesta.content))
        self.assertEqual([c.value for c in libro['Eventos']['C']], ['Servicio', 'Evento', 'Pasadía'])
        self.assertEqual([c.value for c in libro['Por servicio']['H']], ['Margen %', 90, 100])

    def test_rentabilidad_servicio_sin_venta_no_tiene_margen(self):
        from reportes.services.comercial import RentabilidadEventosService

        evento = dict.fromkeys(('base', 'gasto_fiscal', 'gasto_nofiscal', 'personal', 'utilidad', 'comision'), D('0'))
        filas = RentabilidadEventosService._por_servicio([{**evento, 'servicio': 'Evento'}], {'EVENTO': 'Evento'})
        self.assertIsNone(filas[0]['margen'])

    def test_pagos_restan_reembolsos(self):
        texto = self._texto_pdf('pagos', **self._periodo())
        self.assertIn('-$1,000.00', texto)
        self.assertIn('Cobrado neto (2 movimientos) $4,800.00', texto)

    def test_excel_con_montos_numericos(self):
        import openpyxl

        respuesta = self.client.get(reverse('reportes:pagos'), {**self._periodo(), 'formato': 'excel'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertRegex(respuesta['Content-Disposition'], r'filename="QKT_Pagos_\d{8}_\d{8}\.xlsx"')
        hoja = openpyxl.load_workbook(io.BytesIO(respuesta.content))['Pagos']
        self.assertEqual(hoja['I1'].value, 'Importe')
        self.assertEqual(sorted(c.value for c in hoja['I'][1:]), [-1000, 5800])
        self.assertEqual(hoja['I2'].number_format, '"$"#,##0.00;-"$"#,##0.00')
