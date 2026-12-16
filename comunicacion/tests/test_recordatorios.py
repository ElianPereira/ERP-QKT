"""Tests del comando consolidado de recordatorios y de su shim deprecado."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, ItemCotizacion, Pago, PortalCliente
from comunicacion.models import ComunicacionCliente, MensajeWhatsApp, Pendiente

from .utils import TEL_CLIENTE, TEL_EMISOR, RespuestaFalsa, limpiar_cache_emisor, wa_settings


def _venta(dias_para_evento, precio='40000.00'):
    """Venta confirmada a `dias_para_evento` días, con su precio fijado."""
    cliente = Cliente.objects.create(nombre='Ana Ruiz', email='ana@example.com', telefono=TEL_CLIENTE)
    cot = Cotizacion.objects.create(cliente=cliente, nombre_evento='Boda Test', num_personas=100,
                                    fecha_evento=timezone.localdate() + timedelta(days=dias_para_evento))
    Cotizacion.objects.filter(pk=cot.pk).update(precio_final=Decimal(precio), estado='CONFIRMADA')
    cot.refresh_from_db()
    return cot


def _correr(**kwargs):
    salida = StringIO()
    with patch('comunicacion.services.requests.post', return_value=RespuestaFalsa()) as post, \
         patch('comunicacion.services.numero_emisor_wa', return_value=TEL_EMISOR):
        call_command('enviar_recordatorios', stdout=salida, stderr=StringIO(), **kwargs)
    return salida.getvalue(), post


@wa_settings()
class EnviarRecordatoriosTest(TestCase):
    """El calendario en detalle está en `comercial.test_cobranza`; aquí, el envío."""

    def setUp(self):
        limpiar_cache_emisor()

    def test_avisa_la_liquidacion_por_correo_y_whatsapp(self):
        _venta(18)  # faltan 3 días para la fecha límite (15 antes del evento)
        _correr()
        comms = ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO')
        self.assertEqual(comms.filter(canal='EMAIL').count(), 1)
        self.assertEqual(comms.filter(canal='WHATSAPP').count(), 1)

    def test_venta_sin_plan_recibe_aviso_de_abono(self):
        _venta(45)
        _correr()
        self.assertEqual(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').count(), 2)

    def test_no_avisa_en_dias_fuera_del_calendario(self):
        _venta(40)
        _correr()
        self.assertEqual(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').count(), 0)

    def test_liquidada_no_recibe_recordatorio(self):
        cot = _venta(18)
        Pago.objects.bulk_create([Pago(cotizacion=cot, tipo='INGRESO', concepto='VENTA',
                                       monto=cot.precio_final, metodo='EFECTIVO')])
        _correr()
        self.assertEqual(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').count(), 0)

    def test_sin_fecha_apartada_no_recibe_recordatorio(self):
        cot = _venta(18)
        Cotizacion.objects.filter(pk=cot.pk).update(estado='COTIZADA')
        _correr()
        self.assertEqual(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').count(), 0)

    def test_correr_dos_veces_el_mismo_dia_no_duplica(self):
        _venta(18)
        _correr()
        _correr()
        self.assertEqual(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').count(), 2)

    def test_el_mensaje_lleva_monto_fecha_limite_saldo_y_boton_pagar(self):
        cot = _venta(18)
        Pago.objects.bulk_create([Pago(cotizacion=cot, tipo='INGRESO', concepto='VENTA',
                                       monto=Decimal('30000.00'), metodo='EFECTIVO')])
        _, post = _correr()
        cuerpo, boton = post.call_args.kwargs['json']['template']['components']
        parametros = [p['text'] for p in cuerpo['parameters']]
        self.assertEqual(len(parametros), 4)
        self.assertEqual(parametros[1], '10,000.00')
        self.assertEqual(parametros[2], (cot.fecha_evento - timedelta(days=15)).strftime('%d/%m/%Y'))
        self.assertEqual(parametros[3], '10,000.00')
        self.assertEqual((boton['type'], boton['sub_type'], boton['index']), ('button', 'url', '0'))
        cot.portal.refresh_from_db()
        self.assertEqual(boton['parameters'], [{'type': 'text', 'text': cot.portal.token}])

    def test_sin_portal_activo_solo_sale_el_correo(self):
        cot = _venta(18)
        PortalCliente.objects.update_or_create(cotizacion=cot, defaults={'activo': False})
        _, post = _correr()
        post.assert_not_called()
        self.assertTrue(ComunicacionCliente.objects.filter(cotizacion=cot, canal='EMAIL').exists())


    def test_queda_en_la_conversacion_para_kooxi(self):
        cot = _venta(18)
        _correr()
        mensaje = MensajeWhatsApp.objects.get(automatico=True)
        self.assertIn(f'Recordatorio de pago de COT-{cot.pk:03d}', mensaje.texto)

    def test_saldo_vencido_abre_pendiente_al_encargado_y_a_direccion(self):
        cot = _venta(14)
        _correr()
        pendientes = Pendiente.objects.filter(object_id=cot.pk, estado='ABIERTO')
        self.assertEqual(sorted(pendientes.values_list('rol', flat=True)), ['DIRECCION', 'ENCARGADO'])
        _correr()
        self.assertEqual(Pendiente.objects.filter(object_id=cot.pk).count(), 2)

    def test_sin_contacto_el_saldo_vencido_igual_abre_pendientes(self):
        cot = _venta(14)
        Cliente.objects.filter(pk=cot.cliente_id).update(email='', telefono='')
        _correr()
        self.assertEqual(Pendiente.objects.filter(object_id=cot.pk).count(), 2)
        self.assertFalse(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').exists())

    def test_dry_run_no_envia_ni_registra(self):
        _venta(18)
        mail.outbox = []
        salida, post = _correr(dry_run=True)
        post.assert_not_called()
        self.assertEqual(ComunicacionCliente.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn('DRY RUN', salida)

    def test_un_canal_puede_fallar_sin_bloquear_al_otro(self):
        _venta(18)
        mail.outbox = []
        with patch('comunicacion.services.requests.post', side_effect=RuntimeError('Meta caído')), \
             patch('comunicacion.services.numero_emisor_wa', return_value=TEL_EMISOR):
            call_command('enviar_recordatorios', stdout=StringIO())
        comms = ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO')
        self.assertEqual(comms.get(canal='EMAIL').estado, 'ENVIADO')
        self.assertEqual(comms.get(canal='WHATSAPP').estado, 'FALLIDO')
        self.assertEqual(len(mail.outbox), 1)


@wa_settings()
class SaldoNuevoTest(TestCase):
    """Una venta liquidada a la que se le agrega un servicio vuelve a tener saldo."""

    def setUp(self):
        limpiar_cache_emisor()
        cliente = Cliente.objects.create(nombre='Ana Ruiz', email='ana@example.com', telefono=TEL_CLIENTE)
        self.cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Boda Test', incluye_refrescos=False,
            fecha_evento=timezone.localdate() + timedelta(days=30))
        ItemCotizacion.objects.create(cotizacion=self.cot, descripcion='Renta',
                                      cantidad=1, precio_unitario=Decimal('10000.00'))
        self.cot.refresh_from_db()
        Pago.objects.bulk_create([Pago(cotizacion=self.cot, tipo='INGRESO', concepto='VENTA',
                                       monto=self.cot.precio_final, metodo='EFECTIVO')])
        Cotizacion.objects.filter(pk=self.cot.pk).update(estado='CONFIRMADA')

    def _agregar(self, precio):
        with patch('comunicacion.services.requests.post', return_value=RespuestaFalsa()) as post, \
             patch('comunicacion.services.numero_emisor_wa', return_value=TEL_EMISOR), \
             self.captureOnCommitCallbacks(execute=True):
            ItemCotizacion.objects.create(cotizacion=self.cot, descripcion='Extra',
                                          cantidad=1, precio_unitario=Decimal(precio))
        return post

    def test_avisa_el_nuevo_saldo_una_vez(self):
        mail.outbox = []
        self._agregar('1000.00')
        comms = ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO')
        self.assertEqual(comms.count(), 2)
        self.assertIn('Se actualizó tu reservación', mail.outbox[0].subject)
        self.assertIn('1,160.00', comms.get(canal='WHATSAPP').cuerpo)

    def test_quitar_uno_y_agregar_otro_mas_barato_no_es_aumento(self):
        item = self.cot.items.get()
        with patch('comunicacion.services.requests.post') as post, \
             self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            item.delete()
            ItemCotizacion.objects.create(cotizacion=self.cot, descripcion='Renta menor',
                                          cantidad=1, precio_unitario=Decimal('8000.00'))
        post.assert_not_called()
        self.assertFalse(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').exists())

    def test_varios_conceptos_en_una_transaccion_avisan_solo_el_total_final(self):
        mail.outbox = []
        with patch('comunicacion.services.requests.post', return_value=RespuestaFalsa()), \
             patch('comunicacion.services.numero_emisor_wa', return_value=TEL_EMISOR), \
             self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            for precio in ('500.00', '500.00'):
                ItemCotizacion.objects.create(cotizacion=self.cot, descripcion='Extra',
                                              cantidad=1, precio_unitario=Decimal(precio))
        self.assertEqual(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO', canal='EMAIL').count(), 1)
        self.assertIn('1,160.00', ComunicacionCliente.objects.get(canal='WHATSAPP').cuerpo)

    def test_una_baja_de_precio_no_avisa(self):
        Cotizacion.objects.filter(pk=self.cot.pk).update(descuento=Decimal('0'))
        item = self.cot.items.get()
        with patch('comunicacion.services.requests.post') as post, \
             self.captureOnCommitCallbacks(execute=True):
            item.precio_unitario = Decimal('9000.00')
            item.save()
        post.assert_not_called()
        self.assertFalse(ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').exists())


@wa_settings()
class ShimRecordatoriosPagosTest(TestCase):
    """`comercial.enviar_recordatorios_pagos` debe delegar, no duplicar."""

    def setUp(self):
        limpiar_cache_emisor()
        _venta(18)

    def test_el_shim_delega_y_no_genera_un_segundo_envio(self):
        with patch('comunicacion.services.requests.post', return_value=RespuestaFalsa()), \
             patch('comunicacion.services.numero_emisor_wa', return_value=TEL_EMISOR):
            call_command('enviar_recordatorios', stdout=StringIO())
            call_command('enviar_recordatorios_pagos', stdout=StringIO(), stderr=StringIO())
        self.assertEqual(
            ComunicacionCliente.objects.filter(tipo='RECORDATORIO_PAGO').count(),
            2,  # el email y el WhatsApp de la primera corrida, sin repetir
        )

    def test_el_shim_respeta_dry_run(self):
        with patch('comunicacion.services.requests.post') as post:
            call_command(
                'enviar_recordatorios_pagos', '--dry-run',
                stdout=StringIO(), stderr=StringIO(),
            )
        post.assert_not_called()
        self.assertEqual(ComunicacionCliente.objects.count(), 0)


class BotonPagarTest(TestCase):
    def test_lleva_al_portal_en_la_seccion_de_pago(self):
        respuesta = self.client.get('/mi-evento/pagar/abc123')
        self.assertRedirects(respuesta, '/mi-evento/abc123/#pagar', fetch_redirect_response=False)
