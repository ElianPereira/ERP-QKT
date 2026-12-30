"""Personal eventual de eventos: cálculo, pasos, pago por BBVA, cuotas, pólizas y permisos."""
import io
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from comercial.admin_pedidos import panel_utilidad
from comercial.models import Cliente, Cotizacion
from comercial.services_pedidos import utilidad_venta
from comunicacion.models import Pendiente
from contabilidad.models import (
    ConfiguracionContable,
    CuentaBancaria,
    CuentaContable,
    EstadoCuentaBancario,
    MovimientoEstadoCuenta,
    Poliza,
    UnidadNegocio,
)
from contabilidad.services_estados_cuenta import _emparejar_automaticamente
from contabilidad.signals import poliza_de_nomina
from core_erp.test_utils import login_superuser_con_totp
from facturacion.models import ConfiguracionContador
from reportes.services.comercial import RentabilidadEventosService

from . import services_eventuales as svc
from .calculo_eventuales import calcular, mover_habiles, tasa_cesantia, tipo_de_jornada
from .models import CuotaEventual, Empleado, TurnoEvento, ValoresEventuales

STORAGE = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
VALORES = ValoresEventuales(
    vigente_desde=date(2027, 1, 1), salario_minimo=D('348.12'), salario_minimo_velador=D('360.65'),
    uma=D('117.31'), prima_riesgo=D('0.0113065'), impuesto_estatal=D('0.0375'))
SABADO, DOMINGO = date(2027, 1, 9), date(2027, 1, 10)
CLABE = '012910004895703146'
PDF = b'%PDF-1.4 prueba'


def h(dia, hora, minuto=0):
    return timezone.make_aware(datetime(dia.year, dia.month, dia.day, hora, minuto))


class CalculoTest(SimpleTestCase):
    def test_limpieza_y_seguridad_sabado_y_domingo(self):
        """Ocho horas de día con el salario mínimo de 2027: las cifras acordadas con el propietario."""
        casos = [('348.12', SABADO, '434.75', '105.11', '16.30', '556.16'),
                 ('348.12', DOMINGO, '521.78', '127.14', '19.57', '668.49'),
                 ('360.65', SABADO, '450.40', '108.23', '16.89', '575.52'),
                 ('360.65', DOMINGO, '540.56', '131.04', '20.27', '691.87')]
        for salario, dia, neto, cuotas, estatal, costo in casos:
            with self.subTest(salario=salario, dia=dia):
                c = calcular(D(salario), h(dia, 9), h(dia, 17), VALORES)
                self.assertAlmostEqual(c.neto, D(neto), delta=D('0.01'))
                self.assertAlmostEqual(c.imss + c.rcv_infonavit, D(cuotas), delta=D('0.02'))
                self.assertAlmostEqual(c.impuesto_estatal, D(estatal), delta=D('0.01'))
                self.assertAlmostEqual(c.costo, D(costo), delta=D('0.02'))
                self.assertEqual(c.costo, c.bruto + c.imss + c.rcv_infonavit + c.impuesto_estatal)

    def test_jornadas(self):
        self.assertEqual(tipo_de_jornada(h(SABADO, 9), h(SABADO, 17)), 'DIURNA')
        self.assertEqual(tipo_de_jornada(h(SABADO, 16), h(SABADO, 23)), 'MIXTA')
        self.assertEqual(tipo_de_jornada(h(SABADO, 18), h(DOMINGO, 1)), 'NOCTURNA')
        self.assertEqual(tipo_de_jornada(h(DOMINGO, 1), h(DOMINGO, 3)), 'NOCTURNA')

    def test_horas_extra_al_doble_segun_la_jornada(self):
        dia = calcular(D('348.12'), h(SABADO, 8), h(SABADO, 18), VALORES)
        self.assertEqual((dia.horas_extra, dia.extra), (D('2.00'), D('174.06')))
        noche = calcular(D('348.12'), h(SABADO, 18), h(DOMINGO, 2), VALORES)
        self.assertEqual((noche.horas_extra, noche.extra), (D('1.00'), D('99.46')))
        self.assertEqual(noche.dias_imss, 2)

    def test_mas_de_doce_horas_no_se_permite(self):
        with self.assertRaises(ValidationError):
            calcular(D('348.12'), h(SABADO, 8), h(SABADO, 20, 30), VALORES)

    def test_isr_baja_lo_que_recibe_no_lo_que_cuesta(self):
        sin, con = (calcular(D('400'), h(SABADO, 9), h(SABADO, 17), VALORES, isr=D(i)) for i in ('0', '20'))
        self.assertEqual(sin.neto - con.neto, D('20.00'))
        self.assertEqual(sin.costo, con.costo)

    def test_cesantia_por_renglon_y_anio(self):
        uma, minimo = D('100'), D('90')
        self.assertEqual(tasa_cesantia(2027, D('90'), uma, minimo), D('0.0315'))
        self.assertEqual(tasa_cesantia(2027, D('150'), uma, minimo), D('0.03807'))
        self.assertEqual(tasa_cesantia(2027, D('151'), uma, minimo), D('0.05276'))
        self.assertEqual(tasa_cesantia(2027, D('500'), uma, minimo), D('0.08603'))
        self.assertAlmostEqual(tasa_cesantia(2028, D('500'), uma, minimo), D('0.09694'), delta=D('0.00001'))
        self.assertEqual(tasa_cesantia(2035, D('500'), uma, minimo), D('0.11875'))

    def test_dias_habiles_saltan_fin_de_semana_y_feriados(self):
        self.assertEqual(mover_habiles(date(2027, 1, 9), -1), date(2027, 1, 8))
        self.assertEqual(mover_habiles(date(2027, 1, 2), -1), date(2026, 12, 31))   # 1 de enero
        self.assertEqual(mover_habiles(date(2027, 1, 30), 1), date(2027, 2, 2))     # primer lunes de febrero


@override_settings(STORAGES=STORAGE)
class BaseEventuales(TestCase):
    def setUp(self):
        self.hoy = timezone.localdate()
        self.ayer = self.hoy - timedelta(days=1)
        self.dir = User.objects.create_superuser('direccion', 'd@example.com', 'x' * 20)
        self.cot = self.venta(self.ayer)
        self.ana, self.beto = self.persona('Ana'), self.persona('Beto')
        self.unidad = UnidadNegocio.objects.get(clave='QUINTA')
        self.banco = CuentaBancaria.objects.create(
            nombre='Egresos', banco='BBVA', clabe='012345678901234777', unidad_negocio=self.unidad,
            cuenta_contable=CuentaContable.objects.get(codigo_sat='102.02.01'))

    def venta(self, fecha, estado='CONFIRMADA'):
        cliente = Cliente.objects.create(nombre='Cliente', telefono='9997654321')
        cot = Cotizacion.objects.create(cliente=cliente, nombre_evento='Boda', incluye_refrescos=False,
                                        fecha_evento=self.hoy + timedelta(days=60))
        Cotizacion.objects.filter(pk=cot.pk).update(fecha_evento=fecha, estado=estado)
        cot.refresh_from_db()
        return cot

    def persona(self, nombre, **extra):
        datos = dict(nombre=nombre, nombre_legal=f'{nombre} Pech Can', puesto='STAFF', contratacion='EVENTUAL',
                     curp='HEGG560427MVZRRL04', rfc='HEGG560427AB1', nss='12345678903', clabe=CLABE, banco='BBVA',
                     calle_numero='Calle 1', colonia='Centro', codigo_postal='97390', municipio='Umán',
                     tipo_identificacion='INE', numero_identificacion='1234567890123')
        return Empleado.objects.create(**{**datos, **extra})

    def turno(self, empleado=None, cot=None, dia=None, **extra):
        dia = dia or self.ayer
        datos = dict(cotizacion=cot or self.cot, empleado=empleado or self.ana, actividad='LIMPIEZA',
                     inicio=h(dia, 9), fin=h(dia, 17), salario_diario=D('348.12'))
        return svc.guardar_turno(TurnoEvento(**{**datos, **extra}), self.dir)

    def asistio(self, turno, **extra):
        return svc.confirmar_asistencia(turno, self.dir, turno.inicio, turno.fin, **extra)

    def pagado(self, *turnos, **extra):
        d = svc.preparar_dispersion([self.asistio(t) for t in turnos], self.banco, self.dir)
        return svc.registrar_pago(d, self.dir, fecha=self.hoy, **extra)


class TurnoTest(BaseEventuales):
    def test_no_menos_del_minimo_de_su_actividad(self):
        with self.assertRaisesMessage(ValidationError, '360.65'):
            self.turno(actividad='SEGURIDAD')
        self.turno(actividad='SEGURIDAD', salario_diario=D('360.65'))

    def test_pasadia_opcional_y_con_su_costo_ligado(self):
        cot = self.venta(self.ayer)
        Cotizacion.objects.filter(pk=cot.pk).update(tipo_servicio='PASADIA')
        cot = Cotizacion.objects.get(pk=cot.pk)
        svc.revisar(self.hoy)
        self.assertFalse(Pendiente.objects.exists())  # sin personal no se pide nada
        sin = utilidad_venta(cot)
        self.assertEqual(sin['personal'], D('0'))
        t = self.turno(cot=cot)
        cot = Cotizacion.objects.get(pk=cot.pk)
        con = utilidad_venta(cot)
        self.assertEqual(con['personal'], t.costo)
        self.assertEqual(sin['queda'] - con['queda'], t.costo)
        self.assertIn(reverse('eventuales:evento', args=[cot.pk]), panel_utilidad(cot))
        html = render_to_string('nomina/pdf_contrato_eventual.html', {'turno': t, 'e': t.empleado, 'folio': 'COT-1'})
        self.assertIn('únicamente para la pasadía COT-1', html)

    def test_un_fijo_no_se_contrata_por_evento(self):
        with self.assertRaisesMessage(ValidationError, 'empleado fijo'):
            self.turno(self.persona('Fijo', contratacion='FIJO'))

    def test_no_se_duplica_ni_se_encima(self):
        self.turno()
        with self.assertRaisesMessage(ValidationError, 'ya está en este servicio'):
            self.turno()
        with self.assertRaisesMessage(ValidationError, 'otro turno a esa hora'):
            self.turno(cot=self.venta(self.ayer), inicio=h(self.ayer, 16), fin=h(self.ayer, 20))

    def test_solo_ventas_confirmadas_y_fecha_cercana(self):
        with self.assertRaises(ValidationError):
            self.turno(cot=self.venta(self.hoy, estado='COTIZADA'))
        with self.assertRaisesMessage(ValidationError, 'lejos'):
            self.turno(dia=self.hoy + timedelta(days=30))

    def test_cuanto_quiero_que_reciba(self):
        for objetivo in ('450.00', '475.00', '550.00', '600.01'):
            salario = svc.salario_para_recibir(D(objetivo), 'LIMPIEZA', h(SABADO, 9), h(SABADO, 17))
            neto = calcular(salario, h(SABADO, 9), h(SABADO, 17), VALORES).neto
            self.assertTrue(D(objetivo) <= neto <= D(objetivo) + D('0.02'), (objetivo, neto))
        with self.assertRaisesMessage(ValidationError, 'Lo mínimo'):
            svc.salario_para_recibir(D('300'), 'LIMPIEZA', h(SABADO, 9), h(SABADO, 17))

    def test_quitar_y_no_asistio(self):
        t = self.turno()
        svc.cancelar_turno(t, self.dir)
        self.assertEqual(TurnoEvento.objects.get(pk=t.pk).estado, 'CANCELADO')
        t = self.turno()
        svc.registrar_alta(t, self.dir, self.ayer)
        with self.assertRaisesMessage(ValidationError, 'No asistió'):
            svc.cancelar_turno(t, self.dir)
        t = svc.marcar_no_asistio(t, self.dir)
        self.assertEqual((t.neto, t.isr), (D('0'), D('0')))
        self.assertGreater(t.costo, 0)  # el alta ya presentada sí cuesta
        self.assertEqual(svc.siguiente(t).clave, 'baja')

    def test_no_asistio_sin_alta_no_deja_nada_por_hacer(self):
        t = svc.marcar_no_asistio(self.turno(), self.dir)
        self.assertEqual(t.costo, D('0'))
        self.assertIsNone(svc.siguiente(t))


class PasosTest(BaseEventuales):
    def test_recorrido_completo(self):
        self.ana.nss = ''
        self.ana.save()
        t = self.turno()
        self.assertEqual(svc.siguiente(t).clave, 'datos')
        self.assertIn('NSS', svc.siguiente(t).detalle)
        with self.assertRaisesMessage(ValidationError, 'NSS'):
            svc.registrar_alta(t, self.dir, self.ayer)
        self.ana.nss = '12345678903'
        svc.guardar_persona(self.ana, self.dir)
        t.empleado.refresh_from_db()
        orden = []
        t = svc.registrar_alta(t, self.dir, self.ayer)
        orden.append(svc.siguiente(t).clave)
        t = svc.registrar_contrato(t, self.dir, self.ayer)
        orden.append(svc.siguiente(t).clave)
        t = self.asistio(t)
        orden.append(svc.siguiente(t).clave)
        d = svc.preparar_dispersion([t], self.banco, self.dir)
        svc.registrar_pago(d, self.dir, fecha=self.hoy)
        t = TurnoEvento.objects.get(pk=t.pk)
        orden.append(svc.siguiente(t).clave)
        t = svc.registrar_baja(t, self.dir, self.hoy)
        orden.append(svc.siguiente(t).clave)
        t = svc.registrar_cfdi(t, self.dir, self.hoy)
        self.assertEqual(orden, ['contrato', 'asistencia', 'pago', 'baja', 'cfdi'])
        self.assertIsNone(svc.siguiente(t))
        self.assertEqual(svc.turnos_abiertos(), [])

    def test_antes_del_evento_no_se_confirma_ni_se_da_de_baja(self):
        manana = self.hoy + timedelta(days=1)
        t = svc.registrar_alta(self.turno(cot=self.venta(manana), dia=manana), self.dir, self.hoy)
        with self.assertRaises(ValidationError):
            self.asistio(t)
        with self.assertRaises(ValidationError):
            svc.registrar_baja(t, self.dir, self.hoy)
        with self.assertRaisesMessage(ValidationError, 'futura'):
            svc.registrar_contrato(t, self.dir, manana)

    def test_avisos_una_vez_y_se_cierran_al_hacerlo(self):
        t = self.turno()
        svc.revisar()
        svc.revisar()
        avisos = Pendiente.objects.filter(clave_idempotencia__startswith=f'eventual:{t.pk}:')
        self.assertEqual([(p.severidad, p.estado) for p in avisos], [('URGENTE', 'ABIERTO')])
        self.assertIn('alta', avisos[0].titulo)
        for dato in (self.ana.curp, self.ana.nss, CLABE):
            self.assertNotIn(dato, avisos[0].titulo + avisos[0].detalle)
        svc.registrar_alta(t, self.dir, self.ayer)
        avisos[0].refresh_from_db()
        self.assertEqual(Pendiente.objects.get(pk=avisos[0].pk).estado, 'RESUELTO')


class PagoTest(BaseEventuales):
    def test_poliza_cuadra_y_va_a_costo_del_evento(self):
        a, b = self.turno(), self.turno(self.beto)
        a = self.asistio(a, isr=D('10.00'))
        d = svc.preparar_dispersion([a, self.asistio(b)], self.banco, self.dir)
        self.assertEqual(d.total, a.neto + b.neto)
        self.assertIsNone(poliza_de_nomina(d))
        d = svc.registrar_pago(d, self.dir, fecha=self.hoy, referencia='F1')
        p = poliza_de_nomina(d)
        self.assertEqual((p.tipo, p.origen, p.fecha), ('E', 'NOMINA', self.hoy))
        movs = list(p.movimientos.all())
        self.assertEqual(sum(m.debe for m in movs), sum(m.haber for m in movs))
        self.assertEqual({m.cuenta.codigo_sat for m in movs if m.debe}, {'501.07'})
        self.assertEqual({m.cuenta.codigo_sat: m.haber for m in movs if m.haber},
                         {'208.02': D('10.00'), '102.02.01': d.total})

    def test_se_concilia_solo_con_el_estado_de_cuenta(self):
        estado = EstadoCuentaBancario.objects.create(
            cuenta_bancaria=self.banco, periodo_mes=self.hoy.month, periodo_anio=self.hoy.year,
            archivo=SimpleUploadedFile('e.pdf', PDF))
        for cargos, renglones in (('UNO', 1), ('POR_PERSONA', 2)):
            with self.subTest(cargos=cargos):
                cot = self.venta(self.ayer)
                TurnoEvento.objects.filter(estado='ACTIVO').update(inicio=h(date(2026, 1, 1), 9),
                                                                   fin=h(date(2026, 1, 1), 17))
                d = self.pagado(self.turno(cot=cot), self.turno(self.beto, cot=cot, fin=h(self.ayer, 18)),
                                cargos=cargos)
                banco = [m for m in poliza_de_nomina(d).movimientos.all() if m.cuenta.codigo_sat == '102.02.01']
                self.assertEqual(len(banco), renglones)
                self.assertEqual(sum(m.haber for m in banco), d.total)
                for m in banco:
                    MovimientoEstadoCuenta.objects.create(estado_cuenta=estado, fecha=self.hoy, descripcion='NOMINA',
                                                          cargo=m.haber)
                _emparejar_automaticamente(estado)
                self.assertFalse(estado.movimientos.filter(movimiento_contable__isnull=True).exists())
                with self.assertRaisesMessage(ValidationError, 'estado de cuenta'):
                    svc.cancelar_dispersion(d, self.dir)

    def test_sin_cuenta_contable_no_queda_registrado(self):
        ConfiguracionContable.objects.filter(operacion='COSTO_PERSONAL_EVENTOS').delete()
        d = svc.preparar_dispersion([self.asistio(self.turno())], self.banco, self.dir)
        with self.assertRaisesMessage(ValidationError, 'póliza'):
            svc.registrar_pago(d, self.dir, fecha=self.hoy)
        d.refresh_from_db()
        self.assertEqual(d.estado, 'PREPARADA')
        self.assertFalse(Poliza.objects.filter(origen='NOMINA').exists())

    def test_cancelar_libera_a_las_personas_y_cancela_la_poliza(self):
        t = self.turno()
        d = self.pagado(t)
        with self.assertRaises(ValidationError):
            svc.registrar_pago(d, self.dir, fecha=self.hoy)
        with self.assertRaisesMessage(ValidationError, 'ya está en un pago'):
            svc.guardar_turno(TurnoEvento.objects.get(pk=t.pk), self.dir)
        svc.cancelar_dispersion(d, self.dir)
        self.assertIsNone(poliza_de_nomina(d))
        self.assertIsNotNone(poliza_de_nomina(d, estado='CANCELADA'))
        self.assertEqual(list(svc.turnos_por_pagar()), [t])
        nueva = svc.preparar_dispersion(svc.turnos_por_pagar(), self.banco, self.dir)
        svc.registrar_pago(nueva, self.dir, fecha=self.hoy)
        self.assertIsNotNone(poliza_de_nomina(nueva))

    def test_nadie_se_paga_dos_veces_ni_sin_asistencia_ni_sin_clabe(self):
        t = self.turno()
        with self.assertRaises(ValidationError):
            svc.preparar_dispersion([t], self.banco, self.dir)
        t = self.asistio(t)
        svc.preparar_dispersion([t], self.banco, self.dir)
        with self.assertRaises(ValidationError):
            svc.preparar_dispersion([t], self.banco, self.dir)
        b = self.asistio(self.turno(self.beto))
        Empleado.objects.filter(pk=self.beto.pk).update(clabe='')
        with self.assertRaisesMessage(ValidationError, 'CLABE'):
            svc.preparar_dispersion([b], self.banco, self.dir)

    def test_solo_direccion_paga(self):
        otro = User.objects.create_user('otra', password='x' * 20, is_staff=True)
        t = self.asistio(self.turno())
        with self.assertRaises(PermissionDenied):
            svc.preparar_dispersion([t], self.banco, otro)

    def test_el_costo_llega_a_la_venta_y_a_rentabilidad(self):
        t = self.turno()
        u = utilidad_venta(self.cot)
        self.assertEqual(u['personal'], t.costo)
        self.assertEqual(u['comprobado'], D('0'))
        self.assertEqual(u['queda'], u['venta'] - t.costo)
        r = RentabilidadEventosService.generar(self.ayer, self.ayer)
        self.assertEqual(r['totales']['personal'], t.costo)
        self.assertEqual(r['utilidad_neta'], r['totales']['base'] - t.costo)


class CuotasTest(BaseEventuales):
    def test_estimado_por_mes_y_bimestre_y_pago(self):
        t = svc.registrar_alta(self.turno(), self.dir, self.ayer)
        self.turno(self.beto)  # sin alta: no genera cuota del IMSS
        svc.actualizar_cuotas()
        mes = self.ayer.month
        imss = CuotaEventual.objects.get(tipo='IMSS')
        self.assertEqual((imss.anio, imss.mes, imss.estimado), (self.ayer.year, mes, t.imss))
        self.assertEqual(CuotaEventual.objects.get(tipo='RCV').mes, mes + mes % 2)
        self.assertEqual(CuotaEventual.objects.get(tipo='ESTATAL').estimado, t.impuesto_estatal * 2)
        imss = svc.pagar_cuota(imss, self.dir, importe=D('80.50'), fecha=self.hoy, cuenta=self.banco)
        movs = {m.cuenta.codigo_sat: (m.debe, m.haber) for m in poliza_de_nomina(imss).movimientos.all()}
        self.assertEqual(movs, {'501.08': (D('80.50'), D('0')), '102.02.01': (D('0'), D('80.50'))})
        svc.cancelar_pago_cuota(imss, self.dir)
        self.assertIsNone(poliza_de_nomina(imss))
        svc.actualizar_cuotas()
        self.assertEqual(CuotaEventual.objects.get(pk=imss.pk).estado, 'PENDIENTE')

    def test_vence_el_17_o_el_siguiente_habil(self):
        self.assertEqual(svc.limite_cuota(CuotaEventual(tipo='IMSS', anio=2026, mes=12)), date(2027, 1, 18))
        self.assertEqual(svc.limite_cuota(CuotaEventual(tipo='IMSS', anio=2027, mes=1)), date(2027, 2, 17))


class PantallasTest(BaseEventuales):
    def setUp(self):
        super().setUp()
        login_superuser_con_totp(self.client, self.dir)
        ConfiguracionContador.objects.create(nombre='Conta', email='conta@example.com', telefono_whatsapp='1')

    def accion(self, turno, accion, **datos):
        return self.client.post(reverse('eventuales:accion', args=[turno.pk, accion]), datos, follow=True)

    def test_de_principio_a_fin(self):
        r = self.client.post(reverse('eventuales:evento', args=[self.cot.pk]), {
            'empleado': self.ana.pk, 'actividad': 'LIMPIEZA', 'fecha': self.ayer, 'entrada': '18:00',
            'salida': '01:00', 'recibe': '600'}, follow=True)
        self.assertContains(r, 'Registrar alta')
        t = TurnoEvento.objects.get()
        self.assertEqual(timezone.localtime(t.fin).date(), self.hoy)
        self.assertGreaterEqual(t.neto, D('600'))
        with mock.patch('django.utils.timezone.now', return_value=t.fin + timedelta(hours=1)):
            self.accion(t, 'enviar-alta')
            self.assertEqual(mail.outbox[0].to, ['conta@example.com'])
            hoja = load_workbook(io.BytesIO(mail.outbox[0].attachments[0][1])).active
            self.assertEqual([c.value for c in hoja[2]][:3], ['Ana Pech Can', self.ana.curp, self.ana.nss])
            self.assertNotIn(self.ana.curp, mail.outbox[0].body)
            acuse = SimpleUploadedFile('PECH CAN ANA.pdf', PDF)
            self.accion(t, 'alta', fecha=self.ayer, archivo=acuse)
            self.accion(t, 'contrato', fecha=self.ayer)
            self.accion(t, 'asistencia', fecha=self.ayer, entrada='18:00', salida='02:00')
            t.refresh_from_db()
            self.assertNotIn('PECH', t.alta_acuse.name)
            self.assertEqual((t.asistencia_confirmada, t.horas_extra), (True, D('1.00')))
            r = self.client.post(reverse('eventuales:pagos'), {'turno': t.pk, 'cuenta': self.banco.pk}, follow=True)
            self.assertContains(r, CLABE)
            t.refresh_from_db()
            url = reverse('eventuales:pago', args=[t.dispersion_id])
            libro = load_workbook(io.BytesIO(self.client.get(f'{url}excel/').content))
            self.assertEqual(libro.active['D2'].value, CLABE)
            r = self.client.post(url, {'fecha_pago': self.hoy, 'cargos': 'UNO', 'referencia': 'ABC'}, follow=True)
            self.assertContains(r, 'Pago registrado y contabilizado')
            self.accion(t, 'baja', fecha=self.hoy)
            self.accion(t, 'cfdi', fecha=self.hoy, archivo=SimpleUploadedFile('n.xml', b'<?xml version="1.0"?><a/>'))
        t.refresh_from_db()
        self.assertIsNone(svc.siguiente(t))
        login_superuser_con_totp(self.client, self.dir)  # la sesión se guardó con la hora simulada
        for nombre in ('inicio', 'pagos', 'cuotas', 'persona_nueva'):
            self.assertEqual(self.client.get(reverse(f'eventuales:{nombre}')).status_code, 200)

    def test_los_cuidados_estan_en_un_signo_de_ayuda_junto_a_su_boton(self):
        def revisar(botones, nombre, *args):
            r = self.client.get(reverse(f'eventuales:{nombre}', args=args))
            for boton in botones:
                self.assertContains(r, f'aria-label="Ayuda: {boton}"')

        turno = self.turno()
        revisar(['Agregar', 'Enviar datos al contador', 'Registrar alta', 'Abrir contrato', 'Quitar'],
                'evento', turno.cotizacion_id)
        self.assertContains(self.client.get(reverse('eventuales:evento', args=[turno.cotizacion_id])),
                            f'${turno.costo - turno.neto - turno.impuesto_estatal}')  # con centavos
        self.asistio(turno)
        revisar(['Preparar pago'], 'pagos')
        turno.refresh_from_db()
        revisar(['Ya pagué: registrar'], 'pago', svc.preparar_dispersion([turno], self.banco, self.dir).pk)
        svc.registrar_alta(turno, self.dir, self.ayer)
        svc.actualizar_cuotas(self.hoy)
        revisar(['Registrar pago'], 'cuotas')

    def test_archivo_disfrazado_no_entra(self):
        t = self.turno()
        r = self.accion(t, 'alta', fecha=self.ayer, archivo=SimpleUploadedFile('a.pdf', b'<html>'))
        self.assertContains(r, 'Formato no válido')
        self.assertIsNone(TurnoEvento.objects.get(pk=t.pk).alta_presentada)

    def test_documentos(self):
        t = self.asistio(self.turno())
        for tipo in ('contrato', 'recibo'):
            r = self.client.get(reverse('eventuales:documento', args=[t.pk, tipo]))
            self.assertTrue(r.content.startswith(b'%PDF'), tipo)

    def test_alta_de_persona_sin_repetir_el_dato_en_el_error(self):
        url = reverse('eventuales:persona_nueva') + f'?evento={self.cot.pk}'
        r = self.client.post(url, {'nombre': 'Caro', 'puesto': 'STAFF', 'clabe': '012910004895703140'})
        self.assertFalse(Empleado.objects.filter(nombre='Caro').exists())
        self.assertNotIn('012910004895703140', str(r.context['form'].errors))
        r = self.client.post(url, {'nombre': 'Caro', 'puesto': 'STAFF'})
        caro = Empleado.objects.get(nombre='Caro')
        self.assertEqual(caro.contratacion, 'EVENTUAL')
        self.assertRedirects(r, reverse('eventuales:evento', args=[self.cot.pk]) + f'?persona={caro.pk}')

    def test_permisos(self):
        t = self.asistio(self.turno())
        ana = User.objects.create_user('nomina', password='x' * 20, is_staff=True)
        self.client.force_login(ana)
        self.assertEqual(self.client.get(reverse('eventuales:inicio')).status_code, 403)
        ana.user_permissions.add(Permission.objects.get(codename='change_turnoevento'))
        self.assertEqual(self.client.get(reverse('eventuales:inicio')).status_code, 403)
        ana.user_permissions.add(Permission.objects.get(codename='ver_expediente_empleado'))
        self.assertEqual(self.client.get(reverse('eventuales:evento', args=[self.cot.pk])).status_code, 200)
        d = svc.preparar_dispersion([t], self.banco, self.dir)
        for url in (reverse('eventuales:pagos'), reverse('eventuales:pago', args=[d.pk]),
                    reverse('eventuales:pago_excel', args=[d.pk]), reverse('eventuales:cuotas')):
            self.assertEqual(self.client.get(url).status_code, 403, url)
