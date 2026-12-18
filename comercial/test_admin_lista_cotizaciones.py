"""La lista de Cotizaciones no hace consultas por fila (Issue #543: tardaba ~400 ms sin carga)."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from comercial.models import Cliente, Cotizacion, ParcialidadPago, PlanPago
from core_erp.test_utils import login_superuser_con_totp

URL = '/admin/comercial/cotizacion/'


class ListaCotizacionesSinConsultasPorFilaTest(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_superuser('dir', 'dir@example.com', 'x')
        login_superuser_con_totp(self.client, self.usuario)
        self.n = 0

    def _crear(self, cuantas):
        for _ in range(cuantas):
            self.n += 1
            cliente = Cliente.objects.create(nombre=f'Cliente {self.n}', tipo_persona='FISICA')
            cot = Cotizacion.objects.create(
                cliente=cliente, nombre_evento=f'Evento {self.n}',
                fecha_evento=date.today() + timedelta(days=30 + self.n), num_personas=50)
            plan = PlanPago.objects.create(cotizacion=cot, activo=True)
            for numero, pagada in ((1, True), (2, False)):
                ParcialidadPago.objects.create(
                    plan=plan, numero=numero, concepto=f'Pago {numero}', monto=Decimal('100.00'),
                    porcentaje=Decimal('50.00'), fecha_limite=date.today() + timedelta(days=numero),
                    pagada=pagada)

    def _consultas(self):
        with CaptureQueriesContext(connection) as q:
            respuesta = self.client.get(URL)
        self.assertEqual(respuesta.status_code, 200)
        return len(q.captured_queries), respuesta

    def test_las_consultas_no_crecen_con_las_filas(self):
        self._crear(2)
        pocas, _ = self._consultas()
        self._crear(6)
        muchas, respuesta = self._consultas()
        self.assertEqual(pocas, muchas)
        self.assertContains(respuesta, 'Plan de pagos (1/2)')
