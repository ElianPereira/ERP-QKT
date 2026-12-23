"""Vender lo mismo desde el admin, la web y Kooxi (repaso costo-precio-venta, 2026-12-23):
cantidades y renta automáticas, precio fijo para Ventas y barra vendida como producto."""
from datetime import timedelta
from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth.models import Group, User
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, ItemCotizacion, Producto, ProductoComponente
from comercial.services import CalculadoraBarraService
from comercial.views import generar_lista_compras_barra
from core_erp import impuestos
from core_erp.test_utils import login_superuser_con_totp


def producto(nombre, precio, **extra):
    campos = {'visible_cotizador': True, 'cotizador_evento': True, **extra}
    return Producto.objects.create(
        nombre=nombre, precio_venta_fijo=impuestos.sin_iva_preciso(Decimal(precio)), **campos)


POR_10 = {'cantidad_por_persona': True, 'factor_personas': 10}


class BaseConceptos(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.renta = producto('Renta la Quinta', '4000', rol_cotizador='BASE_EVENTO')
        cls.hora = producto('Hora extra', '550', rol_cotizador='HORA_EXTRA')
        cls.mesas = producto('Paquete Básico De Mobiliario', '1500', **POR_10)
        cls.cerveza = producto('Cerveza Nacional', '650', componente_barra='CERVEZA', **POR_10)
        cls.basico = producto('Básico', '1500', rol_cotizador='BASE_PASADIA_BASICO')
        cls.persona = producto('Persona extra', '100', rol_cotizador='PERSONA_EXTRA_PASADIA')
        cls.cliente = Cliente.objects.create(nombre='Ana', telefono='9991112233')

    def cotizacion(self, **extra):
        return Cotizacion.objects.create(**{
            'cliente': self.cliente, 'nombre_evento': 'Fiesta', 'num_personas': 80, 'horas_servicio': 6,
            'fecha_evento': timezone.localdate() + timedelta(days=60), **extra})


class CapturaEnAdminTest(BaseConceptos):
    def entrar(self, vendedora=False):
        if vendedora:
            call_command('crear_grupos_permisos', verbosity=0)
            u = User.objects.create_user('ana', password='x' * 12, is_staff=True)
            u.groups.add(Group.objects.get(name='Vendedor'))
            self.client.force_login(u)
        else:
            login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@x.mx', 'x' * 12))

    def guardar(self, cot=None, items=(), **extra):
        """Manda el formulario tal como lo pinta el admin, con los cambios indicados."""
        url = reverse('admin:comercial_cotizacion_change', args=[cot.pk]) if cot else \
            reverse('admin:comercial_cotizacion_add')
        pagina = self.client.get(url)
        self.assertEqual(pagina.status_code, 200)
        datos = {}
        forma = pagina.context['adminform'].form
        for nombre in forma.fields:
            valor = forma[nombre].value()
            if valor is not None and valor is not False:
                datos[nombre] = 'on' if valor is True else str(valor)
        for fs in pagina.context['inline_admin_formsets']:
            f = fs.formset.management_form
            datos.update({f.add_prefix(k): f[k].value() for k in f.fields})
        for i, item in enumerate(items):
            datos.update({f'items-{i}-{k}': str(v) for k, v in item.items()})
        existentes = int(datos.get('items-INITIAL_FORMS', 0))
        datos['items-TOTAL_FORMS'] = max(existentes, len(items))
        datos.update({
            'cliente': self.cliente.pk, 'tipo_servicio': 'EVENTO', 'nombre_evento': 'Fiesta',
            'fecha_evento': (timezone.localdate() + timedelta(days=60)).isoformat(),
            'hora_inicio': '14:00', 'hora_fin': '20:00', 'num_personas': '80', 'estado': 'BORRADOR',
            **{k: str(v) for k, v in extra.items()}})
        r = self.client.post(url, datos)
        errores = '' if r.status_code == 302 else (r.context['errors'] if r.context else r.content[:300])
        self.assertEqual(r.status_code, 302, errores)
        self.avisos = ' '.join(str(m) for m in get_messages(r.wsgi_request))
        cot = cot or Cotizacion.objects.latest('id')
        cot = Cotizacion.objects.get(pk=cot.pk)
        return cot

    def cantidades(self, cot):
        return {i.producto.nombre: int(i.cantidad) for i in cot.items.all()}

    def filas(self, cot):
        return [{'id': i.pk, 'cotizacion': cot.pk, 'producto': i.producto_id, 'descripcion': i.descripcion,
                 'cantidad': i.cantidad, 'precio_unitario': i.precio_unitario} for i in cot.items.order_by('pk')]

    def test_vendedora_cobra_lo_mismo_que_la_web(self):
        self.entrar(vendedora=True)
        cot = self.guardar(items=[{'producto': self.mesas.pk, 'precio_unitario': '1.00'}], num_personas=100)
        self.assertEqual(self.cantidades(cot), {'Renta la Quinta': 1, 'Paquete Básico De Mobiliario': 10})
        self.assertEqual(cot.precio_final, Decimal('19000.00'))  # el precio mandado a mano se ignora
        self.assertIn('Se agregó «Renta la Quinta»', self.avisos)
        self.assertEqual(cot.items.get(producto=self.mesas).descripcion, 'Paquete Básico De Mobiliario (100 Pax)')
        web = self.client.get(reverse('api_total_cotizador'), {
            'servicio': 'EVENTO', 'personas': 100, 'extras': self.mesas.pk}).json()
        self.assertEqual(Decimal(web['total']), cot.precio_final)

    def test_vendedora_no_mueve_precio_ni_descuento(self):
        self.entrar(vendedora=True)
        cot = self.guardar(items=[{'producto': self.mesas.pk}])
        filas = self.filas(cot)
        for f in filas:
            f['precio_unitario'] = '1.00'
        cot = self.guardar(cot, items=filas, descuento='5000')
        self.assertEqual((cot.precio_final, cot.descuento), (Decimal('16000.00'), Decimal('0.00')))
        # Cambiar el producto trae el precio del nuevo, no conserva el del anterior.
        filas = self.filas(cot)
        fila = next(f for f in filas if f['producto'] == self.mesas.pk)
        fila['producto'] = self.cerveza.pk
        cot = self.guardar(cot, items=filas)
        self.assertEqual(cot.precio_final, Decimal('9200.00'))
        self.assertEqual(cot.items.get(producto=self.cerveza).descripcion, 'Cerveza Nacional (80 Pax)')

    def test_vendedora_no_puede_quitar_la_renta(self):
        self.entrar(vendedora=True)
        cot = self.guardar(items=[{'producto': self.mesas.pk}])
        filas = self.filas(cot)
        next(f for f in filas if f['producto'] == self.renta.pk)['DELETE'] = 'on'
        cot = self.guardar(cot, items=filas)
        self.assertIn('Renta la Quinta', self.cantidades(cot))

    def test_direccion_si_puede_quitar_la_renta_y_poner_precio(self):
        self.entrar()
        cot = self.guardar(items=[{'producto': self.mesas.pk, 'precio_unitario': '1000.00', 'cantidad': '8'}])
        self.assertEqual(cot.items.get(producto=self.mesas).precio_unitario, Decimal('1000'))
        filas = self.filas(cot)
        next(f for f in filas if f['producto'] == self.renta.pk)['DELETE'] = 'on'
        cot = self.guardar(cot, items=filas)
        self.assertEqual(self.cantidades(cot), {'Paquete Básico De Mobiliario': 8})
        self.assertIn('no cobra la renta', self.avisos)

    def test_cambiar_personas_y_horario_actualiza_las_cantidades(self):
        self.entrar(vendedora=True)
        cot = self.guardar(items=[{'producto': self.mesas.pk}])
        cot = self.guardar(cot, items=self.filas(cot), num_personas=95, hora_fin='22:00')
        self.assertEqual(self.cantidades(cot), {
            'Renta la Quinta': 1, 'Paquete Básico De Mobiliario': 10, 'Hora extra': 2})
        self.assertEqual(cot.horas_servicio, 8)
        cot = self.guardar(cot, items=self.filas(cot), num_personas=95, hora_fin='20:00')
        self.assertNotIn('Hora extra', self.cantidades(cot))

    def test_cantidad_puesta_a_mano_se_respeta_y_se_avisa(self):
        self.entrar()
        cot = self.guardar(items=[{'producto': self.mesas.pk, 'cantidad': '5'}])
        self.assertIn('tiene 5, serían 8', self.avisos)
        cot = self.guardar(cot, items=self.filas(cot), num_personas=100)
        self.assertEqual(self.cantidades(cot)['Paquete Básico De Mobiliario'], 5)

    def test_venta_confirmada_no_se_mueve_sola(self):
        self.entrar()
        cot = self.guardar(items=[{'producto': self.mesas.pk}])
        Cotizacion.objects.filter(pk=cot.pk).update(estado='CONFIRMADA')
        cot.refresh_from_db()
        total = cot.precio_final
        cot = self.guardar(cot, items=self.filas(cot), num_personas=120, estado='CONFIRMADA')
        self.assertEqual(cot.precio_final, total)
        self.assertIn('Revisa las cantidades para 120 personas', self.avisos)

    def test_pasadia_cobra_las_personas_adicionales(self):
        self.entrar(vendedora=True)
        cot = self.guardar(tipo_servicio='PASADIA', num_personas=25)
        self.assertEqual(self.cantidades(cot), {'Básico': 1, 'Persona extra': 5})
        self.assertEqual(cot.precio_final, Decimal('2000.00'))

    def test_concepto_viejo_sin_producto_no_duplica_la_renta(self):
        self.entrar(vendedora=True)
        cot = self.cotizacion()
        ItemCotizacion.objects.create(cotizacion=cot, producto=self.mesas, cantidad=8, descripcion='Todo incluido')
        cot = self.guardar(cot, items=self.filas(cot))
        self.assertNotIn('Renta la Quinta', self.cantidades(cot))

    def test_avisa_si_la_barra_se_cobra_dos_veces(self):
        self.entrar()
        self.guardar(items=[{'producto': self.cerveza.pk}], incluye_cerveza='on')
        self.assertIn('dos veces', self.avisos)

    def test_ficha_del_producto_muestra_el_ejemplo(self):
        self.entrar()
        html = self.client.get(reverse('admin:comercial_producto_change', args=[self.cerveza.pk])).content.decode()
        self.assertIn('$650.00 por cada 10 personas. Para 80 personas: 8 × = $5,200.00', html)
        self.assertIn('data-qkt-ayuda="Para cuántas personas alcanza', html)


class BarraPorProductoTest(BaseConceptos):
    def test_la_lista_de_compras_sale_de_los_productos_sin_mover_el_precio(self):
        cot = self.cotizacion()
        self.assertEqual(generar_lista_compras_barra(cot), {})
        ItemCotizacion.objects.create(cotizacion=cot, producto=self.cerveza, cantidad=8)
        cot = Cotizacion.objects.get(pk=cot.pk)
        por_casilla = self.cotizacion(incluye_cerveza=True)
        self.assertEqual(generar_lista_compras_barra(cot), generar_lista_compras_barra(por_casilla))
        cot.save()
        self.assertEqual(cot.precio_final, Decimal('5200.00'))
        self.assertFalse(cot.items.filter(descripcion__startswith='Servicio de Barra').exists())
        self.assertIsNone(CalculadoraBarraService(cot).calcular())

    def test_barra_dentro_de_un_paquete(self):
        paquete = producto('Fiesta', '9000', es_paquete=True)
        ProductoComponente.objects.create(producto_padre=paquete, producto_hijo=self.cerveza, cantidad=1)
        cot = self.cotizacion()
        ItemCotizacion.objects.create(cotizacion=cot, producto=paquete, cantidad=1)
        self.assertEqual(cot.barra_contratada(), {'incluye_cerveza'})

    def test_hoja_de_operacion_y_filtro(self):
        from comercial.admin_filtros import PaqueteBarraFilter
        from operaciones.services_hoja import _barra

        cot = self.cotizacion()
        self.assertIsNone(_barra(cot))
        ItemCotizacion.objects.create(cotizacion=cot, producto=self.cerveza, cantidad=8)
        hoja = _barra(cot)
        self.assertEqual(hoja['barman'], '2 (por asignar)')
        self.assertTrue(hoja['insumos'])
        filtro = PaqueteBarraFilter(None, {'barra': ['basico']}, Cotizacion, None)
        self.assertEqual(list(filtro.queryset(None, Cotizacion.objects.all())), [cot])

    def test_el_cotizador_reconoce_los_refrescos_y_muestra_el_precio(self):
        producto('Refrescos Y Mezcladores', '900', grupo_cotizador='BEBIDAS', componente_barra='REFRESCOS', **POR_10)
        grupos = self.client.get(reverse('api_productos_cotizador'), {'servicio': 'EVENTO'}).json()['grupos']
        datos = {p['nombre']: p for g in grupos for p in g['productos']}
        self.assertTrue(datos['Refrescos Y Mezcladores']['es_base_refrescos'])
        self.assertEqual(datos['Cerveza Nacional']['precio_texto'], '$650.00 por cada 10 personas')

    def test_migracion_marca_las_bebidas_sin_pisar_lo_capturado(self):
        from django.apps import apps
        Producto.objects.filter(pk=self.cerveza.pk).update(componente_barra='')
        licor = producto('Licores Premium', '2000', descripcion_corta='Mi texto')
        tiffany = producto('Paquete Tiffany De Mobilairio', '1800')
        mesero = producto('Servicio De Mesero Para Evento', '700', grupo_cotizador='OTRO')
        import_module('comercial.migrations.0143_datos_componente_barra').aplicar(apps, SimpleNamespace())
        for p in (self.cerveza, licor, tiffany, mesero):
            p.refresh_from_db()
        self.assertEqual(self.cerveza.componente_barra, 'CERVEZA')
        self.assertIn('barman', self.cerveza.descripcion_corta)
        self.assertEqual((licor.componente_barra, licor.descripcion_corta), ('LICOR_PREMIUM', 'Mi texto'))
        self.assertEqual(tiffany.nombre, 'Paquete Tiffany De Mobiliario')
        self.assertEqual(mesero.grupo_cotizador, 'SERVICIOS')
