"""Generador de reportes: catálogo, permisos por renglón y periodos rápidos."""
from datetime import date

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.urls import reverse

from core_erp.test_utils import login_superuser_con_totp
from reportes import catalogo, urls


class CatalogoTest(TestCase):
    def test_todo_reporte_con_url_esta_en_la_pantalla(self):
        en_catalogo = {r.clave for *_, reportes in catalogo.GRUPOS for r in reportes if not r.enlace}
        self.assertEqual(en_catalogo, {u.name for u in urls.urlpatterns} - {'selector'})

    def test_el_permiso_del_renglon_es_el_de_su_vista(self):
        """Quien ve el renglón puede generarlo: nunca un botón que responda 403."""
        for *_, reportes in catalogo.GRUPOS:
            for r in reportes:
                if r.enlace:
                    continue
                with self.subTest(reporte=r.clave):
                    usuario = User.objects.create_user(f'u_{r.clave}', is_staff=True)
                    app, codigo = r.permiso.split('.')
                    usuario.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codigo))
                    self.client.force_login(usuario)
                    self.assertContains(self.client.get(reverse('reportes:selector')), f'action="{r.url}"')
                    self.assertNotEqual(self.client.get(r.url).status_code, 403)

    def test_sin_permisos_lo_dice(self):
        self.client.force_login(User.objects.create_user('nadie', is_staff=True))
        self.assertContains(self.client.get(reverse('reportes:selector')), 'no tiene reportes disponibles')

    def test_los_renglones_llevan_el_periodo_y_el_corte(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.mx', 'x'))
        html = self.client.get(reverse('reportes:selector')).content.decode()
        filas = {f.split('"', 1)[0]: f.split('</form>')[0] for f in html.split('<form method="get" action="')[1:]}
        self.assertIn('name="fecha_inicio"', filas[reverse('reportes:pagos')])
        self.assertIn('value="excel"', filas[reverse('reportes:pagos')])
        self.assertIn('name="fecha_corte"', filas[reverse('reportes:cxc')])
        self.assertNotIn('name="fecha_inicio"', filas[reverse('reportes:cxc')])
        self.assertNotIn('value="excel"', filas[reverse('reportes:cxc')])


class PeriodosTest(TestCase):
    def test_periodos_en_enero_cruzan_de_anio(self):
        p = {n: (i, f) for n, i, f in catalogo.periodos(date(2027, 1, 15))}
        self.assertEqual(p['Este mes'], (date(2027, 1, 1), date(2027, 1, 15)))
        self.assertEqual(p['Mes anterior'], (date(2026, 12, 1), date(2026, 12, 31)))
        self.assertEqual(p['Año anterior'], (date(2026, 1, 1), date(2026, 12, 31)))

    def test_trimestre(self):
        for hoy, inicio in ((date(2026, 12, 23), date(2026, 10, 1)), (date(2026, 3, 31), date(2026, 1, 1))):
            self.assertEqual(dict((n, i) for n, i, _ in catalogo.periodos(hoy))['Trimestre'], inicio)
