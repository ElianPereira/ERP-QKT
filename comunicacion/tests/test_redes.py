"""Kooxi en Messenger e Instagram: entrada, respuesta, aislamiento y métricas por canal."""
import hashlib
import hmac
import json
from datetime import timedelta
from importlib import import_module
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from django.apps import apps
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Cotizacion
from comunicacion import services_agente, services_comentarios, services_guardia, services_redes, services_tablero
from comunicacion.models import ComentarioRed, ConversacionWhatsApp, MensajeWhatsApp, Pendiente, Visita
from core_erp.test_utils import login_superuser_con_totp
from marketing.models import Lead

from .test_agente import SECRETO, _cliente_falso, _respuesta, _texto, _uso
from .test_comentarios import COMENTARIOS, PAGINA, MetaFalsa
from .test_tablero_seguimiento import _con_uso
from .utils import error_meta, wa_settings

PSID = '12345679991112233'  # termina en el teléfono de un cliente a propósito
REDES = {**COMENTARIOS, 'ERP_KOOXI_MENSAJES_MODO': 'PUBLICAR', 'ERP_KOOXI_PALABRA_PRUEBA': 'pruebakooxi'}


class MetaMensajes(MetaFalsa):
    """Los envíos a `/messages` quedan en `enviados` como (persona, texto)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.enviados = []

    def __call__(self, metodo, url, params=None, data=None, **k):
        r = super().__call__(metodo, url, params, {**(data or {}), 'message': (data or {}).get('message', '')}, **k)
        if metodo == 'POST' and url.endswith('/messages') and not self.al_publicar:
            self.enviados.append((json.loads(data['recipient'])['id'], json.loads(data['message'])['text']))
            r._payload = {'message_id': f'mid.{uuid4()}'}
        return r


class Base(TestCase):
    def llega(self, *eventos, objeto='page', ia=(), meta=None):
        """Entrega el webhook firmado y deja que Kooxi conteste."""
        cuerpo = json.dumps({'object': objeto, 'entry': [{'id': PAGINA, 'messaging': list(eventos)}]})
        firma = 'sha256=' + hmac.new(SECRETO.encode(), cuerpo.encode(), hashlib.sha256).hexdigest()
        self.meta = meta or MetaMensajes()
        self.ia = _cliente_falso(*ia)
        with patch('comunicacion.services_meta_social.requests.request', self.meta), \
                patch.object(services_agente, '_cliente_ia', return_value=self.ia), \
                patch.object(services_agente, 'enviar_whatsapp') as self.whatsapp, \
                patch('comunicacion.services_pendientes._avisar_urgente'), \
                self.captureOnCommitCallbacks(execute=True):
            r = self.client.post('/api/redes/webhook/', cuerpo, content_type='application/json',
                                 headers={'X-Hub-Signature-256': firma})
        self.assertEqual(r.status_code, 200)

    @staticmethod
    def mensaje(texto='¿Cuánto cuesta?', mid='m1', quien=PSID, **extra):
        return {'sender': {'id': quien}, 'recipient': {'id': PAGINA}, 'message': {'mid': mid, 'text': texto, **extra}}

    @staticmethod
    def eco(texto, mid='e1'):
        return {'sender': {'id': PAGINA}, 'recipient': {'id': PSID},
                'message': {'mid': mid, 'text': texto, 'is_echo': True}}

    def conv(self):
        return ConversacionWhatsApp.objects.get()


@wa_settings(**REDES)
class ChatTest(Base):
    def test_contesta_por_messenger_con_aviso_inicial_y_sin_asteriscos(self):
        meta = MetaMensajes({PSID: {'first_name': 'Ana', 'last_name': 'Pech'}})
        self.llega(self.mensaje(), ia=[_respuesta(_texto('Sale en *$4,000.00*.'))], meta=meta)
        self.assertEqual(self.meta.enviados, [(PSID, services_redes.AVISO_INICIAL), (PSID, 'Sale en $4,000.00.')])
        self.whatsapp.assert_not_called()
        conv = self.conv()
        self.assertEqual((conv.canal, conv.contacto_id, conv.nombre, conv.contacto),
                         ('MESSENGER', PSID, 'Ana Pech', 'Messenger'))
        self.assertEqual(self.ia.beta.messages.create.call_args.kwargs['system'][0]['text'],
                         services_redes.SYSTEM_PROMPT)

    def test_instagram_usa_su_canal(self):
        self.llega(self.mensaje(), objeto='instagram', ia=[_respuesta(_texto('Hola.'))])
        self.assertEqual(self.conv().canal, 'INSTAGRAM')

    def test_no_contesta_dos_veces_la_misma_entrega(self):
        self.llega(self.mensaje(), ia=[_respuesta(_texto('Hola.'))])
        self.llega(self.mensaje())
        self.assertEqual(self.meta.enviados, [])

    def test_el_id_de_meta_nunca_se_toma_por_un_telefono(self):
        cliente = Cliente.objects.create(nombre='Otro', telefono=PSID[-10:], email='otro@example.com')
        Cotizacion.objects.create(cliente=cliente, tipo_servicio='PASADIA', num_personas=15,
                                  fecha_evento=timezone.localdate() + timedelta(days=20))
        self.llega(self.mensaje(), ia=[_respuesta(_texto('Hola.'))])
        conv = self.conv()
        self.assertFalse(any(c.isdigit() for c in conv.telefono))
        self.assertIsNone(conv.cliente)
        self.assertIn('folio', services_guardia.revisar_filtro(conv, 'Es la COT-%03d' % Cotizacion.objects.get().pk))
        self.assertEqual((conv.folio, Lead.objects.get().fuente, Lead.objects.get().cliente),
                         (f'MSG-{conv.pk:04d}', 'FACEBOOK', None))

    def test_no_hay_herramientas_de_reservacion_ni_aunque_las_pida(self):
        self.llega(self.mensaje(), ia=[
            _respuesta(_uso('mi_reservacion', {}, 'a'), _uso('crear_cotizacion', {}, 'b'), stop='tool_use'),
            _respuesta(_texto('Escríbenos por WhatsApp.'))])
        resultados = self.ia.enviados[1][-1]['content']
        self.assertTrue(all(r['is_error'] for r in resultados))
        self.assertFalse(Cotizacion.objects.exists())

    def test_un_boton_u_orden_escrito_aqui_no_se_ejecuta(self):
        with patch.object(services_agente, 'atender_boton') as boton, \
                patch.object(services_agente, '_atender_terminal') as terminal:
            self.llega(self.mensaje('pend:1:ok'), ia=[_respuesta(_texto('Hola.'))])
        boton.assert_not_called()
        terminal.assert_not_called()

    def test_enlace_a_whatsapp_con_el_resumen(self):
        self.llega(self.mensaje(), ia=[
            _respuesta(_uso('continuar_en_whatsapp', {'resumen': 'Pasadía para 20 el 5 de enero'}), stop='tool_use'),
            _respuesta(_texto('Te la preparo por WhatsApp.'))])
        texto = self.meta.enviados[-1][1]
        self.assertIn('https://wa.me/525555550002?text=', texto)
        self.assertIn('Pasad%C3%ADa', texto)

    def test_visita_con_el_telefono_que_dicta(self):
        inicio = timezone.localtime() + timedelta(days=2)
        with patch('comunicacion.services_visitas.horarios_disponibles',
                   return_value=[inicio.replace(second=0, microsecond=0)]):
            self.llega(self.mensaje('Soy Ana, 9995556677'), ia=[
                _respuesta(_uso('agendar_visita', {'inicio': inicio.strftime('%Y-%m-%dT%H:%M'), 'nombre': 'Ana',
                                                   'telefono': '999 555 6677'}), stop='tool_use'),
                _respuesta(_texto('Listo, te confirmamos al 999 555 6677.'))])
        self.assertEqual(Visita.objects.get().telefono, '529995556677')
        self.assertIn('999 555 6677', self.meta.enviados[-1][1])

    def test_pase_a_una_persona(self):
        self.llega(self.mensaje('Quiero una persona'), ia=[
            _respuesta(_uso('pasar_a_humano', {'motivo': 'Lo pidió'}), stop='tool_use'), _respuesta(_texto('Va.'))])
        self.assertTrue(self.conv().requiere_humano)
        self.assertIn('Messenger', Pendiente.objects.get(tipo='PASE_HUMANO').titulo)

    def test_eco_propio_se_ignora_y_el_de_una_persona_pausa(self):
        self.llega(self.mensaje(), ia=[_respuesta(_texto('Hola.'))])
        self.llega(self.eco('Hola.'))
        self.assertFalse(self.conv().agente_en_pausa())
        self.llega(self.eco('Yo te atiendo', 'e2'))
        self.assertTrue(self.conv().agente_en_pausa())
        self.assertEqual(MensajeWhatsApp.objects.get(direccion='HUMANO').texto, 'Yo te atiendo')

    def test_audio_anuncio_borrado_y_eventos_sin_mensaje(self):
        audio = self.mensaje(None, attachments=[{'type': 'audio'}], referral={'ad_id': '77'})
        self.llega(audio, {'sender': {'id': PSID}, 'read': {'watermark': 1}}, ia=[_respuesta(_texto('Escríbemelo.'))])
        self.assertIn('nota de voz', MensajeWhatsApp.objects.get(direccion='ENTRADA').texto)
        self.assertEqual(self.conv().anuncio_id, '77')
        self.llega({'sender': {'id': PSID}, 'recipient': {'id': PAGINA}, 'message': {'mid': 'm1', 'is_deleted': True}})
        self.assertEqual(MensajeWhatsApp.objects.get(direccion='ENTRADA').texto, services_redes.BORRADO)

    def test_si_meta_no_deja_contestar_avisa_a_direccion(self):
        self.llega(self.mensaje(), ia=[_respuesta(_texto('Hola.'))], meta=MetaMensajes(al_publicar=error_meta(10)))
        self.assertEqual(Pendiente.objects.filter(rol='DIRECCION', severidad='URGENTE').count(), 1)

    def test_modo_prueba_solo_guarda_a_quien_escribe_la_palabra(self):
        with self.settings(ERP_KOOXI_MENSAJES_MODO='PRUEBA'):
            self.llega(self.mensaje('Hola'))
            self.assertFalse(ConversacionWhatsApp.objects.exists())
            self.llega(self.mensaje('PruebaKooxi ¿precio?', 'm2'), ia=[_respuesta(_texto('Sí.'))])
            self.assertEqual(MensajeWhatsApp.objects.filter(direccion='ENTRADA').get().texto, '¿precio?')
            self.llega(self.mensaje('¿Y para 20?', 'm3'), ia=[_respuesta(_texto('También.'))])
            self.assertEqual(self.meta.enviados[-1][1], 'También.')
        with self.settings(ERP_KOOXI_MENSAJES_MODO='APAGADO'):
            self.llega(self.mensaje('Hola', 'm4', quien='5'))
        self.assertEqual(ConversacionWhatsApp.objects.count(), 1)

    def test_partir_respeta_el_limite_de_cada_canal(self):
        texto = 'canción ' * 400
        for canal, limite in (('MESSENGER', 2000), ('INSTAGRAM', 1000)):
            trozos = services_redes.partir(texto, canal)
            self.assertEqual(' '.join(trozos), texto.strip())
            self.assertTrue(all((len(t.encode()) if canal == 'INSTAGRAM' else len(t)) <= limite for t in trozos))

    def test_id_largo_de_instagram_cabe(self):
        self.assertLessEqual(len(services_redes.id_mensaje('x' * 300)), 191)


@wa_settings(**REDES)
class EnlaceWhatsAppTest(Base):
    TEL = '529995556677'

    def enlace(self, **extra):
        """El cliente escribe por Messenger y Kooxi le da el enlace; devuelve el texto que lleva escrito."""
        self.llega(self.mensaje(**extra), ia=[
            _respuesta(_uso('continuar_en_whatsapp', {'resumen': 'Pasadía para 20'}), stop='tool_use'),
            _respuesta(_texto('Va.'))])
        return parse_qs(urlparse(self.meta.enviados[-1][1].split()[-1]).query)['text'][0]

    def escribe(self, texto, telefono=TEL, wamid='w1', referral=None):
        with self.captureOnCommitCallbacks(execute=True):
            return services_agente.recibir_mensaje(telefono=telefono, nombre='Ana', texto=texto, wamid=wamid,
                                                   referral=referral)

    def red(self):
        return ConversacionWhatsApp.objects.get(canal='MESSENGER')

    def test_el_codigo_liga_el_chat_con_el_numero_y_conserva_el_anuncio(self):
        texto = self.enlace(referral={'ad_id': '77', 'ads_context_data': {'ad_title': 'Pasadía'}})
        self.assertRegex(texto, r'\(Ref\. K-[A-Z2-9]{6}\)$')
        wa = self.escribe(texto)
        self.assertEqual(wa.mensajes.get().texto, 'Hola, vengo de Messenger. Pasadía para 20')
        red = self.red()
        self.assertEqual((red.vinculada_a, red.telefono_verificado, red.codigo_enlace), (wa, self.TEL, None))
        self.assertEqual((red.llego_por, wa.llego_por), ('ANUNCIO', 'RED'))
        lead = Lead.objects.get()
        self.assertEqual((lead.telefono, lead.fuente, lead.anuncio_id), (self.TEL, 'META_ANUNCIO', '77'))
        # Lo que siga escribiendo por Messenger es del mismo prospecto.
        self.llega(self.mensaje(mid='m9'), ia=[_respuesta(_texto('Hola.'))])
        self.assertEqual(Lead.todos.count(), 1)

    def test_el_codigo_sirve_una_vez_y_vence(self):
        texto = self.enlace()
        ConversacionWhatsApp.objects.update(codigo_enlace_en=timezone.now() - timedelta(days=8))
        self.escribe(texto)
        self.assertIsNone(self.red().vinculada_a)
        ConversacionWhatsApp.objects.filter(canal='MESSENGER').update(codigo_enlace_en=timezone.now())
        primero = self.escribe(texto, wamid='w2')
        self.escribe(texto, telefono='529990001122', wamid='w3')
        self.assertEqual(self.red().vinculada_a, primero)

    def test_si_ya_era_prospecto_se_fusionan_y_cuenta_una_vez(self):
        self.escribe('Hola')
        texto = self.enlace(referral={'ad_id': '77'})
        self.assertEqual(Lead.objects.count(), 2)
        self.escribe(texto, wamid='w2')
        lead = Lead.objects.get()
        self.assertEqual((lead.telefono, lead.fuente, lead.anuncio_id), (self.TEL, 'META_ANUNCIO', '77'))
        fusionado = Lead.todos.get(fusionado_con=lead)
        self.assertEqual((fusionado.nombre, fusionado.conversacion), ('', None))

    def test_ligado_sigue_sin_dar_reservaciones_en_messenger(self):
        self.escribe(self.enlace())
        self.llega(self.mensaje(mid='m9'), ia=[
            _respuesta(_uso('mi_reservacion', {}), stop='tool_use'), _respuesta(_texto('Por WhatsApp.'))])
        self.assertTrue(self.ia.enviados[1][-1]['content'][0]['is_error'])

    def test_telefono_dictado_para_visita_no_toca_el_prospecto_de_ese_numero(self):
        self.escribe('Hola')
        self.llega(self.mensaje(), ia=[_respuesta(_texto('Hola.'))])
        with self.captureOnCommitCallbacks(execute=True):
            Visita.objects.create(conversacion=self.red(), nombre='X', telefono=self.TEL,
                                  inicio=timezone.now() + timedelta(days=2))
        self.assertEqual(Lead.objects.get(conversacion=self.red()).etapa, Lead.VISITA_AGENDADA)

    def test_como_llego_sin_anuncio(self):
        casos = (({'reply_to': {'story': {'id': '1'}}}, 'HISTORIA'), ({'referral': {'ref': 'qr', 'source': 'SHORTLINK'}}, 'ENLACE'),
                 ({}, 'DIRECTO'))
        for i, (extra, origen) in enumerate(casos):
            self.llega(self.mensaje(mid=f'x{i}', quien=f'9{i}', **extra), objeto='instagram',
                       ia=[_respuesta(_texto('Hola.'))])
            self.assertEqual(ConversacionWhatsApp.objects.get(contacto_id=f'9{i}').llego_por, origen)
        self.assertEqual(self.escribe('Hola, me gustaría información.').llego_por, 'WEB')
        self.assertEqual(self.escribe('Hola', telefono='529990001122', wamid='w2').llego_por, 'DIRECTO')
        anuncio = self.escribe('Hola', telefono='529990001144', wamid='w3', referral={'source_id': '77'})
        self.assertEqual(anuncio.origen, 'ANUNCIO')
        # La migración llena los chats anteriores: con anuncio registrado o por su cuenta.
        chats = ConversacionWhatsApp.objects.filter(pk=anuncio.pk)
        llenar = import_module('comunicacion.migrations.0029_origen_de_chats_anteriores').llenar
        for anuncio_id, origen in (('77', 'ANUNCIO'), ('', 'DIRECTO')):
            chats.update(origen='', anuncio_id=anuncio_id)
            llenar(apps, None)
            self.assertEqual(chats.get().origen, origen)
        # Un chat anterior a este dato, sin anuncio, cuenta como orgánico.
        self.assertEqual(ConversacionWhatsApp(telefono='529990001133').llego_por, 'DIRECTO')

    def test_el_tablero_cuenta_a_la_persona_una_vez_con_su_cotizacion(self):
        self.escribe(self.enlace())
        cliente = Cliente.objects.create(nombre='Ana', telefono=self.TEL, email='ana@example.com')
        Cotizacion.objects.create(cliente=cliente, tipo_servicio='PASADIA', num_personas=15,
                                  fecha_evento=timezone.localdate() + timedelta(days=20))
        m = services_tablero.metricas_agente(7)
        self.assertEqual(m['origenes'], [{'canal': 'Messenger', 'origen': 'Orgánico', 'conversaciones': 1,
                                          'con_telefono': 1, 'con_cotizacion': 1, 'con_pago': 0}])
        self.assertEqual(m['conversion']['nuevas'], 1)
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', password='x'))
        r = self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_change', args=[self.red().pk]))
        self.assertContains(r, 'Siguió por WhatsApp')
        self.assertContains(self.client.get(reverse('admin:comunicacion_tablero_agente')), 'Cómo llegaron')


@wa_settings(**REDES)
class ComentariosEnPruebaTest(TestCase):
    def test_solo_entra_el_que_trae_la_palabra(self):
        with self.settings(ERP_KOOXI_COMENTARIOS_MODO='PRUEBA'):
            self.assertIsNone(services_comentarios.recibir('FACEBOOK', comentario_id='1', texto='Precio'))
            com = services_comentarios.recibir('FACEBOOK', comentario_id='2', texto='pruebakooxi ¿precio?')
            self.assertEqual(com.texto, '¿precio?')
            meta = MetaFalsa()
            with patch('comunicacion.services_meta_social.requests.request', meta), \
                    patch.object(services_comentarios, '_decidir', return_value=('GENERICA', '', {})):
                self.assertEqual(services_comentarios.atender(com.pk), 'RESPONDIDO')
        self.assertEqual(len(meta.publicados), 1)


@wa_settings(**REDES)
class BandejaYTableroTest(Base):
    def setUp(self):
        self.llega(self.mensaje(), ia=[_con_uso(_respuesta(_texto('Hola.')), entrada=250_000, salida=0, lectura=0)])
        ahora = timezone.now()
        for i, (estado, tipo) in enumerate((('RESPONDIDO', 'ESPECIFICA'), ('RESPONDIDO', 'GENERICA'),
                                            ('OMITIDO', ''), ('ERROR', ''))):
            ComentarioRed.objects.create(
                plataforma='FACEBOOK', comentario_id=str(i), raiz_id=str(i), estado=estado, tipo_respuesta=tipo,
                publicado_en=ahora - timedelta(minutes=4), respondido_en=ahora if tipo else None,
                modelo='claude-opus-5-5' if tipo else '', tokens_entrada=500_000 if tipo else 0)
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', password='x'))

    def test_metricas_y_costo_por_canal(self):
        m = services_tablero.metricas_agente(7)
        canales = {c['nombre']: (c['recibidos'], c['respuestas_ia'], str(c['costo_usd'])) for c in m['canales']}
        self.assertEqual(canales, {'WhatsApp': (0, 0, '0.00'), 'Messenger': (1, 1, '1.00'),
                                   'Comentarios de Facebook': (4, 2, '4.00')})
        self.assertEqual(str(m['consumo']['costo_usd']), '5.00')
        self.assertEqual(m['conversion']['nuevas'], 1)
        c = m['comentarios']
        self.assertEqual((c['recibidos'], c['contestados'], c['tasa'], c['sin_contestar'], c['minutos']), (4, 2, 67, 1, 4))

    def test_pantallas_y_reporte(self):
        self.assertContains(self.client.get(reverse('admin:comunicacion_tablero_agente')), 'Comentarios de Facebook')
        conv = self.conv()
        for nombre in ('change', 'datos'):
            r = self.client.get(reverse(f'admin:comunicacion_conversacionwhatsapp_{nombre}', args=[conv.pk]))
            self.assertContains(r, 'Messenger')
            self.assertNotContains(r, conv.telefono)
        self.assertEqual(self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_tabla')).status_code, 200)
        for extra in ({}, {'formato': 'excel'}):
            self.assertEqual(self.client.get(reverse('reportes:kooxi'), extra).status_code, 200)

    def test_una_persona_contesta_desde_el_erp(self):
        meta = MetaMensajes()
        with patch('comunicacion.services_meta_social.requests.request', meta):
            self.client.post(reverse('admin:comunicacion_conversacionwhatsapp_change', args=[self.conv().pk]),
                             {'accion': 'enviar', 'texto': 'Soy Rosa'})
        self.assertEqual(meta.enviados, [(PSID, 'Soy Rosa')])
        self.assertTrue(self.conv().agente_en_pausa())
