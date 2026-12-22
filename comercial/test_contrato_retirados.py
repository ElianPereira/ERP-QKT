"""
Servicios retirados (Arrendamiento de Mobiliario y Hospedaje): ya no generan contrato.

Ejecutar: python manage.py test comercial.test_contrato_retirados
"""
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from comercial.models import Cliente, ContratoServicio, Cotizacion
from comercial.services import ContratoService
from core_erp.test_utils import login_superuser_con_totp


def _html_del_contrato(cot):
    """HTML que ContratoService manda a WeasyPrint, sin generar el PDF."""
    with patch('weasyprint.HTML') as html:
        html.return_value.write_pdf.return_value = b'%PDF'
        ContratoService(cot).generar()
    return html.call_args.kwargs['string']


# Contratos basados en el modelo PROFECO (ERP_CONTRATO_PROPIO_ACTIVO=False).
@override_settings(ERP_CONTRATO_PROPIO_ACTIVO=False)
class ContratoEventoSinArrendamientoTest(TestCase):
    def setUp(self):
        cliente = Cliente.objects.create(nombre='Luis Pech', tipo_persona='FISICA')
        self.cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Boda', tipo_servicio='EVENTO',
            fecha_evento=date(2026, 12, 5), num_personas=100,
        )

    def test_evento_conserva_su_registro_y_sin_mobiliario(self):
        html = _html_del_contrato(self.cot)
        self.assertIn('9341-2023', html)
        self.assertNotIn('9339-2023', html)
        self.assertNotIn('Mobiliario', html)
        self.assertIn('Arrendamiento de Salón', html)


class GenerarContratoRetiradoTest(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('dir', 'dir@example.com', 'x')
        login_superuser_con_totp(self.client, self.admin)
        self.cliente = Cliente.objects.create(nombre='C', tipo_persona='FISICA')

    def test_los_servicios_retirados_ya_no_generan_contrato(self):
        for tipo in ('ARRENDAMIENTO', 'HOSPEDAJE'):
            with self.subTest(tipo):
                cot = Cotizacion.objects.create(
                    cliente=self.cliente, nombre_evento='X', tipo_servicio=tipo, fecha_evento=date(2026, 12, 5),
                    fecha_salida=date(2026, 12, 6) if tipo == 'HOSPEDAJE' else None,
                )
                Cotizacion.objects.filter(pk=cot.pk).update(estado='CONFIRMADA')
                for accion in ('generar', 'vista-previa'):
                    respuesta = self.client.get(f'/cotizacion/{cot.pk}/contrato/{accion}/')
                    self.assertEqual(respuesta.status_code, 302)
                self.assertFalse(ContratoServicio.objects.exists())
