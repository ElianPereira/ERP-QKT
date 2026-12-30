"""Costo por producto y pantalla «Costos» (Issue #587, fase 2)."""
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from comercial.models import (
    ComponenteProducto,
    Insumo,
    Producto,
    ProductoComponente,
    Proveedor,
    RecetaSubProducto,
    SubProducto,
)
from comercial.services_costos import productos_en_venta, resumen_costo
from core_erp.test_utils import login_superuser_con_totp

migracion = import_module('comercial.migrations.0145_datos_costo_producto')


def D(v):
    return Decimal(v)


class CostoRealTest(TestCase):
    def test_con_factura_el_iva_no_es_costo(self):
        p = Producto.objects.create(nombre='Taquiza', precio_venta_fijo=D('2000.00'), costo_unidad=D('1160.00'))
        self.assertEqual(resumen_costo(p), {
            'precio': D('2320.00'), 'precio_neto': D('2000.00'), 'costo': D('1160.00'),
            'ganancia': D('840.00'), 'porcentaje': D('42')})
        p.costo_con_factura = True
        self.assertEqual(p.costo_real(), D('1000.00'))
        self.assertEqual(resumen_costo(p)['porcentaje'], D('50'))

    def test_sin_costo_no_se_inventa_salvo_lo_nuestro(self):
        p = Producto.objects.create(nombre='Sillas', precio_venta_fijo=D('100.00'))
        self.assertIsNone(p.costo_real())
        self.assertIsNone(resumen_costo(p)['ganancia'])
        p.origen = 'PROPIO'
        self.assertEqual(p.costo_real(), D('0.00'))

    def test_la_receta_vale_mientras_no_se_escriba_el_costo(self):
        insumo = Insumo.objects.create(nombre='Hielo', unidad_medida='kg', costo_unitario=D('10.00'))
        sub = SubProducto.objects.create(nombre='Hielera')
        RecetaSubProducto.objects.create(subproducto=sub, insumo=insumo, cantidad=D('3'))
        p = Producto.objects.create(nombre='Hielera', precio_venta_fijo=D('100.00'))
        ComponenteProducto.objects.create(producto=p, subproducto=sub, cantidad=D('2'))
        self.assertEqual(p.costo_real(), D('60.00'))
        p.costo_unidad = D('45.00')
        self.assertEqual(p.costo_real(), D('45.00'))

    def test_un_paquete_suma_costos_y_puede_ser_mas_barato_que_sus_partes(self):
        paquete = Producto.objects.create(nombre='Fiesta', es_paquete=True, precio_venta_fijo=D('250.00'))
        mesa = Producto.objects.create(nombre='Mesa', precio_venta_fijo=D('200.00'), costo_unidad=D('80.00'))
        silla = Producto.objects.create(nombre='Silla', precio_venta_fijo=D('100.00'))
        renta = Producto.objects.create(nombre='Renta', precio_venta_fijo=D('4000.00'))
        for hijo, fijo in ((mesa, False), (silla, False), (renta, True)):
            ProductoComponente.objects.create(producto_padre=paquete, producto_hijo=hijo, cantidad=1, fijo_por_evento=fijo)
        self.assertIsNone(paquete.costo_real())   # falta el de la silla; la renta va aparte
        Producto.objects.filter(pk=silla.pk).update(costo_unidad=D('30.00'))
        self.assertEqual(paquete.costo_real(), D('110.00'))
        paquete.full_clean()   # $250 es menos que $300 (la suma de precios), pero no pierde
        paquete.precio_venta_fijo = D('100.00')
        with self.assertRaises(ValidationError):
            paquete.full_clean()


class PantallaCostosTest(TestCase):
    def setUp(self):
        self.url = reverse('costos_productos')
        self.taquiza = Producto.objects.create(
            nombre='Taquiza', precio_venta_fijo=D('2000.00'), visible_cotizador=True, cotizador_evento=True,
            grupo_cotizador='ALIMENTOS', cantidad_por_persona=True, factor_personas=10)
        self.sillas = Producto.objects.create(
            nombre='Sillas', precio_venta_fijo=D('100.00'), visible_cotizador=True, grupo_cotizador='MOBILIARIO')
        self.proveedor = Proveedor.objects.create(nombre='Trompo Sur')

    def _entrar(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.mx', 'x'))

    def _post(self, **por_producto):
        filas = list(productos_en_venta().filter(es_paquete=False))
        datos = {'form-TOTAL_FORMS': len(filas), 'form-INITIAL_FORMS': len(filas)}
        for i, p in enumerate(filas):
            datos |= {f'form-{i}-id': p.pk, f'form-{i}-origen': p.origen, f'form-{i}-minutos_antes': p.minutos_antes,
                      f'form-{i}-precio_venta_fijo': resumen_costo(p)['precio']}
            datos |= {f'form-{i}-{k}': v for k, v in por_producto.get(p.nombre, {}).items()}
        return self.client.post(self.url, datos)

    def test_solo_direccion(self):
        call_command('crear_grupos_permisos', verbosity=0)
        for grupo in ('Encargado', 'Contabilidad', 'Ventas'):
            usuario = User.objects.create_user(f'u_{grupo}', password='x', is_staff=True)
            usuario.groups.add(Group.objects.get(name=grupo))
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(self.url).status_code, 403, grupo)
        self.client.force_login(User.objects.get(username='u_Encargado'))
        ficha = self.client.get(reverse('admin:comercial_producto_change', args=[self.taquiza.pk])).content.decode()
        self.assertNotIn('costo_unidad', ficha)
        self.assertNotIn('Te queda', self.client.get(reverse('admin:comercial_producto_changelist')).content.decode())

    def test_guarda_deja_historial_y_no_toca_lo_demas(self):
        self._entrar()
        html = self.client.get(self.url).content.decode()
        filas = list(productos_en_venta().filter(es_paquete=False))
        faltan = sum(p.costo_real() is None for p in filas)
        self.assertIn(f'{faltan} de {len(filas)} productos sin costo', html)
        self.assertIn('por cada 10 personas', html)
        r = self._post(Taquiza={'origen': 'SUBCONTRATADO', 'proveedor': self.proveedor.pk, 'costo_unidad': '1160.00',
                                'costo_con_factura': 'on', 'minutos_antes': '120', 'precio_venta_fijo': '2400.00'})
        self.assertRedirects(r, self.url)
        self.taquiza.refresh_from_db()
        self.assertEqual((self.taquiza.origen, self.taquiza.proveedor, self.taquiza.costo_real()),
                         ('SUBCONTRATADO', self.proveedor, D('1000.00')))
        self.assertEqual((self.taquiza.minutos_antes, resumen_costo(self.taquiza)['precio']), (120, D('2400.00')))
        self.assertTrue(self.taquiza.visible_cotizador)
        nota = LogEntry.objects.get()
        self.assertEqual(nota.object_id, str(self.taquiza.pk))
        self.assertIn('Precio con IVA: 2320.00 → 2400.00', nota.change_message)
        self.assertIn('Te cuesta: vacío → 1160.00', nota.change_message)

    def test_guardar_sin_cambios_no_mueve_el_precio(self):
        self._entrar()
        antes = Producto.objects.get(pk=self.taquiza.pk).precio_venta_fijo
        self._post()
        self.assertEqual(Producto.objects.get(pk=self.taquiza.pk).precio_venta_fijo, antes)
        self.assertFalse(LogEntry.objects.exists())

    def test_un_precio_que_pierde_no_se_guarda_y_dice_por_que(self):
        self._entrar()
        r = self._post(Taquiza={'costo_unidad': '9000.00'}, Sillas={'costo_unidad': '10.00'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'margen negativo')
        self.sillas.refresh_from_db()
        self.assertIsNone(self.sillas.costo_unidad)

    def test_la_ficha_y_la_lista_muestran_lo_que_queda(self):
        self._entrar()
        Producto.objects.filter(pk=self.taquiza.pk).update(costo_unidad=D('1000.00'))
        ficha = self.client.get(reverse('admin:comercial_producto_change', args=[self.taquiza.pk])).content.decode()
        self.assertIn('$1,000.00 por unidad (50 % de lo que cobras)', ficha)
        self.assertIn('Te queda', self.client.get(reverse('admin:comercial_productoeventos_changelist')).content.decode())

    def _producto_con_receta(self, n):
        insumo = Insumo.objects.create(nombre=f'Insumo {n}', unidad_medida='kg', costo_unitario=D('10.00'))
        sub = SubProducto.objects.create(nombre=f'Sub {n}')
        RecetaSubProducto.objects.create(subproducto=sub, insumo=insumo, cantidad=D('3'))
        producto = Producto.objects.create(nombre=f'Con receta {n}', precio_venta_fijo=D('100.00'),
                                           visible_cotizador=True, cotizador_evento=True)
        ComponenteProducto.objects.create(producto=producto, subproducto=sub, cantidad=D('2'))

    def test_las_listas_no_consultan_la_receta_producto_por_producto(self):
        self._entrar()
        urls = [reverse('admin:comercial_productoeventos_changelist'), reverse('admin:comercial_producto_changelist'),
                reverse('costos_productos')]

        def consultas(url):
            self.client.get(url)
            with CaptureQueriesContext(connection) as capturadas:
                self.assertContains(self.client.get(url), 'Con receta 0')
            return len(capturadas)

        self._producto_con_receta(0)
        antes = [consultas(url) for url in urls]
        for n in range(1, 11):
            self._producto_con_receta(n)
        self.assertEqual([consultas(url) for url in urls], antes)


class DatosCostoTest(TestCase):
    def test_marca_quien_lo_pone_sin_tocar_precios(self):
        casos = {
            'Taquiza Para Evento': ('ALIMENTOS', 'SUBCONTRATADO'), 'Botanas': ('ALIMENTOS', 'SUBCONTRATADO'),
            'Servicio De Mesero Para Evento': ('SERVICIOS', 'SUBCONTRATADO'), 'Mesas y sillas': ('MOBILIARIO', 'SUBCONTRATADO'),
            'Brincolín': ('MOBILIARIO', 'PROPIO'), 'Mamparas Doradas': ('MOBILIARIO', 'PROPIO'),
            'Carrito de Bolis': ('EXTRAS', 'PROPIO'), 'Set de Estimulación Temprana': ('EXTRAS', 'PROPIO'),
            'DJ': ('EXTRAS', ''),
        }
        for nombre, (grupo, _) in casos.items():
            Producto.objects.create(nombre=nombre, grupo_cotizador=grupo, precio_venta_fijo=D('100.00'))
        refrescos = Producto.objects.create(nombre='Refrescos', componente_barra='REFRESCOS',
                                            descripcion_corta='Incluye hielo y vasos.')
        migracion.aplicar(apps, None)
        migracion.aplicar(apps, None)
        for nombre, (_, origen) in casos.items():
            p = Producto.objects.get(nombre=nombre)
            self.assertEqual((p.origen, p.precio_venta_fijo), (origen, D('100.00')), nombre)
        self.assertEqual(Producto.objects.get(nombre='Taquiza Para Evento').proveedor.nombre, 'Trompo Sur')
        self.assertEqual(Proveedor.objects.count(), 1)
        refrescos.refresh_from_db()
        self.assertEqual((refrescos.origen, refrescos.descripcion_corta), ('COMPRADO', 'Incluye barman, hielo y vasos.'))
