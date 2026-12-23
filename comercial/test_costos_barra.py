"""«Costos de la barra» sustituye a Constantes: mismos precios que antes y editable solo por Dirección."""
from datetime import timedelta
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, CostosBarra, Cotizacion, Insumo
from comercial.services import CalculadoraBarraService
from core_erp.test_utils import login_superuser_con_totp

migracion = import_module('comercial.migrations.0138_costosbarra')


class CostosBarraTest(TestCase):
    def _cotizacion(self, **extra):
        return Cotizacion(cliente=Cliente(nombre='X'), tipo_servicio='EVENTO', num_personas=50, horas_servicio=5,
                          fecha_evento=timezone.localdate() + timedelta(days=60), **extra)

    def _costo(self, **extra):
        return CalculadoraBarraService(self._cotizacion(**extra)).calcular()['costo_total_estimado']

    def test_todos_los_costos_mueven_el_calculo(self):
        todo = {'incluye_cerveza': True, 'incluye_licor_nacional': True, 'incluye_licor_premium': True,
                'incluye_cocteleria_basica': True, 'incluye_cocteleria_premium': True}
        base = self._costo(**todo)
        for campo in ('hielo', 'refresco', 'agua', 'cerveza', 'alcohol_nacional', 'alcohol_premium', 'ginebra',
                      'insumos_cocteleria', 'insumos_mixologia', 'barman', 'auxiliar', 'extra'):
            with self.subTest(campo=campo):
                original = getattr(CostosBarra.actual(), campo)
                CostosBarra.objects.update(**{campo: original + 10})
                self.assertGreater(self._costo(**todo), base)
                CostosBarra.objects.update(**{campo: original})
        self.assertEqual(self._costo(**todo), base)

    def test_sin_fila_se_usan_los_costos_por_defecto(self):
        con_fila = self._costo(incluye_cerveza=True)
        CostosBarra.objects.all().delete()
        self.assertEqual(self._costo(incluye_cerveza=True), con_fila)

    def test_el_insumo_de_la_cotizacion_manda(self):
        insumo = Insumo.objects.create(nombre='Hielo', unidad_medida='bolsa', costo_unitario=Decimal('50.00'))
        antes = self._costo(incluye_cerveza=True, insumo_hielo=insumo)
        CostosBarra.objects.update(hielo=Decimal('900.00'))
        self.assertEqual(self._costo(incluye_cerveza=True, insumo_hielo=insumo), antes)

    def test_la_migracion_conserva_lo_capturado_en_constantes(self):
        class Historico:
            """El registro de apps de la migración: Constantes ya no existe como modelo."""
            class ConstanteSistema:
                class objects:
                    @staticmethod
                    def filter(clave__in):
                        class Filas:
                            @staticmethod
                            def values_list(*campos):
                                return [('PRECIO_HIELO_20KG', Decimal('88.00'))]
                        return Filas

            def get_model(self, app, nombre):
                return self.ConstanteSistema if nombre == 'ConstanteSistema' else apps.get_model(app, nombre)

        CostosBarra.objects.all().delete()
        for _ in range(2):  # idempotente
            migracion.copiar_costos(Historico(), None)
        fila = CostosBarra.objects.get()
        self.assertEqual((fila.hielo, fila.barman), (Decimal('88.00'), Decimal('1200.00')))

    def test_direccion_los_cambia_desde_barra(self):
        jefe = User.objects.create_superuser('jefe', 'j@x.mx', 'x')
        login_superuser_con_totp(self.client, jefe)
        self.assertContains(self.client.get(reverse('admin:comercial_plantillabarra_changelist')),
                            reverse('admin:comercial_costosbarra_changelist'))
        fila = CostosBarra.objects.get()
        url = reverse('admin:comercial_costosbarra_change', args=[fila.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        datos = {c: getattr(fila, c) for c in ('hielo', 'refresco', 'agua', 'cerveza', 'alcohol_nacional',
                                               'alcohol_premium', 'ginebra', 'insumos_cocteleria',
                                               'insumos_mixologia', 'barman', 'auxiliar', 'extra')}
        self.client.post(url, {**datos, 'hielo': '-1'})
        fila.refresh_from_db()
        self.assertEqual(fila.hielo, datos['hielo'])
        self.assertEqual(self.client.post(url, {**datos, 'hielo': '95.00'}).status_code, 302)
        fila.refresh_from_db()
        self.assertEqual((fila.hielo, fila.updated_by), (Decimal('95.00'), jefe))
