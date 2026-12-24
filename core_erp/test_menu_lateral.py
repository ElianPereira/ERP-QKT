"""Toda pantalla propia del admin muestra el mismo menú lateral que las listas de Django.

El menú sale de `available_apps`; lo aporta `context_processors.menu_lateral` cuando la vista no lo pasa.
"""
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from core_erp.test_utils import login_superuser_con_totp

User = get_user_model()

PANTALLAS = (
    'admin_dashboard', 'calendario_unificado', 'cartera_cxc', 'costos_productos',
    'configurar_plantilla_barra', 'importar_historico', 'migrar_archivos_privados',
    'cumplimiento:tablero', 'indicadores:tablero', 'indicadores:plan', 'manual:indice', 'marketing:tablero',
    'reportes:selector', 'ventas:tablero', 'admin:comunicacion_conversacionwhatsapp_changelist',
)


def enlaces_del_menu(respuesta):
    html = respuesta.content.decode()
    menu = re.search(r'<aside class="[^"]*sidebar.*?</aside>', html, re.S)
    return set(re.findall(r'href="(/admin/[^"]*)"', menu.group(0))) if menu else set()


class MenuLateralTest(TestCase):
    def test_todas_las_pantallas_traen_el_menu_de_las_listas(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.com', 'x'))
        esperado = enlaces_del_menu(self.client.get(reverse('admin:auth_user_changelist')))
        self.assertGreater(len(esperado), 30)
        for nombre in PANTALLAS:
            with self.subTest(pantalla=nombre):
                r = self.client.get(reverse(nombre))
                self.assertEqual(r.status_code, 200)
                self.assertEqual(esperado - enlaces_del_menu(r), set())

    def test_el_menu_respeta_los_permisos(self):
        usuario = User.objects.create_user('aux', password='x', is_staff=True)
        usuario.user_permissions.add(Permission.objects.get(codename='view_cliente'))
        self.client.force_login(usuario)
        enlaces = enlaces_del_menu(self.client.get(reverse('manual:indice')))
        self.assertIn(reverse('admin:comercial_cliente_changelist'), enlaces)
        self.assertNotIn(reverse('admin:auth_user_changelist'), enlaces)
        self.assertNotIn(reverse('admin:contabilidad_poliza_changelist'), enlaces)
