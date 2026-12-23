"""Recibos: captura a mano y rutas de carga retiradas (el Excel y el webhook de Jibble)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core_erp.test_utils import login_superuser_con_totp
from nomina.models import Empleado, ReciboNomina
from nomina.services_aprobacion import registrar_semana


class ReciboCapturadoAManoTest(TestCase):

    def setUp(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.mx', 'clave-prueba'))
        self.empleado = Empleado.objects.create(nombre='Ana Pérez', tarifa_base=Decimal('62.50'))

    def test_se_captura_y_entra_a_la_aprobacion_de_su_semana(self):
        r = self.client.post(reverse('admin:nomina_recibonomina_add'), {
            'empleado': self.empleado.pk, 'periodo': '2026-10-05 al 2026-10-11', 'horas_trabajadas': '13',
            'tarifa_aplicada': '62.50', 'total_pagado': '812.50', 'estado': 'CALCULADO',
        })
        self.assertRedirects(r, reverse('admin:nomina_recibonomina_changelist'))
        self.assertEqual(ReciboNomina.objects.get().total_pagado, Decimal('812.50'))
        self.assertEqual(registrar_semana(date(2026, 10, 9)).total, Decimal('812.50'))

    def test_la_lista_ya_no_ofrece_cargas(self):
        html = self.client.get(reverse('admin:nomina_recibonomina_changelist')).content.decode()
        self.assertNotIn('Jibble', html)
        self.assertNotIn('archivo_excel', html)

    def test_las_rutas_de_carga_no_existen(self):
        for ruta in ('/admin/nomina/cargar/', '/admin/nomina/sync-jibble/', '/api/nomina/sync-jibble/'):
            with self.subTest(ruta=ruta):
                self.assertEqual(self.client.post(ruta).status_code, 404)
