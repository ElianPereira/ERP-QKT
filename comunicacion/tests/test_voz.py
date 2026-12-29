"""Notas de voz (Issue #607). El proveedor y Meta siempre simulados."""
import base64
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from comunicacion import services_agente, services_guardia, services_voz
from comunicacion.models import ConversacionWhatsApp, MensajeWhatsApp, Responsable
from comunicacion.services_tablero import metricas_agente
from comunicacion.views_whatsapp import _procesar_cambio
from core_erp.test_utils import login_superuser_con_totp

from .test_agente import AGENTE, _cliente_falso, _respuesta, _texto, _uso
from .utils import TEL_CLIENTE, RespuestaFalsa, wa_settings

VOZ = dict(AGENTE, OPENAI_API_KEY_KOOXI='llave-de-prueba', ERP_KOOXI_VOZ_ESCUCHA_ACTIVO=True,
           ERP_KOOXI_VOZ_NUMEROS_PRUEBA=[], ERP_KOOXI_VOZ_MODELO='gpt-transcribe',
           ERP_KOOXI_VOZ_MAX_SEGUNDOS=120, ERP_KOOXI_VOZ_MAX_AUDIOS_NUMERO_DIA=15,
           ERP_KOOXI_VOZ_RESPUESTA_ACTIVO=False, ERP_KOOXI_VOZ_RESPUESTA_MODELO='gpt-audio-1.5',
           ERP_KOOXI_VOZ_RESPUESTA_VOZ='marin')


def _con_consumo(texto):
    respuesta = _respuesta(_texto(texto))
    respuesta.usage, respuesta.model = SimpleNamespace(input_tokens=10, output_tokens=5), 'claude-opus-5-5'
    return respuesta


def ogg(segundos, omitidas=312):
    """Lo mínimo que `duracion_ogg` lee: primera página con OpusHead y última con su posición."""
    cabeza = b'OggS\x00\x02' + bytes(8) + bytes(14) + b'OpusHead\x01\x01' + omitidas.to_bytes(2, 'little') + bytes(7)
    fin = b'OggS\x00\x04' + (int(segundos * 48000) + omitidas).to_bytes(8, 'little') + bytes(14)
    return cabeza + b'audio' * 10 + fin


class _Bajada(RespuestaFalsa):
    def __init__(self, contenido):
        super().__init__(200, {})
        self.content = contenido


def _audio(wamid='wamid.voz1', telefono=TEL_CLIENTE):
    return {'field': 'messages', 'value': {
        'contacts': [{'wa_id': telefono, 'profile': {'name': 'Ana'}}],
        'messages': [{'from': telefono, 'id': wamid, 'type': 'audio',
                      'audio': {'id': 'MEDIA1', 'mime_type': 'audio/ogg; codecs=opus', 'voice': True}}]}}


class DuracionTest(SimpleTestCase):
    def test_lee_la_duracion(self):
        self.assertEqual(services_voz.duracion_ogg(ogg(12.5)), 12.5)

    def test_otro_contenido_no_tiene_duracion(self):
        for contenido in (b'', b'OggS', b'ID3' + bytes(300), b'OggS' + bytes(300), ogg(5)[:45]):
            self.assertEqual(services_voz.duracion_ogg(contenido), 0)


@wa_settings(**VOZ)
class VozBase(TestCase):
    def setUp(self):
        self.transcripcion = RespuestaFalsa(200, {'text': 'Quiero una pasadía para 20 el 14 de febrero'})
        self.contenido = ogg(10)
        self.enviados, self.a_openai = [], []
        for objetivo, efecto in (('requests.post', self._post), ('requests.get', self._get)):
            p = patch(objetivo, side_effect=efecto)
            p.start()
            self.addCleanup(p.stop)

    def _post(self, url, **kw):
        if url == services_voz.URL_TRANSCRIPCION:
            self.a_openai.append(kw)
            if isinstance(self.transcripcion, Exception):
                raise self.transcripcion
            return self.transcripcion
        self.enviados.append(((kw.get('json') or {}).get('text') or {}).get('body', ''))
        return RespuestaFalsa(200, {'messages': [{'id': f'wamid.out{len(self.enviados)}'}]})

    def _get(self, url, **kw):
        if url.endswith('/MEDIA1'):
            return RespuestaFalsa(200, {'url': 'https://lookaside.test/a', 'mime_type': 'audio/ogg; codecs=opus',
                                        'file_size': len(self.contenido)})
        if url == 'https://lookaside.test/a':
            return _Bajada(self.contenido)
        return RespuestaFalsa(200, {'display_phone_number': ''})

    def recibir(self, *respuestas, cambio=None, texto='Perfecto, ¿me confirmas?'):
        cliente = _cliente_falso(*(respuestas or [_respuesta(_texto(texto))]))
        with patch.object(services_agente, '_cliente_ia', return_value=cliente):
            for pk in _procesar_cambio(cambio or _audio()):
                services_agente.procesar_conversacion(pk)
        return cliente

    @property
    def conv(self):
        return ConversacionWhatsApp.objects.get(telefono=TEL_CLIENTE)


class EscucharTest(VozBase):
    def test_transcribe_y_contesta_por_texto(self):
        cliente = self.recibir()
        nota = MensajeWhatsApp.objects.get(es_voz=True)
        self.assertEqual((nota.texto, nota.voz_segundos, nota.voz_modelo, nota.media_id),
                         ('Quiero una pasadía para 20 el 14 de febrero', 10, 'gpt-transcribe', ''))
        turno = cliente.enviados[0][-1]['content'][0]['text']
        self.assertIn(services_voz.ENCABEZADO, turno)
        self.assertIn('[Nota de voz] Quiero una pasadía', turno)
        self.assertEqual(self.enviados, [services_agente.AVISO_INICIAL, 'Perfecto, ¿me confirmas?'])
        datos = self.a_openai[0]['data']
        self.assertEqual((datos['model'], datos['languages[]']), ('gpt-transcribe', ['es']))
        self.assertNotIn('language', datos)

    def test_el_aviso_sale_antes_de_transcribir(self):
        orden = []
        original = self._post

        def _post(url, **kw):
            orden.append('voz' if url == services_voz.URL_TRANSCRIPCION else 'whatsapp')
            return original(url, **kw)
        with patch('requests.post', side_effect=_post):
            self.recibir()
        self.assertEqual(orden, ['whatsapp', 'voz', 'whatsapp'])

    def test_el_mismo_wamid_se_transcribe_una_vez(self):
        self.recibir()
        self.recibir()
        self.assertEqual(len(self.a_openai), 1)

    def test_un_texto_no_lleva_el_encabezado(self):
        cambio = _audio()
        cambio['value']['messages'][0].update(type='text', text={'body': 'Hola'})
        cliente = self.recibir(cambio=cambio)
        self.assertNotIn('Nota de voz', cliente.enviados[0][-1]['content'][0]['text'])
        self.assertEqual(self.a_openai, [])

    def test_en_pausa_no_se_transcribe(self):
        ConversacionWhatsApp.objects.create(telefono=TEL_CLIENTE, pausado_hasta=timezone.now() + timedelta(hours=1))
        self.recibir()
        self.assertEqual((self.a_openai, self.enviados), ([], []))
        self.assertEqual(MensajeWhatsApp.objects.get(es_voz=True).texto, services_voz.SIN_TRANSCRIBIR)


class QuienTest(VozBase):
    def _como_antes(self):
        self.recibir()
        self.assertEqual(self.a_openai, [])
        self.assertFalse(MensajeWhatsApp.objects.filter(es_voz=True).exists())
        self.assertTrue(MensajeWhatsApp.objects.filter(texto__contains='solo puede leer texto').exists())

    def test_apagado_todo_sigue_igual(self):
        with self.settings(ERP_KOOXI_VOZ_ESCUCHA_ACTIVO=False):
            self._como_antes()

    def test_sin_llave_no_escucha(self):
        with self.settings(OPENAI_API_KEY_KOOXI=''):
            self._como_antes()

    def test_numero_de_prueba_escucha_con_el_interruptor_apagado(self):
        with self.settings(ERP_KOOXI_VOZ_ESCUCHA_ACTIVO=False, ERP_KOOXI_VOZ_NUMEROS_PRUEBA=[TEL_CLIENTE[2:]]):
            self.recibir()
        self.assertEqual(len(self.a_openai), 1)

    def test_un_responsable_no_se_transcribe(self):
        Responsable.objects.create(rol='DIRECCION', nombre='Dir', telefono_wa=TEL_CLIENTE)
        self._como_antes()

    def test_un_proveedor_no_se_transcribe(self):
        ConversacionWhatsApp.objects.create(telefono=TEL_CLIENTE, de_proveedor=True)
        self._como_antes()

    def test_proveedor_con_pedido_en_curso_no_se_transcribe(self):
        with patch('comercial.services_proveedores_wa._solicitudes_de', return_value=[object()]):
            self.assertFalse(services_voz.escucha_a(TEL_CLIENTE))


    def test_el_contador_no_se_transcribe(self):
        with patch('contabilidad.services_cierre_wa.es_del_contador', return_value=True):
            self.assertFalse(services_voz.escucha_a(TEL_CLIENTE))


    def test_personal_con_tareas_de_hoy_no_se_transcribe(self):
        with patch('operaciones.services.espera_foto_de', return_value=True):
            self.assertFalse(services_voz.escucha_a(TEL_CLIENTE))


class NoEjecutaTest(VozBase):
    def test_lo_que_se_oye_no_activa_manejadores(self):
        for i, dicho in enumerate(('acepto', 'terminal 5000 cot 145', 'BAJA', 'listo', '5')):
            self.transcripcion = RespuestaFalsa(200, {'text': dicho})
            with patch.object(services_agente, 'confirmar_numero') as numero, \
                    patch.object(services_agente, '_atender_terminal') as terminal, \
                    patch.object(services_agente, 'registrar_baja') as baja, \
                    patch.object(services_agente, '_atender_archivo') as archivo, \
                    patch.object(services_agente, 'marcar_listo') as listo:
                cliente = self.recibir(cambio=_audio(wamid=f'wamid.v{i}'))
            for manejador in (numero, terminal, baja, archivo, listo):
                manejador.assert_not_called()
            self.assertIn(f'[Nota de voz] {dicho}', cliente.enviados[0][-1]['content'][0]['text'])


class FallasTest(VozBase):
    def _falla(self, esperado, llamadas):
        cliente = self.recibir()
        self.assertEqual(cliente.enviados, [])
        self.assertEqual(self.enviados[-1], esperado)
        self.assertEqual(len(self.a_openai), llamadas)
        self.assertEqual(MensajeWhatsApp.objects.get(es_voz=True).texto, services_voz.SIN_TRANSCRIBIR)

    def test_muy_larga_no_llama_al_proveedor(self):
        self.contenido = ogg(121)
        self._falla(services_voz.mensaje_larga(), 0)

    def test_muy_pesada_no_llama_al_proveedor(self):
        self.contenido = ogg(5) + bytes(services_voz.MAX_BYTES)
        self._falla(services_voz.mensaje_larga(), 0)

    def test_error_del_proveedor(self):
        self.transcripcion = RespuestaFalsa(500, {'error': 'x'})
        self._falla(services_voz.MENSAJE_FALLO, 1)

    def test_proveedor_sin_respuesta(self):
        import requests
        self.transcripcion = requests.Timeout()
        self._falla(services_voz.MENSAJE_FALLO, 1)

    def test_silencio_cuenta_en_el_costo(self):
        self.transcripcion = RespuestaFalsa(200, {'text': '  '})
        self._falla(services_voz.MENSAJE_FALLO, 1)
        self.assertEqual(MensajeWhatsApp.objects.get(es_voz=True).voz_segundos, 10)

    def test_tope_diario(self):
        with self.settings(ERP_KOOXI_VOZ_MAX_AUDIOS_NUMERO_DIA=1):
            self.recibir()
            self.recibir(cambio=_audio(wamid='wamid.voz2'))
        self.assertEqual((len(self.a_openai), self.enviados[-1]), (1, services_voz.MENSAJE_TOPE))

    def test_dos_fallas_seguidas_pasan_a_una_persona(self):
        self.transcripcion = RespuestaFalsa(500, {})
        self.recibir()
        self.assertFalse(self.conv.requiere_humano)
        self.recibir(cambio=_audio(wamid='wamid.voz2'))
        self.assertTrue(self.conv.requiere_humano)
        self.assertIn(services_agente.MENSAJE_HUMANO, self.enviados)


class ImpedimentoTest(VozBase):
    DATOS = {'servicio': 'PASADIA', 'fecha': '2027-02-14', 'personas': 20}

    def setUp(self):
        super().setUp()
        self.c = ConversacionWhatsApp.objects.create(telefono=TEL_CLIENTE)

    def _dice(self, texto, direccion='ENTRADA', **kw):
        MensajeWhatsApp.objects.create(conversacion=self.c, direccion=direccion, texto=texto, procesado=True, **kw)

    def _bloquea(self, herramienta='crear_cotizacion', **datos):
        return bool(services_voz.impedimento(self.c, herramienta, {**self.DATOS, **datos}))

    def test_sin_voz_no_estorba(self):
        self._dice('Pasadía para 20 el 14 de febrero')
        self.assertFalse(self._bloquea(correo='nuevo@example.com'))
        self.assertFalse(self._bloquea('confirmar_codigo_solicitud', codigo='123456'))

    def test_exige_haber_repetido_esa_fecha_y_esas_personas(self):
        self._dice('pasadía para veinte', es_voz=True)
        self.assertTrue(self._bloquea())
        self._dice('Pasadía el 14 de febrero de 2027 para 20 personas, ¿correcto?', 'AGENTE')
        self.assertFalse(self._bloquea())
        self.assertTrue(self._bloquea(personas=50))
        self.assertTrue(self._bloquea(fecha='2027-02-15'))

    def test_el_dia_no_confirma_las_personas_ni_un_precio(self):
        self._dice('pasadía', es_voz=True)
        self._dice('El 14 de febrero está libre, de 11:00 a 19:00. Total: $14,000.00', 'AGENTE')
        for personas in (14, 11, 19, 0):
            self.assertTrue(self._bloquea(personas=personas), personas)

    def test_un_aviso_automatico_no_cuenta_como_confirmacion(self):
        self._dice('pasadía', es_voz=True)
        self._dice('14 de febrero, 20 personas', 'AGENTE', automatico=True)
        self.assertTrue(self._bloquea())

    def test_correo_y_codigo_por_escrito(self):
        self._dice('soy ana@example.com, código 123456', es_voz=True)
        self._dice('14/02/2027, 20 personas', 'AGENTE')
        self.assertTrue(self._bloquea(correo='ana@example.com'))
        self.assertTrue(self._bloquea('registrar_solicitud_arco', correo='ana@example.com'))
        self.assertTrue(self._bloquea('confirmar_codigo_solicitud', codigo='123456'))
        self._dice('Ana@Example.com 123456')
        self.assertFalse(self._bloquea(correo='ana@example.com'))
        self.assertFalse(self._bloquea('confirmar_codigo_solicitud', codigo='123456'))

    def test_el_agente_no_llega_a_la_herramienta(self):
        self.recibir()
        with patch.object(services_agente, 'ejecutar') as ejecutar:
            cliente = self.recibir(_respuesta(_uso('crear_cotizacion', self.DATOS), stop='tool_use'),
                                   _respuesta(_texto('Confirmo: 14 de febrero, 20 personas')),
                                   cambio=_audio(wamid='wamid.voz2'))
        ejecutar.assert_not_called()
        self.assertTrue(cliente.enviados[1][-1]['content'][0]['is_error'])


class PantallasTest(VozBase):
    def test_tablero_y_chat(self):
        self.recibir()
        self.assertEqual(metricas_agente(7)['voz'], {'notas': 1, 'habladas': 0, 'sin_transcribir': 0, 'costo_usd': Decimal('0.00')})
        MensajeWhatsApp.objects.filter(es_voz=True).update(voz_segundos=600)
        self.assertEqual(metricas_agente(7)['voz']['costo_usd'], Decimal('0.05'))
        login_superuser_con_totp(self.client, get_user_model().objects.create_superuser('dir', 'd@qkt.test', 'x'))
        r = self.client.get(reverse('admin:comunicacion_conversacionwhatsapp_mensajes', args=[self.conv.pk]))
        self.assertContains(r, 'fa-microphone')
        self.assertContains(r, 'Quiero una pasadía para 20')

    def test_modelo_sin_precio_no_inventa_costo(self):
        self.recibir()
        MensajeWhatsApp.objects.filter(es_voz=True).update(voz_modelo='otro')
        self.assertIsNone(metricas_agente(7)['voz']['costo_usd'])


class GuionTest(SimpleTestCase):
    def test_sin_datos_basta_con_decirlo(self):
        self.assertEqual(services_voz.guion('*¡Claro!* 😊\n\n¿Qué tipo de evento es?'),
                         ('¡Claro! ¿Qué tipo de evento es?', True))

    def test_con_datos_dice_el_inicio_y_la_pregunta(self):
        texto = ('¡Qué gusto! Te paso los precios:\n- Básica: $2,000.00\n- Premium: $3,000.00\n\n'
                 'Las dos incluyen alberca.\n\n¿Cuál te gusta más?')
        self.assertEqual(services_voz.guion(texto), (
            f'¡Qué gusto! {services_voz.POR_ESCRITO} ¿Cuál te gusta más?', False))

    def test_ningun_dato_se_dice(self):
        for dato in ('Sale en $2,000.00.', 'Es el sábado.', 'Es el catorce de febrero.', 'Son dos mil pesos.',
                     'Cuesta quinientos.', 'Paga el cincuenta por ciento.', 'Tu folio es COT-145.',
                     'Entra a quintakooxtanil.com para verlo.', 'Escribe a hola@qkt.test ya.', 'Para veinte personas.'):
            dicho, basta = services_voz.guion(f'Con gusto. {dato} ¿Te late?')
            self.assertFalse(basta, dato)
            self.assertEqual(dicho, f'Con gusto. {services_voz.POR_ESCRITO} ¿Te late?')

    def test_sin_nada_que_decir_solo_texto(self):
        self.assertEqual(services_voz.guion('Son $2,000.00.'), ('', False))
        self.assertEqual(services_voz.guion('👍'), ('', False))

    def test_larga_se_corta_y_va_escrita(self):
        dicho, basta = services_voz.guion('Esta frase no trae ningún dato concreto. ' * 20 + '¿Seguimos?')
        self.assertFalse(basta)
        self.assertLessEqual(len(dicho), services_voz.MAX_GUION)
        self.assertTrue(dicho.endswith(f'{services_voz.POR_ESCRITO} ¿Seguimos?'))

    def test_mil_gracias_no_es_una_cifra(self):
        self.assertTrue(services_voz.guion('¡Mil gracias!')[1])


class HablarTest(VozBase):
    """Contestar con nota de voz."""

    def setUp(self):
        super().setUp()
        self.voz, self.notas, self.dichos, self.leido = 200, [], [], None
        self.enterContext(self.settings(ERP_KOOXI_VOZ_RESPUESTA_ACTIVO=True))

    def _post(self, url, **kw):
        if url == services_voz.URL_VOZ:
            texto = kw['json']['messages'][1]['content'].removeprefix('<leer>').removesuffix('</leer>')
            self.dichos.append(texto)
            return RespuestaFalsa(self.voz, {'choices': [{'message': {'audio': {
                'data': base64.b64encode(ogg(8)).decode(), 'transcript': self.leido or texto}}}]})
        if url.endswith('/media'):
            return RespuestaFalsa(200, {'id': 'SUBIDA1'})
        if (kw.get('json') or {}).get('type') == 'audio':
            self.notas.append(kw['json']['audio'])
            return RespuestaFalsa(200, {'messages': [{'id': 'wamid.nota'}]})
        return super()._post(url, **kw)

    def _texto_cliente(self, cuerpo, wamid='wamid.t1'):
        cambio = _audio(wamid=wamid)
        cambio['value']['messages'][0].update(type='text', text={'body': cuerpo})
        return cambio

    def _solo_texto(self, texto):
        self.assertEqual((self.enviados[-1], self.enviados.count(texto), self.notas), (texto, 1, []))

    def test_sin_datos_sale_solo_la_nota(self):
        cliente = self.recibir(texto="¡Hola! Soy Kooxi, de Quinta Ko'ox Tanil. ¿Qué celebran?")
        self.assertEqual(self.notas, [{'id': 'SUBIDA1', 'voice': True}])
        self.assertEqual(self.enviados, [services_agente.AVISO_INICIAL])
        self.assertEqual(self.dichos, ['¡Hola! Soy Cóoshi, de Quinta Co-ósh Taníl. ¿Qué celebran?'])
        nota = MensajeWhatsApp.objects.get(direccion='AGENTE', es_voz=True)
        self.assertEqual((nota.texto, nota.voz_segundos, nota.voz_modelo, nota.wamid),
                         ("¡Hola! Soy Kooxi, de Quinta Ko'ox Tanil. ¿Qué celebran?", 8, 'gpt-audio-1.5', 'wamid.nota'))
        self.assertIn(services_voz.ENCABEZADO_HABLADO, cliente.enviados[0][-1]['content'][0]['text'])

    def test_con_datos_sale_escrita_completa_y_hablada_sin_ellos(self):
        texto = 'Con gusto. Para 20 personas sale en $2,000.00. ¿Te la cotizo?'
        self.recibir(_con_consumo(texto))
        self.assertEqual(self.enviados[-1], texto)
        self.assertEqual(self.dichos, [f'Con gusto. {services_voz.POR_ESCRITO} ¿Te la cotizo?'])
        self.assertEqual(len(self.notas), 1)
        self.assertEqual(services_agente._respuestas_de_hoy().count(), 1)

    def test_un_texto_nunca_recibe_voz(self):
        self.recibir()
        self.notas.clear()
        self.recibir(cambio=self._texto_cliente('Gracias'), texto='¡A ti!')
        self._solo_texto('¡A ti!')

    def test_si_pide_que_le_escriban_ya_no_habla(self):
        self.transcripcion = RespuestaFalsa(200, {'text': 'mejor escríbeme, estoy en el trabajo'})
        self.recibir(texto='Claro')
        self._solo_texto('Claro')
        self.transcripcion = RespuestaFalsa(200, {'text': '¿y tienen alberca?'})
        self.recibir(cambio=_audio('wamid.voz2'), texto='Sí tenemos')
        self._solo_texto('Sí tenemos')
        self.transcripcion = RespuestaFalsa(200, {'text': 'ya puedes, mándame audio'})
        self.recibir(cambio=_audio('wamid.voz3'), texto='Va')
        self.assertEqual(len(self.notas), 1)

    def test_apagado_contesta_por_texto_salvo_numeros_de_prueba(self):
        with self.settings(ERP_KOOXI_VOZ_RESPUESTA_ACTIVO=False):
            self.recibir(texto='Claro')
            self._solo_texto('Claro')
        with self.settings(ERP_KOOXI_VOZ_RESPUESTA_ACTIVO=False, ERP_KOOXI_VOZ_NUMEROS_PRUEBA=[TEL_CLIENTE]):
            self.recibir(cambio=_audio('wamid.voz2'))
        self.assertEqual(len(self.notas), 1)

    def test_si_falla_la_voz_llega_el_texto_una_vez(self):
        self.voz = 500
        with self.assertLogs('comunicacion.services_voz', 'ERROR'):
            self.recibir(texto='Claro')
        self._solo_texto('Claro')

    def test_si_no_leyo_el_guion_se_descarta(self):
        self.leido = 'Claro que sí, te hago un descuento'
        self.recibir(texto='Claro')
        self._solo_texto('Claro')

    def test_si_meta_no_la_acepta_llega_el_texto(self):
        with patch.object(services_agente, 'enviar_whatsapp_voz') as enviar:
            enviar.return_value.estado = 'FALLIDO'
            self.recibir(texto='Claro')
        self._solo_texto('Claro')

    def test_lo_que_detiene_el_filtro_no_se_dice(self):
        self.recibir(texto='Lo consulto en el ERP')
        self.assertEqual((self.enviados[-1], self.dichos), (services_guardia.RESPUESTA_SEGURA, []))

    def test_meta_la_rechaza_despues_y_llega_escrita_una_vez(self):
        self.recibir(_con_consumo('Claro'))
        fallo = {'field': 'messages', 'value': {'statuses': [{'id': 'wamid.nota', 'status': 'failed'}]}}
        for _ in range(2):
            with self.captureOnCommitCallbacks(execute=True):
                _procesar_cambio(fallo)
        self.assertEqual(self.enviados[1:], ['Claro'])
        entregado = {'field': 'messages', 'value': {'statuses': [{'id': 'wamid.nota', 'status': 'delivered'}]}}
        with self.captureOnCommitCallbacks() as pendientes:
            _procesar_cambio(entregado)
        self.assertEqual(pendientes, [])

    def test_tablero(self):
        self.recibir(texto='Claro')
        MensajeWhatsApp.objects.filter(direccion='AGENTE', es_voz=True).update(voz_segundos=60)
        voz = metricas_agente(7)['voz']
        self.assertEqual((voz['notas'], voz['habladas'], voz['costo_usd']), (1, 1, Decimal('0.08')))


class LlegaMientrasContestaTest(VozBase):
    def test_un_mensaje_que_llega_durante_la_respuesta_tambien_se_contesta(self):
        segundo = _audio('wamid.t2')
        segundo['value']['messages'][0].update(type='text', text={'body': '¿Y tienen alberca?'})
        original = services_agente.responder

        def _responder(conv, texto, **kw):
            if 'alberca' not in texto:
                _procesar_cambio(segundo)
            return original(conv, texto, **kw)
        with patch.object(services_agente, 'responder', _responder):
            self.recibir(_respuesta(_texto('Uno')), _respuesta(_texto('Dos')))
        self.assertEqual(self.enviados[1:], ['Uno', 'Dos'])
