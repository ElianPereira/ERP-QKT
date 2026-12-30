"""Recibos automáticos desde Jibble. La API se simula; no se habla con el servicio real."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.files.storage import InMemoryStorage
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from comunicacion.models import Pendiente
from core_erp.programador import POR_NOMBRE
from nomina import services_jibble
from nomina.models import Empleado, ReciboNomina
from nomina.services_recibos import calcular_recibo, generar_semana, horas_a_pagar, semana_cerrada

LUNES, DOMINGO = date(2026, 12, 14), date(2026, 12, 20)


class Respuesta:
    def __init__(self, datos=None, status=200):
        self.datos, self.status_code = datos, status

    def json(self):
        return self.datos


class JibbleFalso:
    """Contesta como la API: personas y, por día, las hojas que se le den."""

    def __init__(self, personas, hojas=None, fallas=None):
        self.personas, self.hojas, self.fallas, self.headers = personas, hojas or {}, fallas or {}, {}

    def post(self, *args, **kwargs):
        return Respuesta({'access_token': 'ficha'})

    def get(self, url, params=None, **kwargs):
        if url == services_jibble.PERSONAS_URL:
            return Respuesta({'value': [{'id': i, 'fullName': n, 'role': r} for i, n, r in self.personas]})
        dia = params['date']
        if self.fallas.get(dia):
            return Respuesta(status=self.fallas[dia].pop(0) if len(self.fallas[dia]) > 1 else self.fallas[dia][0])
        return Respuesta({'value': self.hojas.get(dia, [])})


def hoja(pid, dia, total, salida='17:00'):
    return {'personId': pid, 'daily': [{
        'date': f'{dia}T00:00:00', 'payrollHours': {'total': total}, 'firstIn': f'{dia}T08:00:00-06:00',
        'lastOut': f'{dia}T{salida}:00-06:00' if salida else None}]}


@override_settings(JIBBLE_NOMINA_ID='id', JIBBLE_NOMINA_SECRET='clave-prueba')
class GenerarSemanaTest(TestCase):

    def setUp(self):
        self.enterContext(patch.object(services_jibble.time, 'sleep'))
        self.enterContext(patch.object(ReciboNomina._meta.get_field('archivo_pdf'), 'storage', InMemoryStorage()))
        self.ana = Empleado.objects.create(nombre='ANA PEREZ', tarifa_base=Decimal('62.50'))

    def correr(self, hojas=None, personas=(('p1', 'Ana Pérez', 'Member'),), fallas=None, **kwargs):
        falso = JibbleFalso(personas, hojas, fallas)
        with patch.object(services_jibble.requests, 'Session', return_value=falso):
            return generar_semana(LUNES, DOMINGO, **kwargs)

    DOS_DIAS = {'2026-12-14': [hoja('p1', '2026-12-14', 'PT8H54M')], '2026-12-15': [hoja('p1', '2026-12-15', 'PT4H53M59S')]}

    def test_genera_recibo_con_pdf_y_la_regla_de_54_minutos(self):
        self.correr(self.DOS_DIAS)
        r = ReciboNomina.objects.get()
        self.assertEqual((r.empleado, r.periodo), (self.ana, '2026-12-14 al 2026-12-20'))
        self.assertEqual((r.horas_trabajadas, r.total_pagado), (Decimal('13'), Decimal('812.50')))
        self.assertTrue(r.archivo_pdf.read().startswith(b'%PDF'))

    def test_repetir_no_duplica_ni_con_recibo_cancelado_o_a_mano(self):
        self.correr(self.DOS_DIAS)
        ReciboNomina.objects.update(estado='CANCELADO', periodo='2026-12-15 al 2026-12-19')
        self.assertEqual(self.correr(self.DOS_DIAS)['ya_estaban'], 1)
        self.assertEqual(ReciboNomina.objects.count(), 1)

    def test_si_un_dia_falla_no_se_genera_nada(self):
        with self.assertRaises(services_jibble.JibbleAPIError):
            self.correr(self.DOS_DIAS, fallas={'2026-12-20': [500]})
        self.assertFalse(ReciboNomina.objects.exists())

    def test_limite_de_peticiones_se_reintenta(self):
        falso = JibbleFalso((('p1', 'Ana Pérez', 'Member'),))
        falso.get = lambda *a, r=iter([Respuesta(status=429), Respuesta({'value': []})]), **k: next(r)
        with patch.object(services_jibble.requests, 'Session', return_value=falso):
            self.assertEqual(services_jibble.JibbleService()._leer('x'), [])

    def test_desconocido_no_se_da_de_alta_y_deja_un_solo_pendiente(self):
        for _ in range(2):
            self.correr({'2026-12-14': [hoja('p2', '2026-12-14', 'PT8H')]}, personas=(('p2', 'Luis Uno', 'Member'),))
        self.assertEqual(Empleado.objects.count(), 1)
        self.assertFalse(ReciboNomina.objects.exists())
        self.assertIn('Luis Uno', Pendiente.objects.get().detalle)

    def test_personal_eventual_no_recibe_recibo_semanal(self):
        Empleado.objects.update(contratacion='EVENTUAL')
        r = self.correr(self.DOS_DIAS)
        self.assertEqual((r['generados'], r['revisar']), (0, []))
        self.assertFalse(ReciboNomina.objects.exists())

    def test_checada_sin_salida_se_reporta(self):
        r = self.correr({'2026-12-14': [hoja('p1', '2026-12-14', 'PT0S', salida=None)]})
        self.assertIn('14/12', r['revisar'][0])
        self.assertFalse(ReciboNomina.objects.exists())

    def test_dias_repetidos_en_la_respuesta_no_se_pagan_doble(self):
        semana = {'personId': 'p1', 'totalPayroll': 'PT16H', 'daily': [
            {'date': '2026-12-14', 'payrollHours': {'total': 'PT8H'}}, {'date': '2026-12-15', 'payrollHours': {'total': 'PT8H'}},
            {'date': '2026-12-16'}]}
        self.correr({f'2026-12-{d}': [semana] for d in range(14, 21)})
        self.assertEqual(ReciboNomina.objects.get().horas_trabajadas, Decimal('16'))

    def test_administradores_fuera_y_simular_no_guarda(self):
        self.assertEqual(self.correr(self.DOS_DIAS, personas=(('p1', 'Ana Pérez', 'Owner'), ('p9', 'X', 'Member')))['personas'], 0)
        self.assertEqual(self.correr(self.DOS_DIAS, simular=True)['generados'], 1)
        self.assertFalse(ReciboNomina.objects.exists())

    def test_sin_credenciales_o_semana_abierta_el_comando_falla(self):
        with override_settings(JIBBLE_NOMINA_ID=''), self.assertRaises(CommandError):
            call_command('sync_jibble')
        with self.assertRaises(CommandError):
            call_command('sync_jibble', '--semana', '2099-01-01')


class CalculoTest(SimpleTestCase):

    def test_horas_a_pagar(self):
        for seg, horas in ((0, 0), (3239, 0), (3240, 1), (3600, 1), (3600 + 3240, 2)):
            with self.subTest(seg=seg):
                self.assertEqual(horas_a_pagar(seg), horas)

    def test_totales(self):
        c = calcular_recibo(Decimal('62.50'), [{'fecha': LUNES, 'segundos': 30600, 'entrada': '08:00', 'salida': '16:30'}])
        self.assertEqual((c['horas_reales'], c['total'], c['ajuste_dinero']), (Decimal('8.50'), Decimal('500.00'), Decimal('31.25')))
        self.assertEqual((c['filas'][0]['dia'], c['filas'][0]['horas_fmt']), ('Lun', '8:30:00'))

    def test_semana_cerrada_y_orden_en_el_programador(self):
        self.assertEqual(semana_cerrada(date(2026, 12, 21)), (LUNES, DOMINGO))
        self.assertEqual(semana_cerrada(date(2026, 12, 27)), (LUNES, DOMINGO))
        self.assertLess(POR_NOMBRE['sync_jibble'].horario.hora, POR_NOMBRE['enviar_nomina_semanal'].horario.hora)
