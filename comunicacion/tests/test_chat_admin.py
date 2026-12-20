"""Bandeja tipo WhatsApp de Comunicación → Conversaciones: leer, contestar y
pausar o reactivar a Kooxi con un botón."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comunicacion import services_agente
from comunicacion.models import ConversacionWhatsApp, MensajeWhatsApp, Pendiente
from comunicacion.services_pendientes import registrar_pendiente
from core_erp.test_utils import login_superuser_con_totp

from .utils import TEL_CLIENTE, wa_settings


def _conv(telefono=TEL_CLIENTE, nombre='Ana', **kw):
    conv = ConversacionWhatsApp.objects.create(telefono=telefono, nombre=nombre, **kw)
    MensajeWhatsApp.objects.create(conversacion=conv, direccion='ENTRADA',
                                   texto='Hola, ¿tienen libre el 14?\nSomos 80', wamid=f'w-{telefono}')
    MensajeWhatsApp.objects.create(conversacion=conv, direccion='AGENTE', texto='¡Hola Ana! Déjame revisar.')
    return conv


@wa_settings(ERP_KOOXI_PAUSA_HUMANO_HORAS=12)
class ChatAdminTest(TestCase):
    def setUp(self):
        cache.clear()
        self.usuario = User.objects.create_superuser('dir', 'd@qkt.test', 'x')
        login_superuser_con_totp(self.client, self.usuario)
        self.conv = _conv()
        self.url = reverse('admin:comunicacion_conversacionwhatsapp_change', args=[self.conv.pk])
        self.lista = reverse('admin:comunicacion_conversacionwhatsapp_changelist')

    def test_bandeja_lista_los_chats_con_la_ultima_linea(self):
        espera = _conv(telefono='525555550077', nombre='Beto', requiere_humano=True)
        r = self.client.get(self.lista)
        self.assertContains(r, 'Ana')
        self.assertContains(r, 'Kooxi: ¡Hola Ana!')
        self.assertContains(r, 'Elige un chat')
        r = self.client.get(self.lista, {'ver': 'humano'})
        self.assertEqual([c['conv'] for c in r.context['chats']], [espera])

    def test_buscar_por_texto_del_mensaje(self):
        _conv(telefono='525555550077', nombre='Beto')
        MensajeWhatsApp.objects.create(conversacion=self.conv, direccion='ENTRADA', texto='quiero alberca')
        r = self.client.get(self.lista, {'q': 'alberca'})
        self.assertEqual([c['conv'] for c in r.context['chats']], [self.conv])

    def test_chat_muestra_burbujas_con_saltos_de_linea(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'qkt-chat__burbuja--cliente')
        self.assertContains(r, 'qkt-chat__burbuja--kooxi')
        self.assertContains(r, 'Hola, ¿tienen libre el 14?\nSomos 80')
        self.assertContains(r, 'Pausar a Kooxi')
        self.assertContains(r, 'name="texto"')

    def test_pausar_y_reactivar_con_un_boton(self):
        self.client.post(self.url, {'accion': 'pausar'})
        self.conv.refresh_from_db()
        self.assertTrue(self.conv.agente_en_pausa())
        self.assertGreater(self.conv.pausado_hasta, timezone.now() + timedelta(hours=11))
        r = self.client.get(self.url)
        self.assertContains(r, 'Que Kooxi vuelva a contestar')

        self.client.post(self.url, {'accion': 'reactivar'})
        self.conv.refresh_from_db()
        self.assertFalse(self.conv.agente_en_pausa())
        self.assertIsNone(self.conv.pausado_hasta)

    def test_reactivar_quita_requiere_humano_y_cierra_pendiente(self):
        self.conv.requiere_humano = True
        self.conv.motivo_humano = 'Quiere hablar con alguien'
        self.conv.save()
        registrar_pendiente(tipo='PASE_HUMANO', titulo='Ana espera', rol='ENCARGADO', objeto=self.conv,
                            clave_idempotencia='pase:test')
        r = self.client.get(self.url)
        self.assertContains(r, 'Este cliente espera a una persona')
        self.assertContains(r, 'Quiere hablar con alguien')
        self.client.post(self.url, {'accion': 'reactivar'})
        self.conv.refresh_from_db()
        self.assertFalse(self.conv.requiere_humano)
        self.assertEqual(self.conv.motivo_humano, '')
        self.assertFalse(Pendiente.objects.filter(estado='ABIERTO').exists())

    def test_enviar_pausa_a_kooxi(self):
        with patch.object(services_agente, 'enviar_whatsapp',
                          return_value=SimpleNamespace(estado='ENVIADO', proveedor_id='wamid.x')):
            r = self.client.post(self.url, {'accion': 'enviar', 'texto': 'Hola Ana, soy Elián'})
        self.assertRedirects(r, self.url, fetch_redirect_response=False)
        self.assertTrue(self.conv.mensajes.filter(direccion='HUMANO', enviado_por=self.usuario).exists())
        self.conv.refresh_from_db()
        self.assertTrue(self.conv.agente_en_pausa())

    def test_ventana_cerrada_oculta_la_caja_de_texto(self):
        self.conv.mensajes.update(created_at=timezone.now() - timedelta(hours=30))
        r = self.client.get(self.url)
        self.assertNotContains(r, 'name="texto"')
        self.assertContains(r, 'no deja mandarle mensajes libres')

    def test_fragmento_de_mensajes_para_refrescar(self):
        url = reverse('admin:comunicacion_conversacionwhatsapp_mensajes', args=[self.conv.pk])
        r = self.client.get(url)
        self.assertContains(r, 'Déjame revisar')
        self.assertNotContains(r, '<html')

    def test_datos_y_tabla_clasica_siguen_disponibles(self):
        r = self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_datos', args=[self.conv.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'name="cliente"')
        self.assertNotContains(r, 'name="requiere_humano"')
        r = self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_tabla'))
        self.assertEqual(r.context['cl'].result_count, 1)


class ChatVendedoraTest(TestCase):
    """La vendedora lee y contesta los chats; no ve otras áreas."""

    def setUp(self):
        call_command('crear_grupos_permisos', verbosity=0)
        self.usuaria = User.objects.create_user('vende', 'v@qkt.test', 'x', is_staff=True)
        self.usuaria.groups.add(Group.objects.get(name='Vendedor'))
        self.client.force_login(self.usuaria)
        self.conv = _conv()

    def test_puede_abrir_y_pausar(self):
        url = reverse('admin:comunicacion_conversacionwhatsapp_change', args=[self.conv.pk])
        self.assertEqual(self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_changelist')).status_code,
                         200)
        self.assertContains(self.client.get(url), 'Pausar a Kooxi')
        self.client.post(url, {'accion': 'pausar'})
        self.conv.refresh_from_db()
        self.assertTrue(self.conv.agente_en_pausa())

    def test_sin_permiso_de_cambio_no_puede_escribir(self):
        grupo = Group.objects.get(name='Vendedor')
        grupo.permissions.remove(*grupo.permissions.filter(codename='change_conversacionwhatsapp'))
        self.usuaria = User.objects.get(pk=self.usuaria.pk)
        self.client.force_login(self.usuaria)
        url = reverse('admin:comunicacion_conversacionwhatsapp_change', args=[self.conv.pk])
        r = self.client.get(url)
        self.assertNotContains(r, 'name="texto"')
        self.assertEqual(self.client.post(url, {'accion': 'pausar'}).status_code, 403)

    def test_no_ve_el_tablero_de_costos(self):
        self.assertEqual(self.client.get(reverse('admin:comunicacion_tablero_agente')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_changelist')),
                               'Tablero de Kooxi')
