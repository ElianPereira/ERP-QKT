"""Kooxi coordina con los proveedores por WhatsApp (Issue #587, fase 5)."""
from datetime import date, datetime, time, timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from comercial import services_datos_fiscales
from comercial import services_pedidos as pedidos
from comercial import services_proveedores_wa as svc
from comercial.admin_pedidos import PedidoForm
from comercial.models import BloqueoFecha, Compra, Cotizacion, PedidoProveedor, Producto, Proveedor, SolicitudProveedor
from comercial.test_pedidos_proveedor import Base as BasePedidos
from comercial.test_pedidos_proveedor import D
from comunicacion import services_agente
from comunicacion.models import ComunicacionCliente, ConversacionWhatsApp, MensajeWhatsApp, Pendiente, Responsable
from core_erp.test_utils import login_superuser_con_totp
from marketing.services.pipeline import telefono_del_equipo

TEL = '529991234567'
JEFE = '529990001111'
INTERPRETAR = svc.interpretar


@override_settings(ERP_KOOXI_ACTIVO=True, ERP_KOOXI_NUMEROS_PRUEBA=[], META_WA_PLANTILLA_PROVEEDOR_PEDIDO='pedido',
                   META_WA_PLANTILLA_PROVEEDOR_AVISO='aviso', META_WA_KOOXI_ID='1', META_WA_KOOXI_TOKEN='t')
class Base(BasePedidos):
    def setUp(self):
        super().setUp()
        Proveedor.objects.filter(pk=self.trompo.pk).update(kooxi_coordina=True, contacto='luis pérez')
        self.trompo.refresh_from_db()
        self.taquiza.proveedor = self.trompo
        Responsable.objects.create(rol='DIRECCION', nombre='Jefe', telefono_wa=JEFE)
        self.n = 0
        self.post = self._parchar('comunicacion.services.requests.post')
        self.post.side_effect = self._meta
        self.ia = self._parchar('comercial.services_proveedores_wa.interpretar')
        self.dia = timezone.localdate()
        # Lo del cierre de mes se prueba con fechas fijas; lo demás no debe depender del día en que corra.
        self.cierra = self._parchar('comercial.services_proveedores_wa._cierra_el_mes')
        self.cierra.return_value = False

    def _parchar(self, ruta):
        parche = patch(ruta)
        self.addCleanup(parche.stop)
        return parche.start()

    def _meta(self, *args, **kwargs):
        self.n += 1
        return SimpleNamespace(status_code=200, json=lambda n=self.n: {'messages': [{'id': f'wamid{n}'}]})

    def a_las(self, hora, dias=0):
        return timezone.make_aware(datetime.combine(self.dia + timedelta(days=dias), datetime.min.time())) + timedelta(hours=hora)

    def vuelta(self, hora=12, dias=1):
        return svc.ejecutar(self.a_las(hora, dias))

    def enviados(self, telefono=TEL):
        return [c.kwargs['json'] for c in self.post.call_args_list if c.kwargs['json']['to'] == telefono]

    def ultimo(self, telefono=TEL):
        m = self.enviados(telefono)[-1]
        return m['text']['body'] if m['type'] == 'text' else m['interactive']['body']['text']

    def escribe(self, texto, telefono=TEL, **ia):
        if ia:
            self.ia.return_value = {'solicitud': 0, 'intencion': 'otro', 'importe': '', 'importe_es_total': False} | ia
        with self.captureOnCommitCallbacks(execute=True):
            conv = services_agente.recibir_mensaje(telefono=telefono, nombre='', texto=texto, wamid=f'in{self.n}-{texto}')
            services_agente.procesar_conversacion(conv.pk)

    def pedida(self, **kw):
        """Una venta con el pedido ya en manos del proveedor."""
        cot = self.venta((self.taquiza, 8), **kw)
        self.vuelta()
        return cot, cot.solicitudes_proveedor.get()

    def abiertos(self, prefijo='provkooxi:'):
        return super().abiertos(prefijo)


class PedirTest(Base):
    def test_al_confirmar_le_escribe_y_no_le_pide_nada_a_direccion(self):
        cot = self.venta((self.taquiza, 8))
        s = cot.solicitudes_proveedor.get()
        self.assertEqual((s.clase, s.estado, s.total, s.telefono), ('PEDIDO', 'POR_ENVIAR', D('4640.00'), TEL))
        self.assertFalse(Pendiente.objects.filter(tipo='PROVEEDOR').exists())
        self.assertEqual(svc.ejecutar(timezone.now().replace(hour=8, minute=0))['enviadas'], 0)
        for hora in (8, 20):
            self.assertEqual(self.vuelta(hora)['enviadas'], 0)
        self.assertEqual(self.vuelta()['enviadas'], 1)
        self.assertEqual(self.vuelta(13)['enviadas'], 0)
        mensaje, = self.enviados()
        self.assertEqual(mensaje['template']['name'], 'pedido')
        cuerpo, *botones = mensaje['template']['components']
        textos = [p['text'] for p in cuerpo['parameters']]
        self.assertEqual(textos[0], 'Luis')
        self.assertEqual(textos[1], 'Te hago este pedido: Taquiza prueba para 80 personas · $4,640.00')
        self.assertEqual(textos[3], '$4,640.00 con IVA y factura. El pago se hace al recibir tu factura')
        self.assertEqual([b['parameters'][0]['payload'] for b in botones],
                         [f'prov:{s.pk}:si', f'prov:{s.pk}:no', f'prov:{s.pk}:precio'])
        self.assertNotIn('Ana', str(mensaje))
        self.assertNotIn('Boda', str(mensaje))

    def test_sin_activar_sin_costo_sin_plantilla_o_muy_cerca_sigue_con_direccion(self):
        def cae_a_direccion(**kw):
            cot = self.venta((self.taquiza, 8), **kw)
            self.assertFalse(cot.solicitudes_proveedor.exists())
            self.assertTrue(super(Base, self).abiertos(f'pedir:{cot.pk}:').exists())
        cae_a_direccion(dias=1)
        with override_settings(META_WA_PLANTILLA_PROVEEDOR_PEDIDO=''):
            cae_a_direccion(dias=61)
        with override_settings(ERP_KOOXI_ACTIVO=False):
            cae_a_direccion(dias=62)
        type(self.taquiza).objects.filter(pk=self.taquiza.pk).update(costo_unidad=None)
        cae_a_direccion(dias=63)
        type(self.taquiza).objects.filter(pk=self.taquiza.pk).update(costo_unidad=D('580'))
        Proveedor.objects.update(kooxi_coordina=False)
        cae_a_direccion(dias=64)

    def test_lo_que_no_lleva_kooxi_si_llega_a_direccion(self):
        self.venta((self.taquiza, 8), (self.mesero, 2))
        detalle = self.abiertos('pedir:').get().detalle
        self.assertIn('Mesero', detalle)
        self.assertNotIn('Taquiza', detalle)

    def test_boton_si_marca_el_pedido_solo_una_vez(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:si')
        self.escribe(f'prov:{s.pk}:si ')
        pedido = cot.pedidos_proveedor.get()
        self.assertEqual((pedido.estado, pedido.costo_pactado, pedido.proveedor), ('PEDIDO', D('4640.00'), self.trompo))
        self.assertIn('quedó confirmado', self.ultimo())
        self.assertEqual(len(self.enviados()), 2)
        self.assertFalse(Pendiente.objects.filter(estado='ABIERTO', tipo='PROVEEDOR').exists())
        self.assertEqual(cot.solicitudes_proveedor.count(), 1)

    def test_un_boton_de_otro_numero_no_hace_nada(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:si', telefono='529995554433')
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')
        self.assertFalse(self.enviados('529995554433'))

    def test_no_puede_avisa_y_al_elegir_otro_le_escribe_al_otro(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:no')
        self.assertIn('no puede', self.abiertos().get().titulo)
        otro = Proveedor.objects.create(nombre='Otro', telefono='9997654321', kooxi_coordina=True)
        with self.captureOnCommitCallbacks(execute=True):
            cot.pedidos_proveedor.update(proveedor=otro)
            pedidos.programar(cot.pk)
        self.assertFalse(self.abiertos().exists())
        self.assertEqual(cot.solicitudes_proveedor.filter(estado='POR_ENVIAR').get().proveedor, otro)

    def test_no_contesta_y_despues_acepta(self):
        cot, _ = self.pedida()
        self.assertEqual(self.vuelta(13, dias=2)['sin_respuesta'], 1)
        self.assertIn('no contestó', self.abiertos().get().titulo)
        pedidos.sincronizar(cot.pk)
        self.assertFalse(super().abiertos('pedir:').exists())
        self.escribe('Sí claro, ahí estamos', intencion='acepta')
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'PEDIDO')
        self.assertFalse(self.abiertos().exists())

    def test_si_meta_lo_rechaza_lo_sabe_direccion(self):
        self.post.side_effect = lambda *a, **k: SimpleNamespace(status_code=400, text='x', json=lambda: {'error': {'message': 'x'}})
        cot, s = self.pedida()
        self.assertEqual((s.estado, s.enviada_en), ('FALLIDA', None))
        self.assertIn('No pude escribirle', self.abiertos().get().titulo)
        pedidos.sincronizar(cot.pk)
        self.assertEqual(cot.solicitudes_proveedor.count(), 1)

    def test_si_direccion_lo_resuelve_a_mano_kooxi_ya_no_le_escribe(self):
        cot = self.venta((self.taquiza, 8))
        pedidos.marcar_pedido(cot.pedidos_proveedor.get())
        self.assertEqual(self.vuelta()['enviadas'], 0)
        self.assertEqual(cot.solicitudes_proveedor.get().estado, 'SUSTITUIDA')


class PrecioTest(Base):
    def test_pide_mas_y_direccion_acepta_ese_importe(self):
        cot, s = self.pedida()
        with patch('comunicacion.services_pendientes.registrar_pendiente') as registrar:
            self.escribe('Subió, ahora sale en 5,000 todo', intencion='precio', importe='5000', importe_es_total=True)
        self.assertEqual([b[0] for b in registrar.call_args.kwargs['botones']],
                         [f'provd:{s.pk}:ok:500000', f'provd:{s.pk}:insiste:500000', f'provd:{s.pk}:no:500000'])
        self.assertIn('Son $360.00 más', registrar.call_args.kwargs['detalle'])
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')
        self.escribe(f'provd:{s.pk}:ok:500000')  # El propio proveedor no puede aprobarse.
        self.escribe(f'provd:{s.pk}:ok:400000', telefono=JEFE)  # Botón de otro importe.
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')
        self.escribe(f'provd:{s.pk}:ok:500000', telefono=JEFE)
        pedido = cot.pedidos_proveedor.get()
        self.assertEqual((pedido.estado, pedido.costo_pactado), ('PEDIDO', D('5000.00')))
        self.assertIn('Total: $5,000.00', self.ultimo())
        self.assertIn('Aceptado', self.ultimo(JEFE))

    def test_insistir_una_vez_y_buscar_otro(self):
        cot, s = self.pedida()
        self.escribe('5000 todo', intencion='precio', importe='5000', importe_es_total=True)
        self.escribe(f'provd:{s.pk}:insiste:500000', telefono=JEFE)
        self.assertIn('Lo que teníamos pactado es $4,640.00', self.ultimo())
        with patch('comunicacion.services_pendientes.registrar_pendiente') as registrar:
            self.escribe('no, son 5000 en total', intencion='precio', importe='5000', importe_es_total=True)
        self.assertNotIn('insiste', str(registrar.call_args.kwargs['botones']))
        self.escribe(f'provd:{s.pk}:no:500000', telefono=JEFE)
        self.assertEqual(cot.solicitudes_proveedor.get().estado, 'RECHAZADA')
        self.assertTrue(super().abiertos('pedir:').exists())

    def test_un_poco_menos_se_acepta_y_se_reparte(self):
        type(self.mesero).objects.filter(pk=self.mesero.pk).update(costo_unidad=D('333.33'), proveedor=self.trompo)
        self.mesero.refresh_from_db()
        cot = self.venta((self.taquiza, 8), (self.mesero, 1))
        self.vuelta()
        self.escribe('Sí, te lo dejo en 4,900.50', intencion='acepta', importe='4900.50', importe_es_total=True)
        costos = [p.costo_pactado for p in cot.pedidos_proveedor.all()]
        self.assertEqual(sum(costos), D('4900.50'))
        self.assertEqual(set(cot.pedidos_proveedor.values_list('estado', flat=True)), {'PEDIDO'})
        self.assertEqual(cot.solicitudes_proveedor.count(), 1)

    def test_precio_por_persona_inventado_o_absurdo_no_se_acepta(self):
        cot, s = self.pedida()
        for texto, ia in (('110 por persona', {'importe': '110', 'importe_es_total': False}),
                          ('sale más barato', {'importe': '4000', 'importe_es_total': True})):
            self.escribe(texto, intencion='precio', **ia)
            self.assertIn('¿Cuánto sería el total', self.ultimo())
        self.escribe('sí, 110', intencion='acepta', importe='110', importe_es_total=True)
        s.refresh_from_db()
        self.assertEqual((s.estado, s.costo_propuesto), ('OTRO_PRECIO', D('110.00')))
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')

    def testimportes_escritos(self):
        for texto, monto in (('$9,500', '9500'), ('9 mil 500', '9500'), ('10 mil', '10000'), ('4900.50 y ya', '4900.50'),
                             ('son 12 500', '12500')):
            self.assertIn(D(monto), svc.importes_escritos(texto), texto)
        self.assertNotIn(D('9500'), svc.importes_escritos('nueve mil quinientos'))


class HoraTest(Base):
    def venta(self, *lineas, **kw):
        return super().venta(*lineas, hora_inicio=time(18), hora_fin=time(23), **kw)

    def test_se_pide_la_hora_limite_y_no_el_horario_del_evento(self):
        _, s = self.pedida()
        cuerpo = str(self.enviados()[-1])
        self.assertIn('listo a más tardar a las 5:00 p.m.', cuerpo)
        self.assertNotIn('11:00 p.m.', cuerpo)
        self.escribe('¿Hasta qué hora es?', intencion='pregunta_datos')
        self.assertIn('El evento es de 6:00 p.m. a 11:00 p.m.', self.ultimo())

    def test_cada_producto_su_hora(self):
        Producto.objects.filter(pk=self.mesero.pk).update(proveedor=self.trompo, costo_unidad=D('500'), minutos_antes=0)
        self.mesero.refresh_from_db()
        cot = self.venta((self.taquiza, 8), (self.mesero, 1))
        self.vuelta()
        cuerpo = svc.mensaje(cot.solicitudes_proveedor.get())
        self.assertIn('Taquiza prueba para 80 personas, listo a más tardar a las 5:00 p.m.', cuerpo)
        self.assertIn('Mesero prueba, listo a más tardar a las 6:00 p.m.', cuerpo)
        self.assertIn('Mesero prueba, listo a más tardar a las 6:00 p.m.', pedidos.mensaje_proveedor(cot.pedidos_proveedor.first()))

    def test_si_cambia_la_hora_de_inicio_se_le_avisa(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:si')
        cot.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            cot.hora_inicio = time(16)
            cot.save()
        cambio = cot.solicitudes_proveedor.get(clase='CAMBIO')
        self.assertIn('a más tardar a las 3:00 p.m.', svc.mensaje(cambio))
        self.assertIn('listo a las 5:00 p.m., ahora a las 3:00 p.m.', pedidos.describir_cambio(cot.pedidos_proveedor.get()))

    def test_evento_de_madrugada_no_se_pasa_al_dia_anterior(self):
        cot, _ = self.pedida()
        p = cot.pedidos_proveedor.get()
        p.cotizacion.hora_inicio = time(0, 30)
        self.assertEqual(p.hora_limite, time(0, 30))


class EntregaAntesTest(Base):
    def pide(self, texto='¿Lo puedo llevar un día antes?', entrega='dia_antes'):
        self.escribe(texto, intencion='entrega_antes', entrega=entrega)

    def test_vispera_libre_la_autoriza_direccion(self):
        cot, s = self.pedida(dias=10)
        self.escribe(f'prov:{s.pk}:si')
        self.assertIn('Si prefieres traerlo antes', self.ultimo())
        self.pide()
        self.assertIn('Reviso con el equipo', self.ultimo())
        self.assertIsNone(cot.pedidos_proveedor.get().entrega_antes)
        vispera = self.dia + timedelta(days=9)
        self.escribe(f'provd:{s.pk}:antes:{vispera:%Y%m%d}')  # El proveedor no se autoriza solo.
        self.assertIsNone(cot.pedidos_proveedor.get().entrega_antes)
        self.n += 1  # Otro mensaje, aunque diga lo mismo.
        self.escribe(f'provd:{s.pk}:antes:{vispera:%Y%m%d}', telefono=JEFE)
        self.assertEqual(cot.pedidos_proveedor.get().entrega_antes, vispera)
        self.assertIn('Autorizado', self.ultimo())
        aviso = Pendiente.objects.get(rol='ENCARGADO', titulo__startswith='Recibir a')
        self.assertNotIn('$', aviso.detalle)
        self.pide('Llego a las 10')
        self.assertIn('Le aviso al equipo', self.ultimo())
        self.vuelta(11, dias=8)  # La llegada se confirma un día antes de la entrega, no del evento.
        llegada = cot.solicitudes_proveedor.get(clase='LLEGADA')
        self.assertIn('puedes entregar desde el', svc._cuando(llegada))
        self.vuelta(11, dias=9)
        self.assertEqual(cot.solicitudes_proveedor.filter(clase='LLEGADA').count(), 1)

    def test_con_evento_o_bloqueo_la_vispera_no_se_puede(self):
        _, s = self.pedida(dias=10)
        bloqueo = BloqueoFecha.objects.create(fecha_inicio=self.dia + timedelta(days=9), fecha_fin=self.dia + timedelta(days=9))
        self.pide()
        self.assertIn('no podemos recibirte', self.ultimo())
        self.assertFalse(self.abiertos().exists())
        bloqueo.delete()
        self.venta(dias=9)
        self.pide()
        self.assertIn('no podemos recibirte', self.ultimo())
        self.assertNotIn('Boda', self.ultimo())
        self.escribe(f'provd:{s.pk}:antes:{self.dia + timedelta(days=9):%Y%m%d}', telefono=JEFE)
        self.assertIn('ya no está libre', self.ultimo(JEFE))

    def test_no_autorizar(self):
        cot, s = self.pedida(dias=10)
        self.pide()
        self.escribe(f'provd:{s.pk}:noantes:{self.dia + timedelta(days=9):%Y%m%d}', telefono=JEFE)
        self.assertIn('no podemos recibirte', self.ultimo())
        self.assertIsNone(cot.pedidos_proveedor.get().entrega_autorizada)

    def test_mismo_dia_mas_temprano_solo_se_avisa(self):
        self.pedida()
        self.pide('¿Puedo llegar más temprano ese día?', 'mismo_dia')
        self.assertIn('¿A qué hora llegarías?', self.ultimo())
        self.assertIn('¿Me confirmas el pedido?', self.ultimo())
        self.assertTrue(Pendiente.objects.filter(rol='ENCARGADO').exists())
        self.pide('¿Lo llevo antes?', '')
        self.assertIn('¿Qué día', self.ultimo())
        self.pide('¿Tres días antes?', 'otro')
        self.assertEqual(self.ultimo(), svc.AL_EQUIPO)

    def test_si_despues_se_ocupa_ese_dia_lo_sabe_direccion(self):
        cot, _ = self.pedida(dias=10)
        PedidoProveedor.objects.filter(cotizacion=cot).update(entrega_autorizada=self.dia + timedelta(days=9))
        self.assertFalse(self.abiertos('pedentrega:').exists())
        self.venta(dias=9)
        self.assertIn('ya se ocupó', self.abiertos('pedentrega:').get().titulo)

    def test_en_la_ficha_solo_la_vispera_y_libre(self):
        cot, _ = self.pedida(dias=10)
        for dias, bien in ((9, True), (8, False), (10, False)):
            form = PedidoForm({'estado': 'POR_PEDIR', 'entrega_autorizada': self.dia + timedelta(days=dias)}, instance=cot.pedidos_proveedor.get())
            self.assertEqual('entrega_autorizada' not in form.errors, bien, dias)
        self.venta(dias=9)
        form = PedidoForm({'estado': 'POR_PEDIR', 'entrega_autorizada': self.dia + timedelta(days=9)}, instance=cot.pedidos_proveedor.get())
        self.assertIn('entrega_autorizada', form.errors)


class CambiosTest(Base):
    def cambiar(self, cot, cantidad):
        item = cot.items.get(producto=self.taquiza)
        with self.captureOnCommitCallbacks(execute=True):
            item.cantidad = D(cantidad)
            item.save()

    def test_cambia_despues_de_aceptar(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:si')
        self.cambiar(cot, 10)
        nueva = cot.solicitudes_proveedor.first()
        self.assertEqual((nueva.clase, nueva.total), ('CAMBIO', D('5800.00')))
        self.assertFalse(super().abiertos('pedcambio:').exists())
        self.vuelta()
        self.assertIn('Cambió el pedido', self.ultimo())
        self.escribe(f'prov:{nueva.pk}:si')
        pedido = cot.pedidos_proveedor.get()
        self.assertEqual((pedido.desactualizado, pedido.costo_pactado), (False, D('5800.00')))

    def test_un_si_a_lo_anterior_no_acepta_lo_nuevo(self):
        cot, s = self.pedida()
        self.cambiar(cot, 10)
        self.escribe(f'prov:{s.pk}:si')
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')
        self.assertIn('Ese pedido cambió', self.ultimo())

    def test_costo_negociado_a_mano_y_otra_cantidad_lo_ve_direccion(self):
        cot = self.venta((self.taquiza, 8))
        pedido = cot.pedidos_proveedor.get()
        pedido.costo_pactado = D('4000')
        pedidos.marcar_pedido(pedido)
        self.cambiar(cot, 10)
        self.assertTrue(super().abiertos('pedcambio:').exists())

    def test_cancelar_antes_o_despues_de_que_conteste_le_avisa(self):
        for contesta in (False, True):
            cot, s = self.pedida(dias=60 + contesta)
            if contesta:
                self.escribe(f'prov:{s.pk}:si')
            self.estado(cot, 'CANCELADA')
            cancelacion = cot.solicitudes_proveedor.first()
            self.assertEqual(cancelacion.clase, 'CANCELACION')
            self.assertFalse(super().abiertos('pedcancel:').exists())
            self.vuelta()
            self.assertIn('Se canceló', str(self.enviados()[-1]))
            self.escribe(f'prov:{cancelacion.pk}:ok')
            pedidos.sincronizar(cot.pk)
            self.assertEqual(cot.solicitudes_proveedor.filter(clase='CANCELACION').get().estado, 'ACEPTADA')

    def test_cancelar_lo_que_no_se_mando_no_le_escribe(self):
        cot = self.venta((self.taquiza, 8))
        self.estado(cot, 'CANCELADA')
        self.assertEqual(self.vuelta()['enviadas'], 0)

    def test_cancelar_de_ultima_hora_lo_avisa_direccion(self):
        cot, s = self.pedida(dias=3)
        with patch('django.utils.timezone.localdate', return_value=self.dia + timedelta(days=2)):
            self.estado(cot, 'CANCELADA')
        self.assertIn('ya no', self.abiertos().get().titulo)

    def test_se_quita_una_parte(self):
        type(self.mesero).objects.filter(pk=self.mesero.pk).update(costo_unidad=D('500'), proveedor=self.trompo)
        self.mesero.refresh_from_db()
        cot = self.venta((self.taquiza, 8), (self.mesero, 1))
        self.vuelta()
        self.escribe(f'prov:{cot.solicitudes_proveedor.get().pk}:si')
        with self.captureOnCommitCallbacks(execute=True):
            cot.items.get(producto=self.mesero).delete()
        nueva = cot.solicitudes_proveedor.first()
        self.assertEqual((nueva.clase, len(nueva.lineas), nueva.total), ('CAMBIO', 1, D('4640.00')))
        pedidos.sincronizar(cot.pk)
        self.assertEqual(cot.solicitudes_proveedor.count(), 2)

    def test_ya_habia_aceptado_y_ya_no_puede(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:si')
        self.escribe('Se me descompuso la camioneta, no voy a poder', intencion='no_puede')
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')
        self.assertIn('camioneta', self.abiertos().get().detalle)


class TextoTest(Base):
    def test_duda_de_datos_la_contesta_el_erp_y_lo_demas_pasa_a_direccion(self):
        cot, s = self.pedida()
        self.escribe('¿A qué hora y dónde?', intencion='pregunta_datos')
        self.assertIn('Lugar: Carretera Tanil', self.ultimo())
        self.assertFalse(self.abiertos().exists())
        self.escribe('Va, pero necesito 50% de anticipo', intencion='problema')
        self.assertIn('anticipo', self.abiertos().get().detalle)
        s.refresh_from_db()
        self.assertEqual(s.estado, 'ENVIADA')
        self.assertEqual(cot.pedidos_proveedor.get().estado, 'POR_PEDIR')

    def test_sin_ia_pasa_a_direccion_y_nunca_al_agente_de_clientes(self):
        self.pedida()
        self.ia.return_value = None
        with patch.object(services_agente, 'responder') as responder:
            self.escribe('hola')
        responder.assert_not_called()
        self.assertTrue(self.abiertos().exists())

    def test_con_dos_pedidos_pregunta_cual(self):
        a, _ = self.pedida()
        b = self.venta((self.taquiza, 5), dias=80)
        self.vuelta()
        self.escribe('sí', intencion='acepta')
        self.assertIn('¿De cuál pedido', self.ultimo())
        self.escribe('el segundo', intencion='acepta', solicitud=b.solicitudes_proveedor.get().pk)
        self.assertEqual((a.pedidos_proveedor.get().estado, b.pedidos_proveedor.get().estado), ('POR_PEDIR', 'PEDIDO'))

    def test_en_pausa_kooxi_se_calla(self):
        self.pedida()
        antes = len(self.enviados())
        ConversacionWhatsApp.objects.update(pausado_hasta=timezone.now() + timedelta(hours=1))
        self.escribe('hola', intencion='acepta')
        self.assertEqual(len(self.enviados()), antes)

    def test_interpretar_descarta_lo_que_no_entiende(self):
        _, s = self.pedida()
        with patch('comercial.services_proveedores_wa.anthropic.Anthropic') as cliente:
            crear = cliente.return_value.messages.create
            for texto, esperado in (('{"intencion": "acepta"}', {'intencion': 'acepta'}), ('{"intencion": "regalar"}', None),
                                    ('nada', None)):
                crear.return_value = SimpleNamespace(content=[SimpleNamespace(type='text', text=texto)])
                self.assertEqual(INTERPRETAR('hola', [s]), esperado)
        self.assertNotIn('Ana', str(crear.call_args))


class AvisosTest(Base):
    def test_llegada_un_dia_antes_y_factura_dos_despues(self):
        cot, s = self.pedida(dias=10)
        self.escribe(f'prov:{s.pk}:si')
        self.assertEqual(self.vuelta(9, dias=9)['enviadas'], 0)
        self.vuelta(11, dias=9)
        llegada = cot.solicitudes_proveedor.get(clase='LLEGADA')
        self.assertEqual(llegada.estado, 'ENVIADA')
        self.assertEqual(self.vuelta(12, dias=9)['enviadas'], 0)
        self.assertIn('Mañana te esperamos', str(self.enviados()[-1]))
        self.assertNotIn('4,640', str(self.enviados()[-1]))
        self.escribe(f'prov:{llegada.pk}:prob')
        self.assertIn('Contéstale', self.abiertos().get().titulo)
        Cotizacion.objects.filter(pk=cot.pk).update(estado='EJECUTADA')
        self.vuelta(12, dias=12)
        self.vuelta(13, dias=12)
        factura = cot.solicitudes_proveedor.get(clase='FACTURA')
        self.assertEqual((factura.estado, factura.total), ('ENVIADA', D('4640.00')))

    def por_facturar(self, ligar=None):
        cot, s = self.pedida(dias=10)
        self.escribe(f'prov:{s.pk}:si')
        if ligar:
            pedidos.ligar_compras(cot.pedidos_proveedor.get(), [self.compra(ligar)])
        Cotizacion.objects.filter(pk=cot.pk).update(estado='EJECUTADA')
        self.vuelta(12, dias=12)
        self.vuelta(13, dias=12)
        return cot, cot.solicitudes_proveedor.filter(clase='FACTURA')

    def test_todavia_no_puede_facturar_y_se_le_recuerda_hasta_tres_veces(self):
        cot, facturas = self.por_facturar()
        self.escribe('Todavía no, te la hago el viernes', intencion='factura_despues')
        self.assertEqual(self.ultimo(), svc.FACTURA_LUEGO)
        self.assertEqual(facturas.get().estado, 'ACEPTADA')
        self.assertEqual(self.vuelta(12, dias=14)['enviadas'], 0)
        dia = lambda n: self.dia + timedelta(days=n)  # noqa: E731
        for n, total in ((15, 2), (18, 3), (20, 3)):
            self.vuelta(12, dias=n)
            self.vuelta(13, dias=n)
            self.assertEqual(facturas.count(), total)
        self.assertIn('Aún no nos llega la factura', str(self.enviados()[-1]))
        self.assertEqual(pedidos._avisar_sin_factura(dia(19)), 0)
        self.assertEqual(pedidos._avisar_sin_factura(dia(21)), 1)

    def test_la_plantilla_lleva_solo_sus_dos_botones(self):
        _, facturas = self.por_facturar()
        MensajeWhatsApp.objects.all().delete()
        s = facturas.get()
        svc._salir(TEL, 'x', botones=svc._botones(s), plantilla='aviso', parametros=['a'])
        _, *botones = self.enviados()[-1]['template']['components']
        self.assertEqual([b['parameters'][0]['payload'] for b in botones], [f'prov:{s.pk}:ok', f'prov:{s.pk}:prob'])

    def test_boton_todavia_no(self):
        _, facturas = self.por_facturar()
        self.assertEqual([b[0].split(':')[2] for b in svc._botones(facturas.get())], ['ok', 'luego', 'prob'])
        self.escribe(f'prov:{facturas.get().pk}:luego')
        self.assertEqual(self.ultimo(), svc.FACTURA_LUEGO)

    def test_si_ya_llego_una_factura_suya_no_se_le_insiste(self):
        cot, facturas = self.por_facturar()
        Compra.objects.create(proveedor=self.trompo, proveedor_nombre='Trompo', total=D('100'), subtotal=D('100'),
                              fecha_emision=self.dia + timedelta(days=12))
        self.vuelta(12, dias=15)
        self.assertEqual(facturas.count(), 1)
        self.assertEqual(pedidos._avisar_sin_factura(self.dia + timedelta(days=16)), 1)

    def test_si_dice_que_no_factura_ya_no_se_le_insiste(self):
        _, facturas = self.por_facturar()
        self.escribe('Yo no doy factura', intencion='sin_factura')
        self.assertIn('$640.00 de IVA', self.abiertos().get().detalle)
        self.assertIn('no puede facturar', self.abiertos().get().titulo)
        self.vuelta(12, dias=15)
        self.assertEqual(facturas.count(), 1)

    def factura_recibida(self, regimen='626', dias=0):
        xml = ('<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"><cfdi:Receptor Rfc="PECE010202IA0" '
               f'Nombre="NOMBRE PRUEBA" RegimenFiscalReceptor="{regimen}" DomicilioFiscalReceptor="97000" UsoCFDI="G03"/>'
               '</cfdi:Comprobante>')
        c = self.compra('500', proveedor=None, fecha_emision=self.dia - timedelta(days=dias))
        Compra.objects.filter(pk=c.pk).update(uuid=f'uuid-{c.pk}', archivo_xml=f'xml_compras/{c.pk}.xml')
        self.xml = getattr(self, 'xml', {}) | {f'xml_compras/{c.pk}.xml': xml.encode()}
        if len(self.xml) == 1:
            self._parchar('django.db.models.fields.files.FieldFile.open').side_effect = self._abrir
        cache.delete(services_datos_fiscales.CLAVE)

    def _abrir(self, *a, **k):
        return BytesIO(next(iter(self.xml.values())))

    def test_pide_los_datos_para_facturar_y_recibe_solo_esos(self):
        _, s = self.pedida()
        self.escribe('¿A nombre de quién facturo?', intencion='datos_factura')
        self.assertEqual(self.ultimo(), svc.AL_EQUIPO)  # Sin una factura de donde sacarlos, no se inventan.
        self.factura_recibida()
        self.escribe('¿Me pasas tu RFC?', intencion='datos_factura')
        texto = self.ultimo()
        for dato in ('RFC: PECE010202IA0', 'Nombre: NOMBRE PRUEBA', '626', 'C.P.: 97000', 'G03', '$4,640.00',
                     'Taquiza prueba para 80 personas'):
            self.assertIn(dato, texto)
        for dato in ('Ana', 'Boda', '@', 'CLABE'):
            self.assertNotIn(dato, texto)

    def test_un_cfdi_de_otro_regimen_no_sirve(self):
        self.factura_recibida(regimen='605')
        self.assertIsNone(services_datos_fiscales.datos_receptor())

    def test_la_solicitud_de_factura_lleva_los_datos(self):
        self.factura_recibida()
        self.por_facturar()
        self.assertIn('RFC: PECE010202IA0', str(self.enviados()[-1]))

    def test_confirmo_y_despues_no_factura(self):
        cot, facturas = self.por_facturar()
        self.escribe('Al final no te puedo facturar', intencion='sin_factura')
        self.assertIn('$4,640.00, incluye IVA y factura', self.ultimo())
        self.assertIn('Si aún no le liquidas', self.abiertos().get().detalle)
        self.escribe(f'provd:{facturas.get().pk}:sinfac:464000')  # Desde el proveedor no vale.
        self.assertFalse(cot.pedidos_proveedor.get().sin_factura)
        self.escribe(f'provd:{facturas.get().pk}:pidefac:464000', telefono=JEFE)
        self.assertIn('Sí necesitamos la factura', self.ultimo())
        self.assertEqual(facturas.get().estado, 'ENVIADA')
        self.escribe('No doy', intencion='sin_factura')
        antes = pedidos.utilidad_venta(cot)['por_facturar']
        self.escribe(f'provd:{facturas.get().pk}:sinfac:464000', telefono=JEFE)
        self.assertIn('seguimos sin la factura', self.ultimo())
        pedido = cot.pedidos_proveedor.get()
        self.assertEqual((pedido.estado, pedido.sin_factura, pedido.costo_neto), ('PEDIDO', True, D('4640.00')))
        self.assertEqual(pedidos.utilidad_venta(cot)['por_facturar'] - antes, D('640.00'))
        self.assertFalse(self.abiertos().exists())
        self.vuelta(12, dias=16)
        self.assertEqual(facturas.count(), 1)
        self.assertEqual(pedidos._avisar_sin_factura(self.dia + timedelta(days=30)), 0)
        self.escribe(f'provd:{facturas.get().pk}:sinfac:464000', telefono=JEFE)
        self.assertIn('No hice nada', self.ultimo(JEFE))

    def test_antes_de_confirmar_direccion_acepta_sin_factura(self):
        cot, s = self.pedida()
        self.escribe('Va pero no doy factura', intencion='sin_factura')
        self.assertIn('Todavía no le confirmas nada', self.abiertos().get().detalle)
        self.escribe(f'provd:{s.pk}:sinfac:464000', telefono=JEFE)
        pedido = cot.pedidos_proveedor.get()
        self.assertEqual((pedido.estado, pedido.sin_factura), ('PEDIDO', True))
        self.assertIn('quedó confirmado', self.ultimo())
        self.assertNotIn('actura', self.ultimo())

    def test_se_le_paga_el_dia_del_evento_y_la_factura_se_pide_antes(self):
        Proveedor.objects.filter(pk=self.trompo.pk).update(cuando_se_paga='DIA')
        cot, s = self.pedida(dias=10)
        self.escribe(f'prov:{s.pk}:si')
        self.assertIn('unos días antes del evento', self.ultimo())
        facturas = cot.solicitudes_proveedor.filter(clase='FACTURA')
        self.vuelta(12, dias=6)
        self.assertFalse(facturas.exists())
        for d in (8, 9, 10, 11, 13):
            self.vuelta(12, dias=d)
        self.assertLessEqual(facturas.count(), 3)
        self.assertGreaterEqual(facturas.filter(enviada_en__date__lte=self.dia + timedelta(days=10)).count(), 1)

    def test_pide_su_pago(self):
        cot, s = self.pedida()
        self.escribe(f'prov:{s.pk}:si')
        self.escribe('¿Me puedes dar un anticipo?', intencion='pide_pago')
        self.assertIn('al recibir tu factura, y debe ser del mismo mes', self.ultimo())
        self.assertIn('Todavía no hay factura', self.abiertos().get().detalle)
        pedidos.ligar_compras(cot.pedidos_proveedor.get(), [self.compra('4640', uuid='u1')])
        self.escribe('¿Y mi pago?', intencion='pide_pago')
        self.assertIn('Ya tenemos tu factura', self.ultimo())

    def test_anticipo_facturado_se_pide_la_factura_del_resto(self):
        cot, facturas = self.por_facturar(ligar='1160')
        self.assertEqual(facturas.get().total, D('3480.00'))
        pedidos.ligar_compras(cot.pedidos_proveedor.get(), [*Compra.objects.all(), self.compra('3480')])
        self.assertTrue(pedidos.factura_completa(cot.pedidos_proveedor.get()))

    def test_si_nunca_se_esperaba_factura_no_se_molesta_a_direccion(self):
        Producto.objects.filter(pk=self.taquiza.pk).update(costo_con_factura=False)
        self.pedida()
        self.escribe('No doy factura', intencion='sin_factura')
        self.assertIn('¿Me confirmas el pedido?', self.ultimo())
        self.assertFalse(self.abiertos().exists())

    def test_confirma_y_factura_despues_o_no_factura(self):
        _, s = self.pedida()
        self.escribe('Va, pero no facturo', intencion='sin_factura')
        s.refresh_from_db()
        self.assertEqual(s.estado, 'ENVIADA')
        self.assertIn('no puede facturar', self.abiertos().get().titulo)
        self.escribe('Sí confirmo, la factura te la mando después', intencion='factura_despues')
        s.refresh_from_db()
        self.assertEqual(s.estado, 'ACEPTADA')
        self.assertIn('Primero la factura y después el pago', self.ultimo())
        self.assertFalse(self.abiertos().exists())

    def test_llegada_sin_respuesta_avisa(self):
        cot, s = self.pedida(dias=10)
        self.escribe(f'prov:{s.pk}:si')
        self.vuelta(11, dias=9)
        self.vuelta(18, dias=9)
        self.assertIn('confirmar llegada', self.abiertos().get().titulo)


class MismoMesTest(Base):
    def setUp(self):
        super().setUp()
        self.cierra.side_effect = lambda dia: (dia + timedelta(days=2)).month != dia.month

    def test_el_mes_de_la_factura_es_el_del_pago(self):
        d = date
        for cuando, evento, pide, mes in (
                ('DESPUES', d(2027, 1, 16), d(2027, 1, 18), 1), ('DESPUES', d(2026, 12, 29), d(2027, 1, 1), 1),
                ('DESPUES', d(2026, 12, 31), d(2027, 1, 2), 1), ('DIA', d(2027, 1, 2), d(2027, 1, 1), 1),
                ('DIA', d(2026, 12, 31), d(2026, 12, 28), 12), ('DIA', d(2027, 1, 16), d(2027, 1, 13), 1)):
            p = Proveedor(cuando_se_paga=cuando)
            with self.subTest(cuando=cuando, evento=evento):
                self.assertEqual(svc._desde_cuando_se_pide(p, evento), pide)
                self.assertEqual(svc._fecha_de_pago(p, evento, pide).month, mes)

    def test_en_diciembre_no_le_pide_emitir_la_factura_de_enero(self):
        s = SolicitudProveedor(clase='PEDIDO', proveedor=self.trompo, fecha_evento=date(2027, 1, 16))
        with patch('comercial.services_proveedores_wa.timezone.localdate', return_value=date(2026, 12, 20)):
            self.assertIn('No la emitas todavía: debe llevar fecha de enero', svc._cuando_emitirla(s))
        with patch('comercial.services_proveedores_wa.timezone.localdate', return_value=date(2027, 1, 5)):
            self.assertIn('Emítela con fecha de enero', svc._cuando_emitirla(s))

    def test_al_llegar_la_factura_avisa_hasta_cuando_pagar(self):
        cot, _ = self.pedida()
        pedido = cot.pedidos_proveedor.get()
        compra = self.compra('4640', uuid='u1', fecha_emision=date(2026, 12, 10))
        pedidos._avisar_que_ya_se_paga(pedido, compra, date(2026, 12, 12))
        aviso = self.abiertos('pedpago:').get()
        self.assertIn('a más tardar el 31/12/2026', aviso.detalle)
        self.assertEqual(aviso.severidad, 'NORMAL')
        aviso.delete()
        pedidos._avisar_que_ya_se_paga(pedido, compra, date(2027, 1, 2))
        self.assertFalse(self.abiertos('pedpago:').exists())  # Más de 15 días: ya es historia.
        tarde = self.compra('4640', uuid='u2', fecha_emision=date(2026, 12, 30))
        pedidos._avisar_que_ya_se_paga(pedido, tarde, date(2027, 1, 2))
        self.assertIn('ese mes ya cerró', self.abiertos('pedpago:').get().detalle)

    def test_el_aviso_de_pago_sigue_despues_del_evento(self):
        cot, _ = self.pedida()
        pedidos._avisar_que_ya_se_paga(cot.pedidos_proveedor.get(), self.compra('4640', uuid='u1'))
        Cotizacion.objects.filter(pk=cot.pk).update(fecha_evento=self.dia - timedelta(days=3))
        pedidos.revisar()
        self.assertTrue(self.abiertos('pedpago:').exists())


class PrivacidadTest(Base):
    def test_solo_direccion_ve_el_chat_y_la_bitacora_no_lleva_costos(self):
        cot, s = self.pedida()
        conv = ConversacionWhatsApp.objects.get(telefono=TEL)
        self.assertTrue(conv.de_proveedor)
        self.assertIn('$4,640.00', conv.mensajes.get().texto)
        self.assertFalse(ComunicacionCliente.objects.filter(cuerpo__contains='4,640').exists())
        self.assertTrue(telefono_del_equipo(TEL))
        call_command('crear_grupos_permisos')
        lista = reverse('admin:comunicacion_conversacionwhatsapp_changelist')
        for grupo in ('Encargado', 'Ventas'):
            u = User.objects.create_user(grupo, password='x', is_staff=True)
            u.groups.add(Group.objects.get(name=grupo))
            self.client.force_login(u)
            self.assertNotContains(self.client.get(lista, {'q': '4,640'}), 'Trompo')
            self.assertEqual(self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_mensajes', args=[conv.pk])).status_code, 404)
        self.assertFalse(Group.objects.get(name='Encargado').permissions.filter(codename__contains='solicitudproveedor').exists())
        login_superuser_con_totp(self.client, User.objects.create_superuser('jefe', 'j@example.com', 'x'))
        self.assertContains(self.client.get(lista), 'Trompo')
        self.escribe('5000 todo', intencion='precio', importe='5000', importe_es_total=True)
        ficha = reverse('admin:comercial_pedidoproveedor_change', args=[PedidoProveedor.objects.get().pk])
        for texto in ('Kooxi con el proveedor', 'Pide otro precio', '$5,000.00'):
            self.assertContains(self.client.get(ficha), texto)
        self.assertContains(self.client.get(reverse('admin:comercial_pedidoproveedor_changelist')), 'Kooxi: pide otro precio')

    def test_solo_direccion_decide_a_quien_le_escribe(self):
        call_command('crear_grupos_permisos')
        u = User.objects.create_user('ventas', password='x', is_staff=True)
        u.groups.add(Group.objects.get(name='Encargado'))
        self.client.force_login(u)
        self.client.post(reverse('admin:comercial_proveedor_change', args=[self.trompo.pk]),
                         {'nombre': 'Trompo Nuevo', 'telefono': '9990000000', 'activo': 'on'})
        self.trompo.refresh_from_db()
        self.assertEqual((self.trompo.nombre, self.trompo.telefono, self.trompo.kooxi_coordina),
                         ('Trompo Nuevo', '9991234567', True))

    def test_activar_exige_whatsapp(self):
        with self.assertRaises(ValidationError):
            Proveedor(nombre='X', telefono='123', kooxi_coordina=True).full_clean()

    def test_un_cliente_sigue_con_kooxi_de_siempre(self):
        self.pedida()
        with patch.object(services_agente, 'responder', return_value=(None, {})) as responder:
            self.escribe('hola', telefono='529998887766')
        responder.assert_called_once()
        self.assertFalse(MensajeWhatsApp.objects.filter(conversacion__telefono='529998887766', texto__contains='pedido').exists())
