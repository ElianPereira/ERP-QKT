"""Reglas del menú lateral del admin (Jazzmin).

Todo modelo registrado que aparece en el menú lleva un nombre de una sola
palabra (`verbose_name_plural`) e ícono propio en `JAZZMIN_SETTINGS['icons']`.
Sin esto, un apartado nuevo sale con un nombre largo y el ícono genérico.

Ningún dibujo se repite en todo el menú (apps, apartados, grupos y enlaces).
"""
import re
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from comercial.templatetags.qkt_sidebar import MODEL_SUBGROUPS, get_side_menu_grouped

# Dibujos distintos para Font Awesome pero iguales a simple vista a 16 px: a lo más uno de cada familia.
PARECIDOS = [
    {'fa-university', 'fa-landmark', 'fa-landmark-dome', 'fa-landmark-flag'},
    {'fa-cog', 'fa-cogs'},
    {'fa-tag', 'fa-tags'},
    {'fa-users', 'fa-user-friends'},
    {'fa-map-pin', 'fa-thumbtack'},
    {'fa-hand-holding', 'fa-hand-holding-usd'},
    {'fa-star', 'fa-star-half-alt'},
    {'fa-chart-bar', 'fa-chart-column', 'fa-chart-simple'},
]


def _modelos_en_menu():
    jazzmin = settings.JAZZMIN_SETTINGS
    ocultos = {m.lower() for m in jazzmin.get('hide_models', [])}
    apps_ocultas = {a.lower() for a in jazzmin.get('hide_apps', [])}
    for modelo in admin.site._registry:
        clave = f'{modelo._meta.app_label}.{modelo._meta.model_name}'
        if clave in ocultos or modelo._meta.app_label in apps_ocultas:
            continue
        yield clave, str(modelo._meta.verbose_name_plural)


def _iconos_del_menu():
    """(apartado, clases del ícono) de todo lo que puede pintar el menú lateral, ocultos incluidos."""
    jazzmin = settings.JAZZMIN_SETTINGS
    yield from jazzmin['icons'].items()
    for app, enlaces in jazzmin['custom_links'].items():
        for enlace in enlaces:
            yield f"{app} → {enlace['name']}", enlace['icon']
    pendientes = [grupo for grupos in MODEL_SUBGROUPS.values() for grupo in grupos]
    while pendientes:
        grupo = pendientes.pop()
        yield f"grupo {grupo['name']}", grupo['icon']
        pendientes.extend(grupo.get('children', []))


def _dibujos():
    """Nombre del ícono → glifo, leído del Font Awesome que carga el admin (resuelve los alias)."""
    css = Path(finders.find('vendor/fontawesome-free/css/all.min.css')).read_text(encoding='utf-8')
    dibujos = {}
    for selectores, glifo in re.findall(r'([^{}]+)\{content:"([^"]+)"\}', css):
        for nombre in re.findall(r'\.(fa-[\w-]+):before', selectores):
            dibujos[nombre] = glifo
    return dibujos


class MenuAdminTest(SimpleTestCase):
    def test_ningun_icono_se_repite(self):
        dibujos = _dibujos()
        usos = defaultdict(list)
        for apartado, clases in _iconos_del_menu():
            nombre = clases.split()[-1]
            self.assertIn(nombre, dibujos, f'{apartado}: ese ícono no existe en Font Awesome.')
            usos[dibujos[nombre]].append(f'{apartado} ({nombre})')
        self.assertEqual([u for u in usos.values() if len(u) > 1], [], 'Cada apartado lleva un ícono distinto.')

    def test_ningun_icono_se_confunde_con_otro(self):
        usados = {clases.split()[-1] for _, clases in _iconos_del_menu()}
        choques = [sorted(familia & usados) for familia in PARECIDOS if len(familia & usados) > 1]
        self.assertEqual(choques, [], 'Se ven iguales en el menú: cambia uno.')

    def test_cada_seccion_tiene_icono(self):
        iconos = settings.JAZZMIN_SETTINGS['icons']
        secciones = {clave.split('.')[0] for clave, _ in _modelos_en_menu()}
        self.assertEqual([s for s in sorted(secciones) if s not in iconos], [])

    def test_cada_apartado_tiene_icono_propio(self):
        iconos = {k.lower() for k in settings.JAZZMIN_SETTINGS['icons']}
        faltan = [clave for clave, _ in _modelos_en_menu() if clave not in iconos]
        self.assertEqual(faltan, [], "Agrega su ícono en JAZZMIN_SETTINGS['icons'] (core_erp/settings.py).")

    def test_cada_apartado_tiene_nombre_de_una_palabra(self):
        largos = [f'{clave}: «{nombre}»' for clave, nombre in _modelos_en_menu() if len(nombre.split()) > 1]
        self.assertEqual(largos, [], "verbose_name_plural del menú debe ser una sola palabra.")


class MenuIndicadoresTest(SimpleTestCase):
    def test_parametros_y_metas_ocultos_y_dos_enlaces(self):
        ocultos = settings.JAZZMIN_SETTINGS['hide_models']
        self.assertIn('indicadores.ParametrosNegocio', ocultos)
        self.assertIn('indicadores.MetaMensual', ocultos)
        enlaces = settings.JAZZMIN_SETTINGS['custom_links']['indicadores']
        self.assertEqual([e['name'] for e in enlaces], ['Este mes', 'Plan del año'])
        self.assertEqual([e['url'] for e in enlaces], ['indicadores:tablero', 'indicadores:plan'])


class MenuReportesTest(TestCase):
    def test_generador_es_el_primer_submodulo(self):
        request = RequestFactory().get('/admin/')
        request.user = get_user_model().objects.create_superuser('menu', 'menu@example.com', 'x')
        menu = get_side_menu_grouped({'user': request.user, 'available_apps': admin.site.get_app_list(request)})
        reportes = next(app for app in menu if app['app_label'] == 'reportes')
        self.assertEqual([(m['name'], m['url']) for m in reportes['models']], [
            ('Generador', reverse('reportes:selector')),
            ('Historial', reverse('admin:reportes_reportegenerado_changelist')),
        ])
