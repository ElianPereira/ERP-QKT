"""Hospedaje retirado de la venta (Issue #567): no se vende por ningún canal y lo
ya reservado se sigue atendiendo.

Ejecutar: python manage.py test comercial.test_retiro_hospedaje
"""
import importlib
import json
from datetime import timedelta
from decimal import Decimal

from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, ItemCotizacion, PreguntaFrecuente, Producto
from comunicacion.herramientas_agente import SERVICIOS, cotizar_estimado, mi_reservacion, ver_opciones
from comunicacion.models import ConversacionWhatsApp
from comunicacion.services_notificaciones import motivo_para_no_seguir
from core_erp.test_utils import login_superuser_con_totp

migracion = importlib.import_module('comercial.migrations.0135_retiro_hospedaje')
cierre = importlib.import_module('comercial.migrations.0136_hospedaje_cierre')
faq_habitaciones = importlib.import_module('comercial.migrations.0137_faq_habitaciones')


def _habitacion():
    return Producto.objects.create(
        nombre="Habitación Ka'an", precio_venta_fijo=Decimal('1000.00'),
        visible_cotizador=True, rol_cotizador='HABITACION_HOSPEDAJE')


def _estancia(estado='BORRADOR', dias=60):
    cliente = Cliente.objects.create(nombre='Cliente Secreto', telefono='5555550001', tipo_persona='FISICA')
    entrada = timezone.localdate() + timedelta(days=dias)
    cot = Cotizacion.objects.create(
        cliente=cliente, nombre_evento='H', tipo_servicio='HOSPEDAJE', incluye_refrescos=False, tasa_ish_aplicada=Decimal('0.045'),
        fecha_evento=entrada, fecha_salida=entrada + timedelta(days=2))
    ItemCotizacion.objects.create(cotizacion=cot, producto=_habitacion(), cantidad=2,
                                  precio_unitario=Decimal('1000.00'))
    Cotizacion.objects.filter(pk=cot.pk).update(estado=estado)
    cot.refresh_from_db()
    return cot


class VentaCerradaTest(TestCase):
    def setUp(self):
        cache.clear()

    def test_un_envio_a_mano_se_rechaza(self):
        hab = _habitacion()
        r = self.client.post(reverse('cotizador_enviar'), content_type='application/json', data=json.dumps({
            'nombre': 'Ana', 'telefono': '5555550002', 'email': 'ana@example.com', 'servicio': 'HOSPEDAJE',
            'fecha': (timezone.localdate() + timedelta(days=60)).isoformat(), 'noches': '2', 'personas': '2',
            'habitaciones_ids': [hab.pk], 'acepta_legales': True}))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Cotizacion.objects.count(), 0)

    def test_una_habitacion_no_entra_como_extra_ni_en_el_catalogo_de_extras(self):
        hab = _habitacion()
        Producto.objects.filter(pk=hab.pk).update(cotizador_evento=True)
        r = self.client.get(reverse('api_total_cotizador'), {'servicio': 'EVENTO', 'extras': str(hab.pk)})
        self.assertNotIn(hab.nombre, r.json()['conceptos'])
        r = self.client.get(reverse('api_productos_cotizador'), {'servicio': 'EVENTO'})
        self.assertNotIn("Ka'an", r.content.decode())

    def test_las_paginas_publicas_no_lo_ofrecen(self):
        for url in ('/cotizar/', '/'):
            with self.subTest(url=url):
                html = self.client.get(url, headers={'host': 'quintakooxtanil.com'}).content.decode().lower()
                self.assertIn('pasadía', html)
                # La pregunta frecuente que lo niega sí lo nombra.
                html = html.replace('no contamos con hospedaje', '')
                self.assertNotIn('hospedaje', html)

    def test_kooxi_no_lo_cotiza(self):
        self.assertNotIn('HOSPEDAJE', SERVICIOS)
        self.assertIn('no ofrece hospedaje', ver_opciones('HOSPEDAJE')['error'])
        self.assertIn('error', cotizar_estimado('HOSPEDAJE', 2))


class ReservacionesExistentesTest(TestCase):
    def test_sin_apartar_ya_no_se_paga_ni_se_le_da_seguimiento(self):
        for estado in ('BORRADOR', 'COTIZADA'):
            with self.subTest(estado=estado):
                cot = _estancia(estado)
                admite, motivo = cot.admite_pago_detalle()
                self.assertFalse(admite)
                self.assertIn('hospedaje', motivo)
                self.assertEqual(motivo_para_no_seguir(cot), 'el servicio ya no se ofrece')

    def test_confirmada_se_sigue_cobrando_y_bloquea_sus_noches(self):
        cot = _estancia('CONFIRMADA')
        self.assertTrue(cot.admite_pago_detalle()[0])
        otra = Cotizacion(tipo_servicio='EVENTO', fecha_evento=cot.fecha_evento + timedelta(days=1))
        self.assertFalse(otra.fecha_disponible_detalle()[0])

    def test_kooxi_da_cuenta_solo_de_la_confirmada(self):
        cot = _estancia('COTIZADA')
        conv = ConversacionWhatsApp.objects.create(telefono='525555550001')
        datos = mi_reservacion(conv)['reservaciones'][0]
        self.assertNotIn('datos_transferencia', datos)
        self.assertIn('ya no ofrece hospedaje', datos['nota'])
        Cotizacion.objects.filter(pk=cot.pk).update(estado='CONFIRMADA')
        self.assertIn('datos_transferencia', mi_reservacion(conv)['reservaciones'][0])


class AdminTest(TestCase):
    def setUp(self):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'd@example.com', 'x'))

    def _form(self, *args):
        nombre = 'admin:comercial_cotizacion_' + ('change' if args else 'add')
        return self.client.get(reverse(nombre, args=args)).context['adminform'].form

    def test_no_se_puede_dar_de_alta(self):
        form = self._form()
        self.assertNotIn('HOSPEDAJE', dict(form.fields['tipo_servicio'].choices))
        self.assertIn('EVENTO', dict(form.fields['tipo_servicio'].choices))
        self.assertNotIn('fecha_salida', form.fields)
        self.assertNotIn('fecha_actividad', form.fields)

    def test_una_existente_conserva_servicio_y_precio(self):
        cot = _estancia('CONFIRMADA')
        form = self._form(cot.pk)
        self.assertIn('HOSPEDAJE', dict(form.fields['tipo_servicio'].choices))
        self.assertIn('fecha_salida', form.fields)
        self.assertIn('fecha_actividad', form.fields)
        antes = (cot.precio_final, cot.impuesto_hospedaje)
        cot.save()
        cot.refresh_from_db()
        self.assertEqual((cot.precio_final, cot.impuesto_hospedaje), antes)
        self.assertEqual(antes[1], Decimal('90.00'))


class MigracionTest(TestCase):
    def test_oculta_sin_borrar_y_corrige_las_preguntas(self):
        hab = _habitacion()
        mascota = PreguntaFrecuente.objects.create(pregunta='Mascota', respuesta=(
            'Hay que recoger sus desechos. En hospedaje no se suben a camas ni sillones, y el depósito en '
            'garantía sube $500 por mascota. Los perros guía entran siempre.'))
        propia = PreguntaFrecuente.objects.create(pregunta='Otra', respuesta='El hospedaje es bonito.')
        migracion.retirar(apps, None)
        hab.refresh_from_db()
        mascota.refresh_from_db()
        propia.refresh_from_db()
        self.assertFalse(hab.visible_cotizador)
        self.assertEqual(mascota.respuesta, 'Hay que recoger sus desechos. Los perros guía entran siempre.')
        self.assertEqual(propia.respuesta, 'El hospedaje es bonito.')

    def test_ninguna_pregunta_sembrada_sigue_ofreciendo_hospedaje(self):
        activas = PreguntaFrecuente.objects.filter(activo=True)
        self.assertTrue(activas.filter(pregunta=migracion.PREGUNTA_NUEVA).exists())
        for p in activas.exclude(pregunta=migracion.PREGUNTA_NUEVA):
            self.assertNotIn('hospedaje', f'{p.pregunta} {p.respuesta}'.lower().replace('no incluye hospedaje', ''))

    def test_el_cierre_desactiva_solo_las_tres_preguntas(self):
        for texto in [*cierre.PREGUNTAS, '¿Hay estacionamiento?']:
            PreguntaFrecuente.objects.create(pregunta=texto, respuesta='Sí.', activo=True)
        antes = PreguntaFrecuente.objects.filter(activo=True).count()
        cierre.desactivar(apps, None)
        self.assertEqual(PreguntaFrecuente.objects.filter(activo=True).count(), antes - 3)
        self.assertFalse(PreguntaFrecuente.objects.filter(pregunta__in=cierre.PREGUNTAS, activo=True).exists())

    def test_la_comparacion_de_habitaciones_se_desactiva_sin_borrarse(self):
        faq = PreguntaFrecuente.objects.create(pregunta=faq_habitaciones.PREGUNTA, respuesta='Igual.', activo=True)
        antes = PreguntaFrecuente.objects.filter(activo=True).count()
        faq_habitaciones.desactivar(apps, None)
        faq.refresh_from_db()
        self.assertFalse(faq.activo)
        self.assertEqual(PreguntaFrecuente.objects.filter(activo=True).count(), antes - 1)
