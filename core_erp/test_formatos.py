"""Años, folios e ids sin separador de miles; montos con él (core_erp/formatos.py)."""
from datetime import date
from decimal import Decimal

from django.apps import apps
from django.contrib import admin
from django.contrib.admin.utils import display_for_field, display_for_value
from django.contrib.auth.models import User
from django.db import models
from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse

from comercial.models import Temporada
from contabilidad.models import DeclaracionImpuesto
from core_erp.test_utils import login_superuser_con_totp


class EnterosSinSeparadorTest(TestCase):
    def _render(self, plantilla, valor):
        return Template('{% load humanize %}' + plantilla).render(Context({'v': valor}))

    def test_plantillas(self):
        self.assertEqual(self._render('{{ v }}', 2026), '2026')
        self.assertEqual(self._render('{{ v }}', -12500), '-12500')
        self.assertEqual(self._render('{{ v }}', True), 'True')

    def test_los_montos_conservan_las_comas(self):
        self.assertEqual(self._render('{{ v }}', Decimal('2026.50')), '2,026.50')
        self.assertEqual(self._render('{{ v|floatformat:2 }}', Decimal('2026.5')), '2,026.50')
        self.assertEqual(self._render('{{ v|floatformat:2 }}', 2026), '2,026.00')
        self.assertEqual(self._render('{{ v|intcomma }}', 12500), '12,500')
        self.assertEqual(display_for_value(Decimal('2026.50'), '-'), '2,026.50')

    def test_todo_campo_entero_del_admin(self):
        revisados = 0
        for modelo in apps.get_models():
            if not admin.site.is_registered(modelo):
                continue
            for campo in modelo._meta.fields:
                if isinstance(campo, models.IntegerField) and not campo.choices:
                    self.assertEqual(display_for_field(2026, campo, '-'), '2026', campo)
                    revisados += 1
        self.assertGreater(revisados, 20)


class PantallasDelAdminTest(TestCase):
    def setUp(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', password='x'))

    def test_ficha_de_declaracion(self):
        decl = DeclaracionImpuesto.objects.create(
            rfc='XAXX010101000', ejercicio=2026, mes=11, estado='PAGADA', importe_a_pagar=Decimal('2026.00'))
        html = self.client.get(reverse('admin:contabilidad_declaracionimpuesto_change', args=[decl.pk])).content.decode()
        self.assertIn('>2026<', html)
        self.assertNotRegex(html, r'2,026(?!\.)')
        self.assertIn('2,026.00', html)

    def test_lista_de_temporadas(self):
        Temporada.objects.create(nombre='Alta', anio=2026, fecha_inicio=date(2026, 7, 1), fecha_fin=date(2026, 8, 1))
        self.assertContains(self.client.get(reverse('admin:comercial_temporada_changelist')), '>2026<')

    def test_id_de_cuatro_cifras_en_una_confirmacion(self):
        decl = DeclaracionImpuesto.objects.create(pk=1250, rfc='XAXX010101000', ejercicio=2026, mes=11)
        r = self.client.post(reverse('admin:contabilidad_declaracionimpuesto_changelist'),
                             {'action': 'cancelar', '_selected_action': [decl.pk]})
        self.assertContains(r, 'value="1250"')
