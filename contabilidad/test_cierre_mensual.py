"""
Cierre mensual para el contador, con un febrero de 2026 armado a mano en una sola cuenta:
saldo inicial 1,000; un cobro de 11,600 (base 10,000), una compra de 2,320 (base 2,000) y 50 de intereses que
el banco abonó sin póliza. Saldo final 10,330; en libros 10,280. En el evento se reconocen 6,000 de ingreso.
"""
import io
import secrets
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pdfplumber
from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from comunicacion.models import ComunicacionCliente, Pendiente
from core_erp.test_utils import login_superuser_con_totp

from . import services_cierre as servicio
from .models import (
    CierreMensual,
    ConceptoDeclaracion,
    CuentaBancaria,
    CuentaContable,
    DeclaracionImpuesto,
    EstadoCuentaBancario,
    MovimientoContable,
    MovimientoEstadoCuenta,
    Poliza,
    UnidadNegocio,
)
from .services_estados_cuenta import generar_conciliacion_preliminar

D = Decimal
MEMORIA = {'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
           'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}
HOY = date(2026, 3, 3)


@override_settings(STORAGES=MEMORIA)
class BaseCierre(TestCase):

    def setUp(self):
        from facturacion.models import ConfiguracionContador
        self.usuario = User.objects.create_superuser('direccion', 'd@example.com', secrets.token_hex(8))
        self.contador = ConfiguracionContador.objects.create(nombre='Contador', email='contador@example.com')
        self.unidad = UnidadNegocio.objects.get(clave='QUINTA')
        CuentaBancaria.objects.all().update(activa=False)
        self.cuenta = CuentaBancaria.objects.create(
            nombre='Ingresos', banco='BBVA', clabe='012910001234567891', numero_cuenta='0123456789', unidad_negocio=self.unidad,
            cuenta_contable=CuentaContable.objects.get(codigo_sat='102.02.01'), saldo_inicial=D('1000'),
            fecha_saldo_inicial=date(2026, 1, 31))
        cobro = self.poliza(5, 'PAGO_CLIENTE', [('102.02.01', '11600', '0'), ('205.01', '0', '10000'),
                                                ('208.01', '0', '1600')])
        compra = self.poliza(12, 'COMPRA', [('601.02.05', '2000', '0'), ('108.01', '320', '0'),
                                            ('102.02.01', '0', '2320')])
        self.poliza(20, 'AJUSTE', [('205.01', '6000', '0'), ('401.01.01', '0', '6000')])
        self.estado = EstadoCuentaBancario.objects.create(
            cuenta_bancaria=self.cuenta, periodo_mes=2, periodo_anio=2026, formato='PDF', estado='PROCESADO',
            archivo=SimpleUploadedFile('e.pdf', b'%PDF-'), saldo_inicial_estado=D('1000'),
            saldo_final_estado=D('10330'), fecha_corte_real=date(2026, 2, 28))
        self.mov(5, 'SPEI RECIBIDO', abono='11600', poliza=cobro)
        self.mov(12, 'COMPRA HOME DEPOT', cargo='2320', poliza=compra)
        self.mov(28, 'INTERESES GANADOS', abono='50')
        hoy = patch('contabilidad.services_cierre.timezone.localdate', return_value=HOY)
        hoy.start()
        self.addCleanup(hoy.stop)

    def poliza(self, dia, origen, lineas, estado='APLICADA'):
        fecha = date(2026, 2, dia)
        p = Poliza.objects.create(tipo='D', folio=Poliza.siguiente_folio('D', fecha), fecha=fecha, concepto=origen,
                                  unidad_negocio=self.unidad, estado=estado, origen=origen, created_by=self.usuario)
        for cuenta, debe, haber in lineas:
            MovimientoContable.objects.create(poliza=p, cuenta=CuentaContable.objects.get(codigo_sat=cuenta),
                                              concepto=origen, debe=D(debe), haber=D(haber))
        return p

    def mov(self, dia, texto, cargo='0', abono='0', poliza=None):
        linea = poliza.movimientos.get(cuenta__codigo_sat='102.02.01') if poliza else None
        MovimientoEstadoCuenta.objects.create(estado_cuenta=self.estado, fecha=date(2026, 2, dia), descripcion=texto,
                                              cargo=D(cargo), abono=D(abono), movimiento_contable=linea)

    def cierre(self, **campos):
        return CierreMensual.objects.create(anio=2026, mes=2, **campos)

    def conciliar(self):
        generar_conciliacion_preliminar(self.estado)
        self.estado.refresh_from_db()


class DatosTest(BaseCierre):

    def test_cifras_de_cada_seccion(self):
        self.conciliar()
        d = servicio.armar(self.cierre())
        banco = d['cuentas'][0]
        self.assertEqual((banco['cargos'], banco['abonos'], banco['sin_poliza']), (D('2320'), D('11650'), 1))
        c = banco['conciliacion']['datos']
        self.assertEqual((c.saldo_segun_banco, c.saldo_segun_libros, c.abonos_banco_no_registrados, c.diferencia),
                         (D('10330'), D('10280'), D('50'), D('0')))
        self.assertEqual((d['total_debe'], d['total_haber'], len(d['polizas'])), (D('19920'), D('19920'), 3))
        r = d['resultado']
        self.assertEqual((r['ingresos'], r['egresos'], r['utilidad'], r['anticipos']),
                         (D('6000'), D('2000'), D('4000'), D('4000')))
        self.assertEqual(r['balanza_totales']['cargos'], r['balanza_totales']['abonos'])
        self.assertEqual((d['impuestos']['isr']['a_pagar'], d['impuestos']['iva']['a_cargo']),
                         (D('100.00'), D('1280.00')))

    def test_el_mes_y_el_acumulado_van_juntos(self):
        self.poliza(1, 'MANUAL', [('102.02.01', '500', '0'), ('401.01.01', '0', '500')])
        Poliza.objects.filter(origen='MANUAL').update(fecha=date(2026, 1, 15))
        ingresos = servicio.armar(self.cierre())['resultado']['secciones'][0]
        self.assertEqual((ingresos['mes'], ingresos['acumulado']), (D('6000'), D('6500')))
        self.assertEqual((ingresos['filas'][0]['mes'], ingresos['filas'][0]['acumulado']), (D('6000'), D('6500')))

    def test_facturas_la_nota_de_credito_resta(self):
        from comercial.models import Cliente
        from facturacion.models import SolicitudFactura
        cliente = Cliente.objects.create(nombre='Ana')
        comun = dict(cliente=cliente, rfc='XAXX010101000', razon_social='ANA', codigo_postal='97390',
                     regimen_fiscal='616', concepto='x', fecha_pago=date(2026, 2, 5))
        SolicitudFactura.objects.bulk_create([
            SolicitudFactura(monto=D('11600'), subtotal=D('10000'), iva=D('1600'), estado='FACTURADA', **comun),
            SolicitudFactura(monto=D('1160'), tipo_comprobante='E', **comun),  # sin desglose guardado
            SolicitudFactura(monto=D('999'), estado='CANCELADA', **comun)])
        f = servicio.armar(self.cierre())['facturas']
        self.assertEqual((f['totales']['base'], f['totales']['iva'], f['totales']['total']),
                         (D('9000'), D('1440'), D('10440')))
        self.assertEqual((f['timbradas'], f['pendientes']), (1, 1))


class EnvioTest(BaseCierre):

    def test_sin_conciliacion_o_sin_estado_no_sale(self):
        cierre = self.cierre()
        with self.assertRaisesMessage(servicio.CierreRechazado, 'falta generar la conciliación'):
            servicio.enviar(cierre, self.usuario, version_vista=0)
        self.estado.delete()
        with self.assertRaisesMessage(servicio.CierreRechazado, 'no ha llegado'):
            servicio.enviar(cierre, self.usuario, version_vista=0)
        self.assertEqual(mail.outbox, [])

    def test_un_mes_sin_terminar_no_sale(self):
        self.conciliar()
        with patch('contabilidad.services_cierre.timezone.localdate', return_value=date(2026, 2, 28)), \
                self.assertRaisesMessage(servicio.CierreRechazado, 'todavía no termina'):
            servicio.enviar(self.cierre(), self.usuario, version_vista=0)

    def test_sale_el_pdf_con_las_siete_secciones_y_queda_sellado(self):
        self.conciliar()
        cierre = self.cierre(notas='Revisar los <intereses> de febrero')
        self.assertEqual(servicio.enviar(cierre, self.usuario, version_vista=0), 'contador@example.com')
        correo, = mail.outbox
        self.assertEqual((correo.to, correo.subject), (['contador@example.com'], 'Cierre mensual de febrero 2026'))
        nombre, pdf, tipo = correo.attachments[0]
        self.assertEqual((nombre, tipo), ('QKT_CierreMensual_2026-02.pdf', 'application/pdf'))
        with pdfplumber.open(io.BytesIO(pdf)) as doc:
            texto = '\n'.join(p.extract_text() or '' for p in doc.pages)
        for parte in ('1. Estado de cuenta', '2. Movimientos contables', '3. Conciliación bancaria',
                      '4. Desglose de facturas de ingreso', '5. Propuesta de resultado contable', '6. ISR e IVA',
                      '7. Notas', 'Revisión del contador', 'Revisar los <intereses>', 'INTERESES GANADOS'):
            self.assertIn(parte, texto)
        cierre.refresh_from_db()
        self.assertEqual((cierre.estado, cierre.version, cierre.resumen['resultado']), ('ENVIADO', 1, '4000.00'))
        self.assertTrue(cierre.archivo)

    def test_doble_clic_envia_una_vez_y_reenviar_a_proposito_si_sale(self):
        self.conciliar()
        cierre = self.cierre()
        servicio.enviar(cierre, self.usuario, version_vista=0)
        with self.assertRaisesMessage(servicio.CierreRechazado, 'ya se envió'):
            servicio.enviar(cierre, self.usuario, version_vista=0)
        self.assertEqual(len(mail.outbox), 1)
        cierre.refresh_from_db()
        servicio.enviar(cierre, self.usuario, version_vista=1)
        self.assertEqual(mail.outbox[1].subject, 'Cierre mensual de febrero 2026 (actualizado)')

    def test_si_el_correo_falla_sigue_por_enviar_y_se_puede_reintentar(self):
        self.conciliar()
        cierre = self.cierre()
        with patch('django.core.mail.EmailMessage.send', side_effect=OSError('caído')), \
                self.assertRaises(servicio.CierreRechazado):
            servicio.enviar(cierre, self.usuario, version_vista=0)
        cierre.refresh_from_db()
        self.assertEqual((cierre.estado, ComunicacionCliente.objects.get().estado), ('BORRADOR', 'FALLIDO'))
        servicio.enviar(cierre, self.usuario, version_vista=cierre.version)
        self.assertEqual(len(mail.outbox), 1)


class SeguimientoTest(BaseCierre):

    def test_el_siguiente_cierre_muestra_la_comparacion(self):
        self.conciliar()
        febrero = self.cierre()
        servicio.enviar(febrero, self.usuario, version_vista=0)
        CierreMensual.objects.update(contador_ingresos=D('6000'), contador_egresos=D('1900'),
                                     observaciones_contador='La compra lleva activo')
        for importe, tipo in ((D('90'), 'NORMAL'), (D('15'), 'COMPLEMENTARIA')):
            decl = DeclaracionImpuesto.objects.create(rfc='X', ejercicio=2026, mes=2, estado='PAGADA', tipo=tipo)
            ConceptoDeclaracion.objects.create(declaracion=decl, impuesto='ISR_RESICO', a_pagar=importe)
        previo = servicio._mes_previo(2026, 3)
        self.assertEqual(previo['resultado'][-1], ('Resultado', D('4000.00'), D('4100.00'), D('-100.00')))
        self.assertEqual(previo['impuestos'][0], ('ISR RESICO a pagar', D('100.00'), D('105.00'), D('-5.00')))
        self.assertEqual(previo['observaciones'], 'La compra lleva activo')


class PreparacionTest(BaseCierre):

    def test_se_prepara_una_vez_y_el_envio_cierra_el_pendiente(self):
        cierre = servicio.preparar(HOY)
        self.assertEqual((cierre.anio, cierre.mes, mail.outbox), (2026, 2, []))
        pendiente = Pendiente.objects.get(clave_idempotencia='cierre_mensual:2026-02')
        self.assertIn('genera la conciliación de: Ingresos', pendiente.detalle)
        self.assertIsNone(servicio.preparar(HOY))
        self.conciliar()
        servicio.enviar(cierre, self.usuario, version_vista=0)
        pendiente.refresh_from_db()
        self.assertEqual(pendiente.estado, 'RESUELTO')

    def test_espera_a_que_esten_todas_las_cuentas(self):
        CuentaBancaria.objects.create(nombre='Egresos', banco='BBVA', clabe='012910001234567892',
                                      unidad_negocio=self.unidad,
                                      fecha_saldo_inicial=date(2026, 1, 1))
        self.assertIsNone(servicio.preparar(HOY))
        self.assertFalse(CierreMensual.objects.exists())


class AdminTest(BaseCierre):

    def setUp(self):
        super().setUp()
        self.obj = self.cierre()
        self.url = reverse('admin:contabilidad_cierremensual_change', args=[self.obj.pk])
        login_superuser_con_totp(self.client, self.usuario)

    def test_enviar_guarda_antes_las_notas(self):
        self.assertNotContains(self.client.get(self.url), 'name="_enviar"')
        self.conciliar()
        self.assertContains(self.client.get(self.url), 'name="_enviar"')
        r = self.client.post(self.url, {'notas': 'Nota de último momento', 'version': 0, '_enviar': '1'})
        self.assertRedirects(r, self.url)
        self.obj.refresh_from_db()
        self.assertEqual((self.obj.notas, self.obj.estado, len(mail.outbox)), ('Nota de último momento', 'ENVIADO', 1))
        self.assertContains(self.client.get(reverse('admin:contabilidad_cierremensual_changelist')), 'Sin respuesta')

    def test_guardar_no_envia(self):
        self.conciliar()
        self.client.post(self.url, {'notas': 'x', 'version': 0})
        self.assertEqual(mail.outbox, [])

    def test_alta_y_pdf(self):
        r = self.client.post(reverse('admin:contabilidad_cierremensual_add'), {'anio': 2026, 'mes': 1, 'notas': ''})
        self.assertEqual(r.status_code, 302)
        r = self.client.get(reverse('admin:contabilidad_cierremensual_pdf', args=[self.obj.pk]))
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_solo_direccion_envia_y_sin_permiso_no_ve_el_pdf(self):
        from django.contrib.auth.models import Permission
        self.conciliar()
        contador = User.objects.create_user('conta', is_staff=True)
        self.client.force_login(contador)
        pdf = reverse('admin:contabilidad_cierremensual_pdf', args=[self.obj.pk])
        self.assertEqual(self.client.get(pdf).status_code, 403)
        contador.user_permissions.add(*Permission.objects.filter(codename__in=('view_cierremensual',
                                                                               'change_cierremensual')))
        self.assertNotContains(self.client.get(self.url), 'name="_enviar"')
        self.assertEqual(self.client.post(self.url, {'notas': '', 'version': 0, '_enviar': '1'}).status_code, 403)
        self.assertEqual(mail.outbox, [])
