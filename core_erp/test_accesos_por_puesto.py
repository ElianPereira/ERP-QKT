"""Cada puesto ve en los menús solo lo que puede abrir, y de dinero solo lo de su trabajo."""
import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Compra, Cotizacion, Gasto, Insumo, PlantillaBarra, SubProducto
from comunicacion.models import ComunicacionCliente, Pendiente
from core_erp.test_utils import login_superuser_con_totp
from nomina.models import Empleado, ReciboNomina

GRUPOS = ('Encargado', 'Ventas', 'Contabilidad', 'Staff')
STORAGES_PRUEBA = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'privado': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


def _usuario(grupo):
    u = User.objects.create_user(f'u{grupo}', password='x', is_staff=True)
    u.groups.add(Group.objects.get(name=grupo))
    return u


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos', verbosity=0)

    def enlaces(self):
        """Todos los enlaces del inicio: barra superior, menú lateral y panel."""
        html = self.client.get(reverse('admin_dashboard')).content.decode()
        return set(re.findall(r'href="(/admin/[^"#]*)"', html)) - {'/admin/logout/'}


class MenusTest(_Base):
    def _abrir_todos(self):
        enlaces = self.enlaces()
        for url in sorted(enlaces):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url, follow=True).status_code, 200)
        return enlaces

    def test_todo_enlace_que_ve_un_puesto_abre(self):
        # A la vendedora «Mis comisiones» le exige su ficha de empleada.
        esperado = {'Encargado': {'calendario_unificado', 'cartera_cxc', 'reportes:selector'},
                    'Ventas': {'calendario_unificado', 'ventas:mis_comisiones'},
                    'Contabilidad': {'reportes:selector'}, 'Staff': {'mis_recibos'}}
        barra = {'calendario_unificado', 'cartera_cxc', 'reportes:selector', 'ventas:mis_comisiones', 'mis_recibos'}
        for grupo in GRUPOS:
            with self.subTest(grupo=grupo):
                usuario = _usuario(grupo)
                if grupo == 'Ventas':
                    ficha = Empleado.objects.create(nombre='Vendedora', puesto='VENTAS')
                    Empleado.objects.filter(pk=ficha.pk).update(usuario=usuario)
                self.client.force_login(usuario)
                enlaces = self._abrir_todos()
                self.assertEqual({n for n in barra if reverse(n) in enlaces}, esperado[grupo])

    def test_todo_enlace_de_direccion_abre(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.com', 'x'))
        self.assertIn(reverse('admin:manual_descargamanual_changelist'), self._abrir_todos())


@override_settings(STORAGES=STORAGES_PRUEBA)
class MisRecibosTest(_Base):
    def setUp(self):
        self.usuario = _usuario('Staff')
        self.client.force_login(self.usuario)
        self.ana = Empleado.objects.create(nombre='Ana', usuario=self.usuario)
        self.mio = self._recibo(self.ana, 'Semana mia')
        self.ajeno = self._recibo(Empleado.objects.create(nombre='Beto'), 'Semana ajena')

    def _recibo(self, empleado, periodo, **extra):
        r = ReciboNomina(empleado=empleado, periodo=periodo, horas_trabajadas=8, tarifa_aplicada=50,
                         total_pagado=400, **extra)
        r.archivo_pdf.save('r.pdf', ContentFile(b'%PDF-1.4'), save=False)
        r.save()
        return r

    def test_solo_ve_y_descarga_los_suyos(self):
        cancelado = self._recibo(self.ana, 'Semana cancelada', estado='CANCELADO')
        html = self.client.get(reverse('mis_recibos') + f'?empleado={self.ajeno.empleado_id}').content.decode()
        self.assertIn('Semana mia', html)
        self.assertNotIn('Semana ajena', html)
        self.assertNotIn('Semana cancelada', html)
        self.assertEqual(self.client.get(reverse('mi_recibo_pdf', args=[self.mio.pk])).status_code, 200)
        for r in (self.ajeno, cancelado):
            self.assertEqual(self.client.get(reverse('mi_recibo_pdf', args=[r.pk])).status_code, 404)
        for r in (self.mio, self.ajeno):
            url = reverse('descargar_archivo_privado', args=['nomina', 'recibonomina', 'archivo_pdf', r.pk])
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_sin_ficha_o_dado_de_baja_no_ve_nada(self):
        Empleado.objects.filter(pk=self.ana.pk).update(activo=False)
        self.assertContains(self.client.get(reverse('mis_recibos')), 'todavía no está ligado')
        self.assertEqual(self.client.get(reverse('mi_recibo_pdf', args=[self.mio.pk])).status_code, 404)

    def test_otro_puesto_no_entra(self):
        self.client.force_login(_usuario('Ventas'))
        self.assertEqual(self.client.get(reverse('mis_recibos')).status_code, 403)

    def test_direccion_va_a_la_lista(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.com', 'x'))
        self.assertRedirects(self.client.get(reverse('mis_recibos')), reverse('admin:nomina_recibonomina_changelist'))


class NumerosDelEncargadoTest(_Base):
    def setUp(self):
        self.client.force_login(_usuario('Encargado'))
        self.insumo = Insumo.objects.create(nombre='Hielo', unidad_medida='kg', costo_unitario=Decimal('77.31'))

    def _html(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, url)
        return r.content.decode()

    def test_reportes_y_pantallas_de_direccion_cerrados(self):
        for nombre in ('reportes:rentabilidad', 'reportes:cotizaciones', 'reportes:pagos', 'reportes:cortesias',
                       'reportes:gastos', 'reportes:kooxi',
                       'admin:comercial_costosbarra_changelist', 'admin:comunicacion_hallazgo_changelist'):
            with self.subTest(vista=nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)

    def test_el_panel_no_trae_lo_cobrado(self):
        panel = self.client.get(reverse('admin_dashboard')).context['panel']
        self.assertIsNone(panel['cobrado'])
        self.assertIsNone(panel['mes'])
        self.assertIsNotNone(panel['por_cobrar'])

    def test_no_ve_costos_y_si_guarda_sin_ellos(self):
        SubProducto.objects.create(nombre='Hielera')
        PlantillaBarra.objects.get_or_create(categoria='HIELO', defaults={'grupo': 'HIELO', 'insumo': self.insumo})
        lista = reverse('admin:comercial_insumo_changelist')
        ficha = reverse('admin:comercial_insumo_change', args=[self.insumo.pk])
        for url in (lista, ficha, reverse('admin:comercial_plantillabarra_changelist'),
                    reverse('admin:comercial_subproducto_changelist'), reverse('admin:comercial_producto_add')):
            with self.subTest(url=url):
                html = self._html(url)
                for texto in ('77.31', 'costo_unitario', 'costo_insumo', 'costo_display', 'margen_ganancia'):
                    self.assertNotIn(texto, html)
        self.client.post(lista, {'form-TOTAL_FORMS': 1, 'form-INITIAL_FORMS': 1, 'form-0-id': self.insumo.pk,
                                 'form-0-factor_rendimiento': '3', 'form-0-categoria': self.insumo.categoria,
                                 'form-0-costo_unitario': '1', '_save': 'Guardar'})
        self.insumo.refresh_from_db()
        self.assertEqual((self.insumo.factor_rendimiento, self.insumo.costo_unitario), (3, Decimal('77.31')))

    def test_da_de_alta_un_insumo_con_su_costo(self):
        alta = reverse('admin:comercial_insumo_add')
        self.assertIn('costo_unitario', self._html(alta))
        r = self.client.post(alta, {
            'nombre': 'Limón', 'presentacion': '', 'categoria': self.insumo.categoria, 'unidad_medida': 'kg',
            'costo_unitario': '25.50', 'factor_rendimiento': '1', 'cantidad_stock': '0', 'stock_minimo': '0'})
        self.assertEqual(r.status_code, 302)
        nuevo = Insumo.objects.get(nombre='Limón')
        self.assertEqual(nuevo.costo_unitario, Decimal('25.50'))
        self.assertNotIn('25.5', self._html(reverse('admin:comercial_insumo_change', args=[nuevo.pk])))

    def test_sube_y_clasifica_compras_sin_mover_la_forma_de_pago(self):
        compra = Compra.objects.create(proveedor_nombre='Hielera', total=116, subtotal=100, iva=16)
        Gasto.objects.create(compra=compra, descripcion='Bolsa de hielo', cantidad=1, precio_unitario=100, total_linea=100)
        lista = reverse('admin:comercial_compra_changelist')
        html = self._html(lista)
        self.assertIn('carga-masiva/', html)
        self.assertNotIn('cambiar_forma_pago', html)
        self._html(reverse('admin:compra_carga_masiva'))
        self._html(reverse('admin:comercial_compra_add'))
        self.assertIn('Bolsa de hielo', self._html(reverse('admin:comercial_compra_change', args=[compra.pk])))
        self.client.post(lista, {'form-TOTAL_FORMS': 1, 'form-INITIAL_FORMS': 1, 'form-0-id': compra.pk,
                                 'form-0-categoria': 'LIMPIEZA', '_save': 'Guardar'})
        self.client.post(lista, {'action': 'cambiar_forma_pago', '_selected_action': [compra.pk],
                                 'forma': 'EFECTIVO', 'confirmar': 'si'})
        compra.refresh_from_db()
        self.assertEqual((compra.categoria, compra.forma_pago), ('LIMPIEZA', 'CUENTA'))
        self.assertEqual(self.client.get(reverse('admin:comercial_compra_delete', args=[compra.pk])).status_code, 403)

    def test_la_barra_se_ve_en_cantidades(self):
        cot = Cotizacion.objects.create(
            cliente=Cliente.objects.create(nombre='Ana'), nombre_evento='Boda', num_personas=80,
            fecha_evento=date.today() + timedelta(days=40), incluye_cerveza=True)
        html = self._html(reverse('admin:comercial_cotizacion_change', args=[cot.pk]))
        self.assertIn('Cerveza (caguamas)', html)
        for texto in ('factor_utilidad_barra', 'Costo total', 'utilidad: x', 'Reporte Ejecutivo'):
            self.assertNotIn(texto, html)
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.com', 'x'))
        html = self._html(reverse('admin:comercial_cotizacion_change', args=[cot.pk]))
        for texto in ('factor_utilidad_barra', 'Costo total', 'utilidad: x'):
            self.assertIn(texto, html)

    def test_no_ve_avisos_ni_pendientes_de_direccion(self):
        for titulo, rol, tomado in (('Del encargado', 'ENCARGADO', False), ('Margen negativo', 'DIRECCION', False),
                                    ('Lo tomó Dirección', 'DIRECCION', True)):
            Pendiente.objects.create(titulo=titulo, rol=rol, tomado_por_direccion=tomado, vence_en=timezone.now())
        html = self._html(reverse('admin:comunicacion_pendiente_changelist'))
        self.assertIn('Del encargado', html)
        self.assertIn('Lo tomó Dirección', html)
        self.assertNotIn('Margen negativo', html)
        ComunicacionCliente.objects.create(canal='WHATSAPP', tipo='OTRO', destinatario='resumen-direccion', cuerpo='Caja')
        ComunicacionCliente.objects.create(canal='WHATSAPP', tipo='COTIZACION', destinatario='cliente-visible')
        html = self._html(reverse('admin:comunicacion_comunicacioncliente_changelist'))
        self.assertIn('cliente-visible', html)
        self.assertNotIn('resumen-direccion', html)

    def test_tablero_de_kooxi_sin_costo(self):
        html = self._html(reverse('admin:comunicacion_tablero_agente'))
        self.assertIn('Lo que no supo contestar', html)
        for texto in ('Costo de la IA', 'Consumo por modelo', 'cuánto costó'):
            self.assertNotIn(texto, html)
        self.assertNotIn('USD', html)
        self.assertIn('Actividad por canal', html)
