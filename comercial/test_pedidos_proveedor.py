"""Pedidos a proveedor, factura ligada y utilidad de la venta (Issue #587, fase 3)."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial import services_pedidos as svc
from comercial.models import (
    Cliente,
    Compra,
    Cotizacion,
    Gasto,
    ItemCotizacion,
    PedidoProveedor,
    Producto,
    ProductoComponente,
    Proveedor,
)
from comunicacion.models import Pendiente
from core_erp.test_utils import login_superuser_con_totp


def D(v):
    return Decimal(v)


class Base(TestCase):
    def setUp(self):
        for ruta in ('comunicacion.services_pendientes._avisar_urgente', 'comercial.signals._emitir_contrato_automatico'):
            parche = patch(ruta)
            parche.start()
            self.addCleanup(parche.stop)
        self.trompo = Proveedor.objects.create(nombre='Trompo Prueba', telefono='9991234567')
        self.taquiza = Producto.objects.create(
            nombre='Taquiza prueba', origen='SUBCONTRATADO', proveedor=self.trompo, costo_unidad=D('580.00'),
            costo_con_factura=True, precio_venta_fijo=D('1000'), cantidad_por_persona=True, factor_personas=10)
        self.mesero = Producto.objects.create(nombre='Mesero prueba', origen='SUBCONTRATADO', precio_venta_fijo=D('800'))
        self.renta = Producto.objects.create(nombre='Renta prueba', origen='PROPIO', precio_venta_fijo=D('5000'))
        self.cliente = Cliente.objects.create(nombre='Ana Prueba')

    def venta(self, *lineas, dias=60, estado='CONFIRMADA', personas=80, **campos):
        cot = Cotizacion.objects.create(cliente=self.cliente, nombre_evento='Boda', num_personas=personas,
                                        fecha_evento=timezone.localdate() + timedelta(days=dias), **campos)
        for producto, cantidad in lineas:
            ItemCotizacion.objects.create(cotizacion=cot, producto=producto, cantidad=D(cantidad))
        self.estado(cot, estado)
        return cot

    def estado(self, cot, estado):
        with self.captureOnCommitCallbacks(execute=True):
            cot.estado = estado
            cot.save(update_fields=['estado'])

    def abiertos(self, prefijo):
        return Pendiente.objects.filter(estado='ABIERTO', clave_idempotencia__startswith=prefijo)

    def compra(self, total, **kw):
        datos = dict(proveedor=self.trompo, total=D(total), subtotal=D(total), fecha_emision=timezone.localdate(),
                     cuenta_pago=None) | kw
        return Compra.objects.create(**datos)


class SincronizarTest(Base):
    def test_al_confirmar_nace_un_pedido_por_lo_subcontratado_y_un_pendiente(self):
        cot = self.venta((self.taquiza, 8), (self.mesero, 2), (self.renta, 1), estado='COTIZADA')
        self.assertFalse(PedidoProveedor.objects.exists())
        self.estado(cot, 'CONFIRMADA')
        taquiza, mesero = cot.pedidos_proveedor.order_by('id')
        self.assertEqual((taquiza.producto, taquiza.describir()), (self.taquiza, 'Taquiza prueba para 80 personas'))
        self.assertEqual((taquiza.proveedor_actual, taquiza.costo_actual), (self.trompo, D('4640.00')))
        self.assertEqual(taquiza.costo_neto, D('4000.00'))
        self.assertEqual((mesero.describir(), mesero.costo_actual), ('2 × Mesero prueba', None))
        pendiente = self.abiertos('pedir:').get()
        self.assertEqual((pendiente.rol, pendiente.severidad), ('DIRECCION', 'NORMAL'))
        self.assertIn('Taquiza prueba para 80 personas · Trompo Prueba · $4,640.00', pendiente.detalle)
        self.assertIn('2 × Mesero prueba · falta elegir proveedor · falta el costo', pendiente.detalle)
        self.assertNotIn('Ana', pendiente.titulo + pendiente.detalle)
        svc.sincronizar(cot.pk)
        self.assertEqual((cot.pedidos_proveedor.count(), self.abiertos('pedir:').count()), (2, 1))

    def test_dentro_de_un_paquete_se_multiplica_por_bloque(self):
        paquete = Producto.objects.create(nombre='Paquete prueba', es_paquete=True, precio_venta_fijo=D('3000'),
                                          cantidad_por_persona=True, factor_personas=10)
        ProductoComponente.objects.create(producto_padre=paquete, producto_hijo=self.taquiza, cantidad=D('1'))
        ProductoComponente.objects.create(producto_padre=paquete, producto_hijo=self.mesero, cantidad=D('1'),
                                          fijo_por_evento=True)
        cot = self.venta((paquete, 8), (self.mesero, 1))
        self.assertEqual({p.producto: p.cantidad for p in cot.pedidos_proveedor.all()},
                         {self.taquiza: D('8'), self.mesero: D('1')})
        sin_linea = self.venta((paquete, 5), dias=90)
        self.assertEqual({p.producto: p.cantidad for p in sin_linea.pedidos_proveedor.all()},
                         {self.taquiza: D('5'), self.mesero: D('1')})

    def test_cerca_del_evento_es_urgente_y_lo_pedido_cierra_el_pendiente(self):
        cot = self.venta((self.taquiza, 8), dias=5)
        self.assertEqual(self.abiertos('pedir:').get().severidad, 'URGENTE')
        svc.marcar_pedido(cot.pedidos_proveedor.get())
        self.assertFalse(self.abiertos('pedir:').exists())

    def test_cambio_de_cantidad_avisa_solo_si_ya_se_pidio(self):
        cot = self.venta((self.taquiza, 8))
        item = cot.items.get()

        def pedir(cantidad):
            with self.captureOnCommitCallbacks(execute=True):
                item.cantidad = D(cantidad)
                item.save()
            return cot.pedidos_proveedor.get()

        self.assertFalse(pedir(9).desactualizado)
        self.assertFalse(self.abiertos('pedcambio:').exists())
        svc.marcar_pedido(cot.pedidos_proveedor.get())
        pedido = pedir(10)
        self.assertTrue(pedido.desactualizado)
        self.assertEqual(pedido.costo_actual, D('5220.00'))  # Lo pactado no se mueve solo.
        self.assertIn('para 90 personas, ahora Taquiza prueba para 100 personas', self.abiertos('pedcambio:').get().detalle)
        svc.marcar_pedido(pedido)
        self.assertEqual(cot.pedidos_proveedor.get().costo_actual, D('5800.00'))
        self.assertFalse(self.abiertos('pedcambio:').exists())
        # Repetir el mismo cambio vuelve a avisar.
        pedir(9)
        svc.marcar_pedido(cot.pedidos_proveedor.get())
        pedir(10)
        self.assertTrue(self.abiertos('pedcambio:').exists())

    def test_un_toque_en_whatsapp_marca_lo_pedido(self):
        from comunicacion.services_pendientes import atender_boton, id_boton
        cot = self.venta((self.taquiza, 8), (self.mesero, 1), dias=5)
        boton = id_boton(self.abiertos('pedir:').get().pk, 'ok')
        with patch('comunicacion.services_pendientes.rol_de_telefono', return_value='ENCARGADO'):
            self.assertIsNone(atender_boton('x', boton))
        with patch('comunicacion.services_pendientes.rol_de_telefono', return_value='DIRECCION'):
            self.assertIn('Mesero prueba', atender_boton('x', boton))
            self.assertEqual(cot.pedidos_proveedor.get(estado='PEDIDO').producto, self.taquiza)
            PedidoProveedor.objects.filter(producto=self.mesero).update(proveedor=self.trompo)
            self.assertIn('Listo', atender_boton('x', id_boton(self.abiertos('pedir:').get().pk, 'ok')))
        self.assertFalse(cot.pedidos_proveedor.filter(estado='POR_PEDIR').exists())
        self.assertFalse(self.abiertos('pedir:').exists())

    def test_un_costo_negociado_no_se_recalcula(self):
        cot = self.venta((self.taquiza, 8))
        pedido = cot.pedidos_proveedor.get()
        pedido.costo_pactado = D('4000.00')
        svc.marcar_pedido(pedido)
        PedidoProveedor.objects.filter(pk=pedido.pk).update(cantidad=D('10'))
        svc.marcar_pedido(cot.pedidos_proveedor.get())
        self.assertEqual(cot.pedidos_proveedor.get().costo_actual, D('4000.00'))

    def test_cancelar_la_venta_avisa_solo_de_lo_pedido(self):
        cot = self.venta((self.taquiza, 8), (self.mesero, 1))
        svc.marcar_pedido(cot.pedidos_proveedor.get(producto=self.taquiza))
        self.estado(cot, 'CANCELADA')
        self.assertEqual(set(cot.pedidos_proveedor.values_list('estado', flat=True)), {'CANCELADO'})
        self.assertFalse(self.abiertos('pedir:').exists())
        detalle = self.abiertos('pedcancel:').get().detalle
        self.assertIn('Taquiza', detalle)
        self.assertNotIn('Mesero', detalle)
        self.estado(cot, 'CONFIRMADA')
        self.assertEqual(set(cot.pedidos_proveedor.values_list('estado', flat=True)), {'POR_PEDIR'})

    def test_lo_que_cancela_una_persona_no_revive(self):
        cot = self.venta((self.taquiza, 8))
        svc.cambiar_estado(cot.pedidos_proveedor.get(), 'CANCELADO')
        svc.sincronizar(cot.pk)
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'CANCELADO')
        self.assertFalse(self.abiertos('pedir:').exists())

    def test_quitar_el_concepto_cancela_el_pedido(self):
        cot = self.venta((self.taquiza, 8), (self.renta, 1))
        with self.captureOnCommitCallbacks(execute=True):
            cot.items.get(producto=self.taquiza).delete()
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'CANCELADO')

    def test_ni_historicas_ni_pasadas(self):
        pasada = self.venta((self.taquiza, 8), dias=-3)
        self.assertFalse(pasada.pedidos_proveedor.exists())
        cot = self.venta((self.taquiza, 8), estado='COTIZADA')
        Cotizacion.objects.filter(pk=cot.pk).update(es_historica=True, estado='CONFIRMADA')
        svc.sincronizar(cot.pk)
        self.assertFalse(cot.pedidos_proveedor.exists())

    def test_un_error_no_tumba_la_venta(self):
        with patch('comercial.services_pedidos.sincronizar', side_effect=RuntimeError), \
                self.assertLogs('comercial.services_pedidos', 'ERROR'):
            cot = self.venta((self.taquiza, 8))
        self.assertEqual(Cotizacion.objects.get(pk=cot.pk).estado, 'CONFIRMADA')

    def test_mensaje_sin_cliente_ni_precio(self):
        cot = self.venta((self.taquiza, 8))
        texto = svc.mensaje_proveedor(cot.pedidos_proveedor.get())
        self.assertIn('- Taquiza prueba para 80 personas', texto)
        self.assertNotIn('Ana', texto)
        self.assertNotIn('$', texto)
        self.assertTrue(svc.enlace_whatsapp(cot.pedidos_proveedor.get()).startswith('https://wa.me/529991234567?text='))


class FacturaYUtilidadTest(Base):
    def test_utilidad_pasa_de_lo_pactado_a_lo_facturado(self):
        cot = self.venta((self.taquiza, 8), (self.renta, 1))
        pedido = cot.pedidos_proveedor.get()
        svc.marcar_pedido(pedido)
        cot.refresh_from_db()
        u = svc.utilidad_venta(cot)
        self.assertEqual((u['venta'], u['comprobado'], u['por_facturar'], u['queda']),
                         (D('13000.00'), D('0'), D('4000.00'), D('9000.00')))
        compra = self.compra('4640.00', uuid='U-1', subtotal=D('4000.00'), iva=D('640.00'))
        self.assertIn(compra, svc.compras_candidatas(pedido))
        svc.ligar_compras(pedido, [compra])
        self.assertEqual(compra.gastos.get().evento_relacionado, cot)
        cot = Cotizacion.objects.get(pk=cot.pk)
        u = svc.utilidad_venta(cot)
        self.assertEqual((u['comprobado'], u['por_facturar'], u['queda']), (D('4000.00'), D('0'), D('9000.00')))
        svc.ligar_compras(pedido, [])
        self.assertIsNone(compra.gastos.get().evento_relacionado)

    def test_anticipo_facturado_deja_el_resto_por_facturar(self):
        cot = self.venta((self.taquiza, 8))
        anticipo = self.compra('1160.00', uuid='U-2', subtotal=D('1000.00'), iva=D('160.00'))
        svc.ligar_compras(cot.pedidos_proveedor.get(), [anticipo])
        u = svc.utilidad_venta(Cotizacion.objects.get(pk=cot.pk))
        self.assertEqual((u['comprobado'], u['por_facturar']), (D('1000.00'), D('3000.00')))

    def test_una_factura_cubre_los_pedidos_del_mismo_proveedor(self):
        Producto.objects.filter(pk=self.mesero.pk).update(proveedor=self.trompo, costo_unidad=D('360.00'))
        cot = self.venta((self.taquiza, 8), (self.mesero, 1))
        compra = self.compra('5000.00')
        svc.ligar_compras(cot.pedidos_proveedor.first(), [compra])
        self.assertTrue(all(compra in p.compras.all() for p in cot.pedidos_proveedor.all()))
        self.assertEqual(svc.utilidad_venta(Cotizacion.objects.get(pk=cot.pk))['por_facturar'], D('0'))

    def test_una_factura_de_otra_venta_no_se_ofrece_ni_se_quita(self):
        una, otra = self.venta((self.taquiza, 8)), self.venta((self.taquiza, 8), dias=70)
        compra = self.compra('4640.00')
        Gasto.objects.create(compra=compra, descripcion='Tacos', total_linea=D('4640.00'), evento_relacionado=una)
        self.assertNotIn(compra, svc.compras_candidatas(otra.pedidos_proveedor.get()))
        self.assertIn(compra, svc.compras_candidatas(una.pedidos_proveedor.get()))

    def test_sin_costo_lo_dice(self):
        cot = self.venta((self.mesero, 1))
        self.assertEqual(svc.utilidad_venta(cot)['sin_costo'], ['Mesero prueba'])


class RevisionDiariaTest(Base):
    def test_liga_la_factura_exacta_y_no_adivina_entre_dos_ventas(self):
        una = self.venta((self.taquiza, 8))
        svc.marcar_pedido(una.pedidos_proveedor.get())
        compra = self.compra('4640.00')
        self.assertEqual(svc.revisar()['facturas'], 1)
        self.assertEqual(una.pedidos_proveedor.get().compras.get(), compra)
        a, b = self.venta((self.taquiza, 5), dias=70), self.venta((self.taquiza, 5), dias=80)
        for cot in (a, b):
            svc.marcar_pedido(cot.pedidos_proveedor.get())
        self.compra('2900.00')
        self.assertEqual(svc.revisar()['facturas'], 0)

    def test_avisa_la_factura_que_falta_y_se_cierra_al_ligarla(self):
        cot = self.venta((self.taquiza, 8))
        pedido = cot.pedidos_proveedor.get()
        svc.marcar_pedido(pedido)
        Cotizacion.objects.filter(pk=cot.pk).update(fecha_evento=timezone.localdate() - timedelta(days=6), estado='EJECUTADA')
        call_command('revisar_pedidos_proveedor')
        self.assertEqual(self.abiertos('pedfactura:').count(), 1)
        svc.ligar_compras(PedidoProveedor.objects.get(), [self.compra('4000.00')])
        self.assertFalse(self.abiertos('pedfactura:').exists())

    def test_toma_ventas_que_ya_estaban_confirmadas_y_cierra_las_pasadas(self):
        cot = self.venta((self.taquiza, 8), estado='COTIZADA')
        Cotizacion.objects.filter(pk=cot.pk).update(estado='CONFIRMADA')
        svc.revisar()
        self.assertEqual(self.abiertos('pedir:').count(), 1)
        Cotizacion.objects.filter(pk=cot.pk).update(fecha_evento=timezone.localdate() - timedelta(days=1))
        svc.revisar()
        self.assertFalse(self.abiertos('pedir:').exists())


class AdminPedidosTest(Base):
    def setUp(self):
        super().setUp()
        self.cot = self.venta((self.taquiza, 8), (self.mesero, 1))
        self.pedido = self.cot.pedidos_proveedor.get(producto=self.taquiza)
        self.lista = reverse('admin:comercial_pedidoproveedor_changelist')
        self.ficha = reverse('admin:comercial_pedidoproveedor_change', args=[self.pedido.pk])
        self.venta_url = reverse('admin:comercial_cotizacion_change', args=[self.cot.pk])

    def entrar(self):
        self.jefe = User.objects.create_superuser('jefe', 'jefe@example.com', 'x')
        login_superuser_con_totp(self.client, self.jefe)

    def test_direccion_pide_pacta_y_liga(self):
        self.entrar()
        self.assertContains(self.client.get(self.lista), '$4,640.00')
        compra = self.compra('4500.00')
        self.assertContains(self.client.get(self.ficha), '$4,500.00')
        r = self.client.post(self.ficha, {'proveedor': '', 'costo_pactado': '4500.00', 'estado': 'PEDIDO',
                                          'notas': 'Llegan a las 5', 'compras': [compra.pk]})
        self.assertRedirects(r, self.lista)
        self.pedido.refresh_from_db()
        self.assertEqual((self.pedido.estado, self.pedido.proveedor, self.pedido.costo_pactado, self.pedido.pedido_por),
                         ('PEDIDO', self.trompo, D('4500.00'), self.jefe))
        self.assertEqual(compra.gastos.get().evento_relacionado, self.cot)
        self.assertContains(self.client.get(self.venta_url), 'Te queda')

    def test_no_se_marca_pedido_sin_proveedor(self):
        self.entrar()
        mesero = self.cot.pedidos_proveedor.get(producto=self.mesero)
        r = self.client.post(reverse('admin:comercial_pedidoproveedor_change', args=[mesero.pk]),
                             {'proveedor': '', 'costo_pactado': '', 'estado': 'PEDIDO', 'notas': ''})
        self.assertContains(r, 'Elige a quién se lo pediste.')
        self.client.post(self.lista, {'action': 'marcar_pedidos', '_selected_action': [mesero.pk, self.pedido.pk]})
        self.assertEqual(set(self.cot.pedidos_proveedor.filter(estado='PEDIDO')), {self.pedido})

    def test_el_cambio_se_confirma_en_la_ficha(self):
        self.entrar()
        svc.marcar_pedido(self.pedido)
        PedidoProveedor.objects.filter(pk=self.pedido.pk).update(cantidad=D('10'))
        self.assertContains(self.client.get(self.ficha), 'Cambió después de pedirlo')
        self.client.post(self.ficha, {'proveedor': self.trompo.pk, 'costo_pactado': '4640.00', 'estado': 'PEDIDO',
                                      'notas': '', 'ya_avise': 'on'})
        self.pedido.refresh_from_db()
        self.assertEqual((self.pedido.cantidad_pedida, self.pedido.costo_pactado), (D('10'), D('5800.00')))

    def test_ventas_consulta_sin_costos_y_la_vendedora_no_entra(self):
        call_command('crear_grupos_permisos')
        for grupo, codigo in (('Encargado', 200), ('Ventas', 403)):
            u = User.objects.create_user(grupo, password='x', is_staff=True)
            u.groups.add(Group.objects.get(name=grupo))
            self.client.force_login(u)
            r = self.client.get(self.lista)
            self.assertEqual(r.status_code, codigo)
            if codigo == 200:
                for url in (self.lista, self.ficha, self.venta_url):
                    pagina = self.client.get(url)
                    self.assertEqual(pagina.status_code, 200)
                    self.assertContains(pagina, 'Taquiza prueba')
                    self.assertNotContains(pagina, '4,640.00')
                    self.assertNotContains(pagina, 'Te queda')
                self.assertEqual(self.client.post(self.ficha, {'estado': 'PEDIDO'}).status_code, 403)
                bandeja = self.client.get(reverse('admin:comunicacion_pendiente_changelist'))
                self.assertNotContains(bandeja, 'Pedir a proveedor')
