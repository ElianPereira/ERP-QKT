"""Compras pagadas en efectivo o por el dueño, arqueo de caja y Caja en el flujo de efectivo (Issue #541)."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Compra, Pago
from comunicacion.models import Pendiente
from core_erp.test_utils import login_superuser_con_totp

from .models import (
    ArqueoCaja,
    ConfiguracionContable,
    CuentaContable,
    EstadoCuentaBancario,
    MovimientoContable,
    MovimientoEstadoCuenta,
    Poliza,
)
from .services_caja import aplicar_arqueo, cancelar_arqueo, linea_resumen, saldo_caja
from .services_compras import ReapunteRechazado, cambiar_forma_pago
from .services_estados_cuenta import compras_candidatas
from .test_clasificacion_compras import ClasificacionBase
from .tests import _crear_cotizacion

D = Decimal
HOY = timezone.localdate()
AYER = HOY - timedelta(days=1)


class CajaBase(ClasificacionBase):
    def setUp(self):
        super().setUp()
        self.usuario = User.objects.create_superuser('direccion_caja', password='x')
        self.caja = ConfiguracionContable.obtener_cuenta('CAJA')
        self.aportaciones = CuentaContable.objects.create(
            codigo_sat='399.71', nombre='Aportaciones test', tipo='CAPITAL', naturaleza='A', nivel=3)
        self.retiros = CuentaContable.objects.create(
            codigo_sat='399.72', nombre='Retiros test', tipo='CAPITAL', naturaleza='A', nivel=3)
        for operacion, cuenta in [('APORTACIONES_DUENO', self.aportaciones), ('RETIROS_DUENO', self.retiros)]:
            ConfiguracionContable.objects.update_or_create(operacion=operacion, defaults={'cuenta': cuenta, 'activa': True})

    def _cobro_efectivo(self, monto='5000.00', fecha=None):
        cliente = Cliente.objects.create(nombre='Cliente Caja', tipo_persona='FISICA')
        cot = _crear_cotizacion(cliente, D('20000.00'))
        return Pago.objects.create(cotizacion=cot, monto=D(monto), metodo='EFECTIVO', fecha_pago=fecha or AYER,
                                   usuario=self.usuario)

    def _compra(self, total='1160.00', subtotal='1000.00', iva='160.00', fecha=None, **extra):
        extra.setdefault('uuid', str(uuid.uuid4()))
        return Compra.objects.create(
            proveedor=self.proveedor, proveedor_nombre=self.proveedor.nombre, subtotal=D(subtotal), iva=D(iva),
            total=D(total), fecha_emision=fecha or AYER, unidad_negocio=self.unidad, **extra)

    def _poliza(self, compra):
        return Poliza.objects.get(content_type=ContentType.objects.get_for_model(compra), object_id=compra.pk,
                                  origen='COMPRA')


class CompraEnEfectivoTest(CajaBase):
    def test_efectivo_sale_de_caja_y_no_del_banco(self):
        self._cobro_efectivo()
        compra = self._compra(forma_pago='EFECTIVO')
        self.assertIsNone(compra.cuenta_pago)
        poliza = self._poliza(compra)
        self.assertEqual(poliza.estado, 'APLICADA')
        self.assertTrue(poliza.movimientos.filter(cuenta=self.caja, haber=D('1160.00')).exists())
        self.assertTrue(poliza.movimientos.filter(cuenta=self.iva, debe=D('160.00')).exists())
        self.assertFalse(poliza.movimientos.filter(cuenta=self.cuenta_banco).exists())
        self.assertEqual(saldo_caja(), D('3840.00'))

    def test_pagado_por_el_dueno_es_aportacion(self):
        poliza = self._poliza(self._compra(forma_pago='DUENO'))
        self.assertEqual(poliza.estado, 'APLICADA')
        self.assertTrue(poliza.movimientos.filter(cuenta=self.aportaciones, haber=D('1160.00')).exists())

    def test_efectivo_arriba_de_2000_no_acredita_iva(self):
        self._cobro_efectivo()
        compra = self._compra(total='2320.00', subtotal='2000.00', iva='320.00', forma_pago='EFECTIVO')
        self.assertFalse(compra.es_deducible)
        poliza = self._poliza(compra)
        self.assertFalse(poliza.movimientos.filter(cuenta=self.iva).exists())
        self.assertTrue(poliza.movimientos.filter(debe=D('2320.00')).exclude(cuenta=self.caja).exists())

    def test_cfdi_con_forma_pago_01_nace_en_efectivo(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        xml = (b'<?xml version="1.0" encoding="UTF-8"?><cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" '
               b'Total="116.00" SubTotal="100.00" Fecha="2026-08-05T10:00:00" FormaPago="01">'
               b'<cfdi:Emisor Rfc="HIE010101AAA" Nombre="Hielera Test"/></cfdi:Comprobante>')
        almacen = {'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
                   'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}
        with override_settings(STORAGES=almacen):
            compra = Compra.objects.create(archivo_xml=SimpleUploadedFile('f.xml', xml), unidad_negocio=self.unidad)
        self.assertEqual(compra.forma_pago, 'EFECTIVO')
        self.assertIsNone(compra.cuenta_pago)

    def test_cargo_del_banco_no_empareja_una_compra_en_efectivo(self):
        self._compra(forma_pago='EFECTIVO')
        mov = MovimientoEstadoCuenta(fecha=AYER, descripcion='PAGO PROVEEDOR', cargo=D('1160.00'))
        self.assertEqual(compras_candidatas(mov, self.unidad), [])
        self.assertEqual(compras_candidatas(mov, self.unidad, cuenta_bancaria=self.cuenta_bancaria), [])

    def test_caja_negativa_avisa_a_direccion(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._compra(forma_pago='EFECTIVO')
        self.assertTrue(Pendiente.objects.filter(rol='DIRECCION', clave_idempotencia__startswith='caja_negativa:').exists())

    def test_efectivo_no_admite_cuenta_bancaria(self):
        compra = Compra(forma_pago='EFECTIVO', cuenta_pago=self.cuenta_bancaria, total=D('10'))
        with self.assertRaises(ValidationError):
            compra.clean()


class CambiarFormaPagoTest(CajaBase):
    def test_de_cuenta_a_efectivo_reescribe_la_poliza(self):
        self._cobro_efectivo()
        compra = self._compra()
        poliza = self._poliza(compra)
        folio = poliza.folio
        self.assertTrue(poliza.movimientos.filter(cuenta=self.cuenta_banco).exists())

        self.assertTrue(cambiar_forma_pago(compra, 'EFECTIVO', self.usuario))
        poliza.refresh_from_db()
        compra.refresh_from_db()
        self.assertEqual(poliza.folio, folio)
        self.assertIsNone(compra.cuenta_pago)
        self.assertFalse(poliza.movimientos.filter(cuenta=self.cuenta_banco).exists())
        self.assertTrue(poliza.movimientos.filter(cuenta=self.caja, haber=D('1160.00')).exists())
        self.assertTrue(poliza.esta_cuadrada)

    def test_vuelve_a_cuenta_y_recupera_iva_si_tiene_cfdi(self):
        self._cobro_efectivo()
        compra = self._compra(total='2320.00', subtotal='2000.00', iva='320.00', forma_pago='EFECTIVO')
        cambiar_forma_pago(compra, 'CUENTA', self.usuario, cuenta_bancaria=self.cuenta_bancaria)
        compra.refresh_from_db()
        self.assertTrue(compra.es_deducible)
        poliza = self._poliza(compra)
        self.assertTrue(poliza.movimientos.filter(cuenta=self.iva, debe=D('320.00')).exists())
        self.assertTrue(poliza.movimientos.filter(cuenta=self.cuenta_banco, haber=D('2320.00')).exists())

    def test_rechaza_si_la_linea_ya_esta_conciliada(self):
        compra = self._compra()
        linea = self._poliza(compra).movimientos.get(cuenta=self.cuenta_banco)
        estado = EstadoCuentaBancario.objects.create(
            cuenta_bancaria=self.cuenta_bancaria, banco='BBVA', periodo_mes=AYER.month, periodo_anio=AYER.year,
            formato='PDF', estado='PROCESADO', fecha_corte_real=AYER, saldo_inicial_estado=D('0'),
            saldo_final_estado=D('0'))
        MovimientoEstadoCuenta.objects.create(estado_cuenta=estado, fecha=AYER, descripcion='X', cargo=D('1160.00'),
                                              movimiento_contable=linea)
        with self.assertRaises(ReapunteRechazado):
            cambiar_forma_pago(compra, 'EFECTIVO', self.usuario)

    def test_rechaza_si_hay_arqueo_aplicado_despues(self):
        self._cobro_efectivo(fecha=AYER - timedelta(days=5))
        compra = self._compra(fecha=AYER - timedelta(days=2))
        arqueo = ArqueoCaja.objects.create(fecha=AYER, contado=D('5000.00'))
        aplicar_arqueo(arqueo, self.usuario)
        with self.assertRaises(ReapunteRechazado):
            cambiar_forma_pago(compra, 'EFECTIVO', self.usuario)

    def test_accion_del_admin(self):
        self._cobro_efectivo()
        compra = self._compra()
        login_superuser_con_totp(self.client, self.usuario)
        url = reverse('admin:comercial_compra_changelist')
        datos = {'action': 'cambiar_forma_pago', '_selected_action': [compra.pk]}
        respuesta = self.client.post(url, datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Cambiar forma de pago')
        compra.refresh_from_db()
        self.assertEqual(compra.forma_pago, 'CUENTA')
        self.client.post(url, {**datos, 'confirmar': 'si', 'forma': 'EFECTIVO'})
        compra.refresh_from_db()
        self.assertEqual(compra.forma_pago, 'EFECTIVO')


class ArqueoCajaTest(CajaBase):
    def setUp(self):
        super().setUp()
        self._cobro_efectivo(fecha=AYER - timedelta(days=3))  # Caja según libros: $5,000

    def test_faltante_se_asienta_al_aplicar(self):
        arqueo = ArqueoCaja.objects.create(fecha=AYER, contado=D('4800.00'), clasificacion='FALTANTE')
        self.assertEqual(arqueo.saldo_libros, D('5000.00'))
        self.assertEqual(arqueo.diferencia, D('-200.00'))
        self.assertIsNone(arqueo.poliza)  # en borrador no asienta nada

        aplicar_arqueo(arqueo, self.usuario)
        arqueo.refresh_from_db()
        self.assertEqual(arqueo.estado, 'APLICADO')
        faltantes = ConfiguracionContable.obtener_cuenta('FALTANTES_CAJA')
        self.assertEqual(faltantes.codigo_sat, '601.05.06')
        self.assertTrue(arqueo.poliza.movimientos.filter(cuenta=faltantes, debe=D('200.00')).exists())
        self.assertTrue(arqueo.poliza.movimientos.filter(cuenta=self.caja, haber=D('200.00')).exists())
        self.assertEqual(saldo_caja(AYER), D('4800.00'))

    def test_lo_que_ventas_no_ha_entregado_no_es_faltante(self):
        from unittest.mock import patch
        with patch('contabilidad.services_caja.efectivo_por_entregar', return_value=D('1000.00')):
            arqueo = ArqueoCaja.objects.create(fecha=AYER, contado=D('4000.00'))
        self.assertEqual(arqueo.por_entregar, D('1000.00'))
        self.assertEqual(arqueo.diferencia, D('0.00'))

    def test_sobrante_como_aportacion_del_dueno(self):
        arqueo = ArqueoCaja.objects.create(fecha=AYER, contado=D('5300.00'), clasificacion='APORTACION_DUENO')
        aplicar_arqueo(arqueo, self.usuario)
        arqueo.refresh_from_db()
        self.assertTrue(arqueo.poliza.movimientos.filter(cuenta=self.aportaciones, haber=D('300.00')).exists())
        self.assertEqual(saldo_caja(AYER), D('5300.00'))

    def test_clasificacion_incompatible_no_aplica(self):
        arqueo = ArqueoCaja.objects.create(fecha=AYER, contado=D('4800.00'), clasificacion='SOBRANTE')
        with self.assertRaises(ValidationError):
            aplicar_arqueo(arqueo, self.usuario)
        arqueo.refresh_from_db()
        self.assertEqual(arqueo.estado, 'BORRADOR')

    def test_sin_diferencia_no_genera_poliza(self):
        arqueo = aplicar_arqueo(ArqueoCaja.objects.create(fecha=AYER, contado=D('5000.00')), self.usuario)
        self.assertEqual(arqueo.estado, 'APLICADO')
        self.assertIsNone(arqueo.poliza)

    def test_solo_direccion_aplica(self):
        staff = User.objects.create_user('encargado_caja', password='x', is_staff=True)
        arqueo = ArqueoCaja.objects.create(fecha=AYER, contado=D('5000.00'))
        with self.assertRaises(PermissionDenied):
            aplicar_arqueo(arqueo, staff)

    def test_no_aplica_un_arqueo_anterior_a_otro_aplicado(self):
        aplicar_arqueo(ArqueoCaja.objects.create(fecha=AYER, contado=D('5000.00')), self.usuario)
        viejo = ArqueoCaja.objects.create(fecha=AYER - timedelta(days=1), contado=D('5000.00'))
        with self.assertRaises(ValidationError):
            aplicar_arqueo(viejo, self.usuario)

    def test_cancelar_cancela_la_poliza(self):
        arqueo = aplicar_arqueo(ArqueoCaja.objects.create(fecha=AYER, contado=D('4800.00'),
                                                          clasificacion='RETIRO_DUENO'), self.usuario)
        cancelar_arqueo(arqueo, self.usuario, 'Se contó mal')
        arqueo.refresh_from_db()
        self.assertEqual(arqueo.estado, 'CANCELADO')
        self.assertEqual(arqueo.poliza.estado, 'CANCELADA')
        self.assertEqual(saldo_caja(AYER), D('5000.00'))

    def test_desglose_calcula_el_contado_en_el_admin(self):
        login_superuser_con_totp(self.client, self.usuario)
        respuesta = self.client.post(reverse('admin:contabilidad_arqueocaja_add'), {
            'fecha': AYER.strftime('%d/%m/%Y'), 'contado': '', 'den_1000': '4', 'den_500': '1', 'den_0_50': '2',
            'clasificacion': '', 'notas': '',
        })
        self.assertEqual(respuesta.status_code, 302, getattr(respuesta, 'context', None)
                         and respuesta.context['adminform'].form.errors)
        arqueo = ArqueoCaja.objects.get()
        self.assertEqual(arqueo.contado, D('4501.00'))
        self.assertEqual(arqueo.desglose, {'1000': 4, '500': 1, '0.50': 2})
        self.assertEqual(arqueo.created_by, self.usuario)

    def test_lista_y_formulario_cargan(self):
        ArqueoCaja.objects.create(fecha=AYER, contado=D('4800.00'))
        login_superuser_con_totp(self.client, self.usuario)
        self.assertEqual(self.client.get(reverse('admin:contabilidad_arqueocaja_changelist')).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin:contabilidad_arqueocaja_add')).status_code, 200)

    def test_resumen_pide_arqueo_si_no_hay_ninguno(self):
        linea = linea_resumen(HOY)
        self.assertIn('Efectivo en caja según libros: $5,000.00', linea)
        self.assertIn('sin arqueos todavía', linea)
        self.assertTrue(Pendiente.objects.filter(rol='DIRECCION', clave_idempotencia__startswith='arqueo_caja:').exists())

    def test_resumen_no_pide_arqueo_reciente(self):
        aplicar_arqueo(ArqueoCaja.objects.create(fecha=AYER, contado=D('5000.00')), self.usuario)
        linea = linea_resumen(HOY)
        self.assertIn('último arqueo hace 1 días', linea)
        self.assertFalse(Pendiente.objects.filter(clave_idempotencia__startswith='arqueo_caja:').exists())


class FlujoConCajaTest(CajaBase):
    def test_caja_aparece_y_el_deposito_al_banco_es_traspaso(self):
        from reportes.services.finanzas import FlujoEfectivoService

        self._cobro_efectivo(fecha=AYER - timedelta(days=2))
        deposito = Poliza.objects.create(tipo='D', folio=999, fecha=AYER, concepto='Depósito de efectivo',
                                         unidad_negocio=self.unidad, estado='APLICADA', origen='BANCO',
                                         created_by=self.usuario)
        MovimientoContable.objects.create(poliza=deposito, cuenta=self.cuenta_banco, debe=D('5000.00'), haber=D('0'))
        MovimientoContable.objects.create(poliza=deposito, cuenta=self.caja, debe=D('0'), haber=D('5000.00'))

        datos = FlujoEfectivoService.generar(AYER - timedelta(days=10), HOY)
        caja = next(c for c in datos['cuentas'] if c['nombre'] == 'Caja (efectivo)')
        self.assertEqual(caja['entradas'], D('5000.00'))
        self.assertEqual(caja['traspasos_salidas'], D('5000.00'))
        self.assertEqual(caja['saldo_final'], D('0.00'))
        self.assertEqual(datos['entradas'], D('5000.00'))  # el depósito no cuenta como otra entrada
        self.assertEqual(datos['traspasos'], D('0.00'))
