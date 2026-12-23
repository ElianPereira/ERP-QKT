"""El precio con IVA que teclea el propietario es el que se exhibe y el que se cobra."""
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, Descuento, ItemCotizacion, Producto
from comercial.services import calcular_desglose_proporcional
from comercial.services_catalogo import precio_publico
from comercial.services_descuentos import DescuentoService
from comercial.views_cotizador import _agregar_item, estimar_total
from core_erp import impuestos
from core_erp.test_utils import login_superuser_con_totp

migracion = import_module('comercial.migrations.0134_precios_exactos_con_iva')


def _producto(precio, **extra):
    datos = {'nombre': f'Extra {precio}', 'visible_cotizador': True, 'cotizador_evento': True,
             'grupo_cotizador': 'EXTRAS', 'precio_venta_fijo': impuestos.sin_iva_preciso(Decimal(precio))}
    producto = Producto.objects.create(**{**datos, **extra})
    producto.refresh_from_db()
    return producto


class PrecisionTest(SimpleTestCase):

    def test_ida_y_vuelta_exacta_por_cantidad(self):
        for n in (1, 2, 3, 10, 50, 150, 300):
            for cts in list(range(1, 60000, 487)) + [49999, 50000, 80000, 240000]:
                precio = Decimal(cts) / 100
                self.assertEqual(impuestos.con_iva(impuestos.sin_iva_preciso(precio) * n), precio * n)


class PrecioExactoTest(TestCase):

    def setUp(self):
        self.cliente = Cliente.objects.create(nombre='Cliente', telefono='9990000000')

    def _cotizacion(self, **extra):
        return Cotizacion.objects.create(**{
            'cliente': self.cliente, 'nombre_evento': 'Evento', 'num_personas': 50, 'estado': 'COTIZADA',
            'fecha_evento': timezone.localdate() + timezone.timedelta(days=60), **extra})

    def test_catalogo_cotizador_y_cotizacion_dan_el_precio_capturado(self):
        for precio in ('2400.00', '800.00', '500.00', '649.50'):
            with self.subTest(precio=precio):
                producto = _producto(precio)
                self.assertEqual(precio_publico(producto), Decimal(precio))
                cot = self._cotizacion()
                _agregar_item(cot, producto)
                cot.refresh_from_db()
                self.assertEqual(cot.precio_final, Decimal(precio))
                self.assertEqual(cot.subtotal + cot.iva, cot.precio_final)

    def test_total_del_cotizador_igual_al_de_la_cotizacion(self):
        productos = [_producto('2400.00'), _producto('800.00'),
                     _producto('180.00', cantidad_por_persona=True, factor_personas=1)]
        estimado = estimar_total(servicio='EVENTO', num_personas=150, extras_ids=[p.pk for p in productos])
        self.assertEqual(estimado['total'], Decimal('30200.00'))
        cot = self._cotizacion()
        for producto, cantidad in zip(productos, (1, 1, 150)):
            _agregar_item(cot, producto, cantidad)
        cot.refresh_from_db()
        self.assertEqual(cot.precio_final, Decimal('30200.00'))

    def test_descuento_y_desglose_del_pago_cuadran(self):
        cot = self._cotizacion()
        _agregar_item(cot, _producto('2400.00'))
        regla = Descuento.objects.create(nombre='Diez', tipo_valor='PORCENTAJE', valor=Decimal('10'), modo='MANUAL')
        DescuentoService.aplicar(cot, regla)
        cot.refresh_from_db()
        self.assertEqual(cot.precio_final, Decimal('2160.00'))
        self.assertEqual(cot.subtotal - cot.descuento + cot.iva, cot.precio_final)
        d = calcular_desglose_proporcional(cot.precio_final, cot)
        self.assertEqual(d['subtotal'] + d['iva'], cot.precio_final)
        self.assertLessEqual(abs(d['iva'] - impuestos.iva_de(d['subtotal'])), Decimal('0.01'))

    def test_cortesia_total_queda_en_cero(self):
        cot = self._cotizacion()
        _agregar_item(cot, _producto('2400.00'))
        regla = Descuento.objects.create(nombre='Cortesía', tipo_valor='PORCENTAJE', valor=Decimal('100'), modo='MANUAL')
        DescuentoService.aplicar(cot, regla)
        cot.refresh_from_db()
        self.assertEqual((cot.precio_final, cot.iva), (Decimal('0.00'), Decimal('0.00')))

    def test_cotizacion_anterior_no_cambia_al_reguardarla(self):
        cot = self._cotizacion()
        producto = _producto('2400.00')
        ItemCotizacion.objects.create(cotizacion=cot, producto=producto, precio_unitario=Decimal('2068.97'))
        migracion.corregir(apps, None)
        cot = Cotizacion.objects.get(pk=cot.pk)
        cot.save()
        cot.refresh_from_db()
        self.assertEqual((cot.subtotal, cot.iva, cot.precio_final),
                         (Decimal('2068.97'), Decimal('331.04'), Decimal('2400.01')))

    def test_paquete_al_precio_de_sus_componentes_no_es_margen_negativo(self):
        hijo = _producto('800.00')
        paquete = _producto('2400.00', es_paquete=True)
        paquete.productos_incluidos.create(producto_hijo=hijo, cantidad=Decimal('3'))
        paquete.full_clean()

    def test_admin_muestra_los_conceptos_sin_ceros_de_mas(self):
        cot = self._cotizacion()
        _agregar_item(cot, _producto('2400.00'))
        ItemCotizacion.objects.create(cotizacion=cot, descripcion='Manual', precio_unitario=Decimal('1500'))
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', password='x'))
        html = self.client.get(reverse('admin:comercial_cotizacion_change', args=[cot.pk])).content.decode()
        self.assertIn('value="2068.965517"', html)
        self.assertIn('value="1500.00"', html)
        self.assertNotIn('1500.000000', html)
        self.assertIn('$2,400.00', html)  # el importe del concepto se ve con IVA


class MigracionPreciosTest(TestCase):

    def test_recupera_pesos_cerrados_y_es_idempotente(self):
        casos = {
            '2068.97': '2400.00', '689.66': '800.00', '431.03': '500.00',  # centavo de más o de menos
            '1724.14': '2000.00', '600.00': '696.00',                      # ya salían exactos
            '3448.2672': '3999.99', '560.3448': '650.00',                  # capturados con 4 decimales
            '829.88': '962.66',                                            # sin pesos cerrados: no se inventa
        }
        for base in casos:
            Producto.objects.create(nombre=base, precio_venta_fijo=Decimal(base))
        sin_precio = Producto.objects.create(nombre='Calculado')
        migracion.corregir(apps, None)
        primera = dict(Producto.objects.values_list('nombre', 'precio_venta_fijo'))
        for base, precio in casos.items():
            self.assertEqual(impuestos.con_iva(primera[base]), Decimal(precio), base)
        self.assertIsNone(primera[sin_precio.nombre])
        migracion.corregir(apps, None)
        self.assertEqual(dict(Producto.objects.values_list('nombre', 'precio_venta_fijo')), primera)

    def test_todo_precio_en_pesos_se_recupera(self):
        for pesos in range(1, 20001, 3):
            precio = Decimal(pesos)
            self.assertEqual(migracion.precio_capturado(impuestos.sin_iva(precio)), precio)
