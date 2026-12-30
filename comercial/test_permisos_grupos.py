"""
Tests de SEC-AUTHZ-001a-e (Issue #199, backlog órdenes 14-18): grupos por
puesto (Encargado, Ventas, Contabilidad, Staff) y permisos finos en las vistas que antes
solo exigían `is_staff`.

Vive en `comercial/` a propósito, no en `reportes/` ni repartido por app:
el comando `manage.py test` documentado en CLAUDE.md y usado en CI no
incluye `reportes`, y este archivo cruza comercial/contabilidad/
facturacion/nomina/reportes/comunicacion. `comercial` sí corre en CI, así
que poner las pruebas aquí es lo único que garantiza que se ejecuten.

Ejecutar: python manage.py test comercial.test_permisos_grupos --verbosity=2
"""
from datetime import date, timedelta
from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from comercial.models import Cliente, Compra, ContratoServicio, CostosBarra, Cotizacion, ItemCotizacion
from core_erp.test_utils import login_superuser_con_totp
from nomina.models import Empleado, ReciboNomina

STORAGES_PRUEBA = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "privado": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# (nombre_url, kwargs) de cada vista protegida con @permission_required,
# probada sin argumentos reales: el decorador corta antes de tocar la BD,
# así que un pk inexistente sigue devolviendo 403 para un usuario sin grupo.
VISTAS_PROTEGIDAS = [
    ('configurar_plantilla_barra', {}),
    ('cotizacion_lista_compras', {'cotizacion_id': 99999}),
    ('cotizacion_pdf', {'cotizacion_id': 99999}),
    ('cotizacion_email', {'cotizacion_id': 99999}),
    ('producto_ficha_pdf', {'producto_id': 99999}),
    ('cartera_cxc', {}),
    ('generar_plan_pagos', {'cotizacion_id': 99999}),
    ('plan_pagos_pdf', {'cotizacion_id': 99999}),
    ('cotizacion_contrato', {'cotizacion_id': 99999}),
    ('contrato_email', {'contrato_id': 99999}),
    ('calendario_unificado', {}),
    ('contabilidad:balanza', {}),
    ('contabilidad:estado_resultados', {}),
    ('reportes:balanza', {}),
    ('reportes:estado_resultados', {}),
    ('reportes:balance_general', {}),
    ('reportes:libro_mayor', {}),
    ('reportes:auxiliar', {}),
    ('reportes:cxc', {}),
    ('reportes:cotizaciones', {}),
    ('reportes:rentabilidad', {}),
    ('reportes:pagos', {}),
    ('reportes:facturas', {}),
]


def _crear_staff(username, grupos=()):
    user = User.objects.create_user(username, f'{username}@quintakooxtanil.com', 'clave-de-prueba', is_staff=True)
    for nombre_grupo in grupos:
        user.groups.add(Group.objects.get(name=nombre_grupo))
    return user


class PermisosSinGrupoTest(TestCase):
    """Un staff sin ningún grupo no debe pasar ninguna de las vistas protegidas."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def setUp(self):
        self.user = _crear_staff('sin_grupo')
        self.client.force_login(self.user)

    def test_403_en_todas_las_vistas_protegidas(self):
        for nombre_url, kwargs in VISTAS_PROTEGIDAS:
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url, kwargs=kwargs))
                self.assertEqual(respuesta.status_code, 403)

    def test_subvistas_admin_de_facturacion_redirigen_sin_aplicar(self):
        """Estas usan el patrón de comercial/admin.py (has_perm inline + redirect),
        no @permission_required, así que el rechazo es 302, no 403."""
        for nombre_url in (
            'admin:solicitudfactura_generar_pdf',
            'admin:solicitudfactura_enviar_whatsapp',
            'admin:solicitudfactura_enviar_email',
        ):
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url, args=[99999]))
                self.assertEqual(respuesta.status_code, 302)

    def test_marcar_enviada_view_devuelve_403_json(self):
        respuesta = self.client.get(reverse('admin:solicitudfactura_marcar_enviada', args=[99999]))
        self.assertEqual(respuesta.status_code, 403)


class PermisosPorGrupoTest(TestCase):
    """Cada grupo accede a lo suyo y no a lo ajeno."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def setUp(self):
        self.encargado = _crear_staff('encargado', grupos=['Encargado'])
        self.contabilidad = _crear_staff('contadora', grupos=['Contabilidad'])
        self.staff = _crear_staff('rrhh', grupos=['Staff'])

    def test_encargado_accede_a_lo_suyo(self):
        self.client.force_login(self.encargado)
        for nombre_url in ('cartera_cxc', 'calendario_unificado', 'reportes:cxc', 'reportes:cotizaciones'):
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url))
                self.assertEqual(respuesta.status_code, 200)

    def test_encargado_no_accede_a_contabilidad_ni_nomina(self):
        self.client.force_login(self.encargado)
        for nombre_url in ('contabilidad:balanza', 'admin:nomina_recibonomina_changelist', 'reportes:balanza', 'reportes:facturas'):
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url))
                self.assertEqual(respuesta.status_code, 403)

    def test_contabilidad_accede_a_lo_suyo(self):
        self.client.force_login(self.contabilidad)
        for nombre_url in ('contabilidad:balanza', 'contabilidad:estado_resultados',
                           'reportes:balanza', 'reportes:estado_resultados', 'reportes:facturas'):
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url))
                self.assertEqual(respuesta.status_code, 200)

    def test_contabilidad_no_accede_a_ventas_ni_empleados(self):
        self.client.force_login(self.contabilidad)
        for nombre_url in ('cartera_cxc', 'calendario_unificado', 'admin:nomina_empleado_changelist', 'reportes:cxc'):
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url))
                self.assertEqual(respuesta.status_code, 403)

    def test_staff_accede_a_lo_suyo(self):
        self.client.force_login(self.staff)
        respuesta = self.client.get(reverse('admin:nomina_recibonomina_changelist'))
        self.assertEqual(respuesta.status_code, 200)

    def test_staff_no_accede_a_ventas_ni_contabilidad(self):
        self.client.force_login(self.staff)
        for nombre_url in ('cartera_cxc', 'contabilidad:balanza', 'reportes:balanza'):
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url))
                self.assertEqual(respuesta.status_code, 403)


class PermisosSuperusuarioTest(TestCase):
    """Un superusuario sigue accediendo a todo sin pertenecer a ningún grupo."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def setUp(self):
        self.superusuario = User.objects.create_superuser(
            'jefa', 'jefa@quintakooxtanil.com', 'clave-de-prueba'
        )
        login_superuser_con_totp(self.client, self.superusuario)

    def test_ninguna_vista_protegida_da_403(self):
        for nombre_url, kwargs in VISTAS_PROTEGIDAS:
            with self.subTest(vista=nombre_url):
                respuesta = self.client.get(reverse(nombre_url, kwargs=kwargs))
                self.assertNotEqual(respuesta.status_code, 403)


class CostosBarraPermisoLecturaTest(TestCase):
    """Ventas consulta los costos de la barra pero no los cambia (excepción del Issue #199)."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def setUp(self):
        self.client.force_login(_crear_staff('encargado2', grupos=['Encargado']))

    def test_puede_verlos_pero_no_cambiarlos(self):
        fila = CostosBarra.objects.get()
        url = reverse('admin:comercial_costosbarra_change', args=[fila.pk])
        self.assertRedirects(self.client.get(reverse('admin:comercial_costosbarra_changelist')), url)
        self.assertEqual(self.client.post(url, {'hielo': '1.00'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:comercial_costosbarra_add')).status_code, 403)


class SelectorReportesFiltradoTest(TestCase):
    """El centro de reportes no ofrece enlaces a áreas fuera del permiso del usuario."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def test_encargado_no_ve_la_seccion_de_contabilidad(self):
        self.client.force_login(_crear_staff('encargado3', grupos=['Encargado']))
        respuesta = self.client.get(reverse('reportes:selector'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, reverse('reportes:cotizaciones'))
        self.assertNotContains(respuesta, reverse('reportes:balanza'))

    def test_contabilidad_no_ve_la_seccion_comercial(self):
        self.client.force_login(_crear_staff('contadora2', grupos=['Contabilidad']))
        respuesta = self.client.get(reverse('reportes:selector'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, reverse('reportes:balanza'))
        self.assertNotContains(respuesta, reverse('reportes:cotizaciones'))


class ComunicacionAdminPermisoTest(TestCase):
    """La bitácora de comunicación con clientes es del Encargado, no de las otras áreas."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def test_encargado_ve_la_bitacora_otras_areas_no(self):
        self.client.force_login(_crear_staff('encargado4', grupos=['Encargado']))
        self.assertEqual(
            self.client.get(reverse('admin:comunicacion_comunicacioncliente_changelist')).status_code, 200
        )

        self.client.logout()
        self.client.force_login(_crear_staff('contadora3', grupos=['Contabilidad']))
        self.assertEqual(
            self.client.get(reverse('admin:comunicacion_comunicacioncliente_changelist')).status_code, 403
        )


@override_settings(STORAGES=STORAGES_PRUEBA)
class DescargarArchivoPrivadoAlineadoTest(TestCase):
    """core_erp/descargas.py no se modificó: ya usa has_perm(view_<modelo>)
    dinámico (comentario propio en el archivo). Confirma que los grupos
    nuevos lo alinean solos, sin tocar esa vista."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')

    def setUp(self):
        cliente = Cliente.objects.create(nombre='Cliente Contrato', telefono='5550001111')
        cotizacion = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Evento', estado='CONFIRMADA',
            fecha_evento=date.today() + timedelta(days=30),
        )
        ItemCotizacion.objects.create(
            cotizacion=cotizacion, descripcion='Servicio', cantidad=1, precio_unitario=1000,
        )
        self.contrato = ContratoServicio(cotizacion=cotizacion, numero='CTR-TEST-001')
        self.contrato.archivo.save('contrato.pdf', ContentFile(b'%PDF-1.4 contenido de prueba'), save=False)
        self.contrato.save()
        self.url = reverse(
            'descargar_archivo_privado',
            args=['comercial', 'contratoservicio', 'archivo', self.contrato.pk],
        )

    def test_encargado_accede_nomina_no(self):
        self.client.force_login(_crear_staff('encargado5', grupos=['Encargado']))
        self.assertEqual(self.client.get(self.url).status_code, 200)

        self.client.logout()
        self.client.force_login(_crear_staff('rrhh2', grupos=['Staff']))
        self.assertEqual(self.client.get(self.url).status_code, 404)


class ImportarHistoricoSoloSuperusuarioTest(TestCase):
    """SEC-AUTHZ-001d (backlog orden 17): la vista previa del historial (GET)
    ahora exige superusuario igual que el POST, y ambos rechazan con 403 en
    vez del redirect que usaba antes solo el POST."""

    def test_staff_sin_superusuario_recibe_403_en_get_y_post(self):
        self.client.force_login(_crear_staff('staff_sin_super'))
        url = reverse('importar_historico')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_superusuario_accede_al_get(self):
        superusuario = User.objects.create_superuser(
            'jefa2', 'jefa2@quintakooxtanil.com', 'clave-de-prueba'
        )
        login_superuser_con_totp(self.client, superusuario)
        self.assertEqual(self.client.get(reverse('importar_historico')).status_code, 200)


class CrearGruposPermisosComandoTest(TestCase):
    """El comando en sí: idempotente y con la excepción de CostosBarra."""

    def test_correrlo_dos_veces_no_duplica_ni_falla(self):
        call_command('crear_grupos_permisos')
        total_primera = Group.objects.get(name='Encargado').permissions.count()
        call_command('crear_grupos_permisos')
        total_segunda = Group.objects.get(name='Encargado').permissions.count()
        self.assertEqual(total_primera, total_segunda)
        self.assertEqual(Group.objects.count(), 4)  # Encargado, Ventas, Contabilidad y Staff

    def test_costosbarra_solo_view_para_encargado(self):
        call_command('crear_grupos_permisos')
        encargado = Group.objects.get(name='Encargado')
        codenames = set(
            encargado.permissions.filter(
                content_type__app_label='comercial', content_type__model='costosbarra',
            ).values_list('codename', flat=True)
        )
        self.assertEqual(codenames, {'view_costosbarra'})


class ContadorConsultaComprasYNominaTest(TestCase):
    """El contador ve compras y recibos de nómina, con sus reportes, pero no los cambia."""

    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos')
        cls.compra = Compra.objects.create(proveedor_nombre='Proveedor', total=116, subtotal=100, iva=16)
        cls.recibo = ReciboNomina.objects.create(empleado=Empleado.objects.create(nombre='Ana'), periodo='Semana',
                                                 horas_trabajadas=8, tarifa_aplicada=50, total_pagado=400)

    def setUp(self):
        self.client.force_login(_crear_staff('contador', grupos=['Contabilidad']))

    def test_ve_listas_fichas_y_reportes(self):
        for url in (reverse('admin:comercial_compra_changelist'),
                    reverse('admin:comercial_compra_change', args=[self.compra.pk]),
                    reverse('admin:nomina_recibonomina_changelist'),
                    reverse('admin:nomina_recibonomina_change', args=[self.recibo.pk]),
                    reverse('reportes:gastos'), reverse('reportes:nomina')):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        selector = self.client.get(reverse('reportes:selector'))
        for nombre in ('gastos', 'nomina', 'balanza'):
            self.assertContains(selector, reverse(f'reportes:{nombre}'))

    def test_no_cambia_nada(self):
        compras, recibos = reverse('admin:comercial_compra_changelist'), reverse('admin:nomina_recibonomina_changelist')
        self.assertNotContains(self.client.get(compras), 'carga-masiva/')
        for url in (reverse('admin:compra_carga_masiva'), reverse('admin:comercial_compra_add')):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse('admin:compra_carga_masiva')).status_code, 403)
        self.client.post(recibos, {'action': 'marcar_como_pagado', '_selected_action': [self.recibo.pk]})
        self.recibo.refresh_from_db()
        self.assertEqual(self.recibo.estado, 'CALCULADO')
        self.client.post(compras, {'action': 'cambiar_forma_pago', '_selected_action': [self.compra.pk],
                                   'confirmar': 'si', 'forma': 'DUENO'})
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.forma_pago, 'CUENTA')

    def test_de_eventos_solo_ve_compras(self):
        menu = {m['object_name'] for a in self.client.get(reverse('admin:index')).context['available_apps']
                if a['app_label'] == 'comercial' for m in a['models']}
        self.assertEqual(menu, {'Compra'})
        self.assertEqual(self.client.get(reverse('admin:comercial_movimientoinventario_changelist')).status_code, 403)


class RenombraGruposTest(TestCase):
    """`comercial.0153`: cada quien conserva su grupo, solo cambia el nombre."""
    migracion = import_module('comercial.migrations.0153_renombra_grupos')

    def _usuario_en(self, grupo):
        u = User.objects.create_user(f'u{grupo}')
        u.groups.add(Group.objects.create(name=grupo))
        return u

    def test_renombra_y_regresa(self):
        usuarios = {g: self._usuario_en(g) for g in ('Ventas', 'Vendedor', 'Nómina', 'Contabilidad')}
        self.migracion.adelante(apps, None)
        for antes, ahora in (('Ventas', 'Encargado'), ('Vendedor', 'Ventas'), ('Nómina', 'Staff'),
                             ('Contabilidad', 'Contabilidad')):
            self.assertEqual([g.name for g in usuarios[antes].groups.all()], [ahora])
        self.migracion.atras(apps, None)
        for antes, u in usuarios.items():
            self.assertEqual([g.name for g in u.groups.all()], [antes])

    def test_no_junta_grupos(self):
        self._usuario_en('Nómina')
        self._usuario_en('Staff')
        with self.assertRaises(RuntimeError):
            self.migracion.adelante(apps, None)
