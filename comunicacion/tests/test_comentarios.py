"""Kooxi en los comentarios de Facebook e Instagram."""
import hashlib
import hmac
import json
from datetime import timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

import anthropic
import requests
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comunicacion import services_agente, services_comentarios
from comunicacion.models import ComentarioRed, Pendiente
from comunicacion.services_retencion import purgar_conversaciones
from core_erp.test_utils import login_superuser_con_totp

from .test_agente import AGENTE, SECRETO, TOKEN, _cliente_falso, _respuesta, _uso
from .utils import RespuestaFalsa, error_meta, wa_settings

PAGINA, IG = '111', '222'
COMENTARIOS = {**AGENTE, 'META_PAGINA_ID': PAGINA, 'META_PAGINA_TOKEN': 'SECRETO_SISTEMA',
               'ERP_KOOXI_COMENTARIOS_MODO': 'PUBLICAR', 'META_ADS_TOKEN': '', 'META_ADS_CUENTA_ID': ''}


def _hora(cuando=None):
    return (cuando or timezone.now()).strftime('%Y-%m-%dT%H:%M:%S+0000')


class MetaFalsa:
    """Graph API en memoria: `lecturas` por ruta y lo publicado en `publicados`."""

    def __init__(self, lecturas=None, al_publicar=None):
        self.lecturas = {PAGINA: {'access_token': 'TOKEN_PAGINA',
                                  'instagram_business_account': {'id': IG, 'username': 'quinta'}},
                         **(lecturas or {})}
        self.al_publicar, self.publicados, self.llamadas = al_publicar, [], []

    def __call__(self, metodo, url, params=None, data=None, headers=None, timeout=None):
        ruta = url.split('/', 4)[4]
        self.llamadas.append((metodo, url, params, headers))
        if metodo == 'POST':
            if self.al_publicar:
                resultado = self.al_publicar
                if isinstance(resultado, Exception):
                    raise resultado
                return resultado
            self.publicados.append((ruta, data['message']))
            return RespuestaFalsa(payload={'id': 'r1'})
        lectura = self.lecturas.get(ruta, {'data': []})
        return lectura if isinstance(lectura, RespuestaFalsa) else RespuestaFalsa(payload=lectura)


def _decision(accion, respuesta=''):
    return _respuesta(_uso('responder_comentario', {'accion': accion, 'respuesta': respuesta}), stop='tool_use')


class Base(TestCase):
    def comentario(self, texto='¿Cuánto cuesta para 50?', **datos):
        datos = {'plataforma': 'FACEBOOK', 'comentario_id': 'p_c1', 'raiz_id': 'p_c1', 'publicacion_id': 'p',
                 'autor_id': '9', 'autor': 'Ana', 'publicado_en': timezone.now(), **datos}
        return ComentarioRed.objects.create(texto=texto, **datos)

    def atender(self, com, *respuestas, meta=None, **kw):
        self.meta = meta or MetaFalsa()
        self.ia = _cliente_falso(*respuestas)
        with patch('comunicacion.services_meta_social.requests.request', self.meta), \
                patch.object(services_agente, '_cliente_ia', return_value=self.ia), \
                patch('comunicacion.services_pendientes._avisar_urgente'):
            estado = services_comentarios.atender(com.pk, **kw)
        com.refresh_from_db()
        return estado


@wa_settings(**COMENTARIOS)
class AtenderTest(Base):
    def test_contesta_la_pregunta_concreta_y_firma(self):
        com = self.comentario()
        self.assertEqual(self.atender(com, _decision('RESPONDER', 'Para 50 personas sale en *$9,000.00*.')),
                         'RESPONDIDO')
        ruta, texto = self.meta.publicados[0]
        self.assertEqual(ruta, 'p_c1/comments')
        self.assertEqual(texto, f'Para 50 personas sale en $9,000.00.\n\n{services_comentarios.FIRMA}')
        self.assertEqual((com.respuesta_id, com.tipo_respuesta), ('r1', 'ESPECIFICA'))

    def test_usa_las_herramientas_publicas_y_rechaza_las_demas(self):
        com = self.comentario()
        self.atender(com, _respuesta(_uso('preguntas_frecuentes', {}, 'a'), _uso('mi_reservacion', {}, 'b'),
                                     stop='tool_use'), _decision('RESPONDER', 'Listo.'))
        resultados = self.ia.enviados[1][-1]['content']
        self.assertEqual([r['is_error'] for r in resultados], [False, True])
        ofrecidas = {h['name'] for h in self.ia.beta.messages.create.call_args.kwargs['tools']}
        self.assertEqual(ofrecidas, {*services_comentarios.PUBLICAS, 'responder_comentario'})

    def test_sin_dato_sale_la_generica(self):
        com = self.comentario('¿Tienen helipuerto?')
        self.atender(com, _decision('GENERICA'))
        self.assertEqual((com.estado, com.tipo_respuesta), ('RESPONDIDO', 'GENERICA'))
        self.assertIn('quintakooxtanil.com', self.meta.publicados[0][1])

    def test_si_la_ia_falla_o_no_decide_sale_la_generica(self):
        com = self.comentario()
        with patch.object(services_agente, '_llamar_modelo',
                          side_effect=anthropic.APIConnectionError(request=MagicMock())):
            self.atender(com)
        self.assertEqual((com.estado, com.tipo_respuesta), ('RESPONDIDO', 'GENERICA'))
        otro = self.comentario(comentario_id='p_c2', raiz_id='p_c2')
        self.atender(otro, _respuesta())
        self.assertEqual((otro.estado, otro.tipo_respuesta), ('RESPONDIDO', 'GENERICA'))

    def test_comentario_sin_texto_y_tope_diario_no_gastan_ia(self):
        sticker = self.comentario('')
        self.atender(sticker)
        with self.settings(ERP_KOOXI_COMENTARIOS_MAX_DIA=0):
            otro = self.comentario(comentario_id='p_c2', raiz_id='p_c2')
            self.atender(otro)
        self.assertEqual({sticker.tipo_respuesta, otro.tipo_respuesta}, {'GENERICA'})
        self.assertEqual({sticker.estado, otro.estado}, {'RESPONDIDO'})

    def test_la_guardia_detiene_datos_que_no_son_publicos(self):
        for n, texto in enumerate(('Tu folio es COT-045', 'Llama al 999 123 4567', 'Escribe a ana@example.com',
                                   'Mira https://otro.com', 'Lo vi en el ERP', 'x' * 701)):
            with self.subTest(texto=texto[:20]):
                com = self.comentario(comentario_id=f'g{n}', raiz_id=f'g{n}', autor_id=str(n))
                self.atender(com, _decision('RESPONDER', texto))
                self.assertEqual((com.estado, com.tipo_respuesta), ('RESPONDIDO', 'GENERICA'))
                self.assertNotIn(texto, self.meta.publicados[0][1])
                self.assertTrue(com.motivo)

    def test_queja_texto_fijo_y_pendiente_sin_texto_del_cliente(self):
        com = self.comentario('Pésimo servicio, me robaron')
        self.atender(com, _decision('QUEJA'))
        self.assertEqual(self.meta.publicados[0][1], services_comentarios.respuesta_queja())
        p = Pendiente.objects.get(tipo='QUEJA')
        self.assertEqual((p.severidad, p.rol), ('URGENTE', 'ENCARGADO'))
        self.assertNotIn('robaron', p.detalle)

    def test_spam_no_se_contesta(self):
        com = self.comentario('Gana dinero')
        self.assertEqual(self.atender(com, _decision('OMITIR')), 'OMITIDO')
        self.assertEqual(self.meta.publicados, [])

    def test_no_repite_si_la_pagina_ya_contesto(self):
        com = self.comentario()
        meta = MetaFalsa({'p_c1/comments': {'data': [{'from': {'id': PAGINA}, 'created_time': _hora()}]}})
        self.assertEqual(self.atender(com, meta=meta), 'ATENDIDO')
        self.assertEqual(meta.publicados, [])

    def test_una_respuesta_anterior_en_el_hilo_no_cuenta(self):
        com = self.comentario(comentario_id='p_c5', raiz_id='p_c1')
        antes = _hora(timezone.now() - timedelta(hours=1))
        meta = MetaFalsa({'p_c1/comments': {'data': [{'from': {'id': PAGINA}, 'created_time': antes}]}})
        self.assertEqual(self.atender(com, _decision('RESPONDER', 'Claro.'), meta=meta), 'RESPONDIDO')
        self.assertEqual(meta.publicados[0][0], 'p_c1/comments')

    def test_tope_por_autor_en_la_misma_publicacion(self):
        for i in range(3):
            self.comentario(comentario_id=f'v{i}', raiz_id=f'v{i}', estado='RESPONDIDO', respondido_en=timezone.now())
        self.assertEqual(self.atender(self.comentario()), 'OMITIDO')

    def test_falla_de_meta_reintenta_con_el_mismo_texto_y_luego_avisa(self):
        com = self.comentario()
        caida = MetaFalsa(al_publicar=requests.ConnectionError('SECRETO_SISTEMA TOKEN_PAGINA'))
        self.assertEqual(self.atender(com, _decision('RESPONDER', 'Sale en $9,000.00.'), meta=caida), 'PENDIENTE')
        self.assertNotIn('SECRETO', com.motivo)
        self.assertNotIn('TOKEN', com.motivo)
        self.assertEqual(self.atender(com), 'RESPONDIDO')  # sin volver a llamar al modelo
        self.assertIn('$9,000.00', self.meta.publicados[0][1])

        otro = self.comentario(comentario_id='p_c2', raiz_id='p_c2', intentos=services_comentarios.MAX_INTENTOS - 1)
        self.assertEqual(self.atender(otro, _decision('GENERICA'), meta=caida), 'ERROR')
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia=f'comentario_error:{otro.pk}').exists())

    def test_credencial_rechazada_avisa_a_direccion_una_vez(self):
        meta = MetaFalsa(al_publicar=error_meta(190))
        for i in range(2):
            self.atender(self.comentario(comentario_id=f'k{i}', raiz_id=f'k{i}'), _decision('GENERICA'), meta=meta)
        self.assertEqual(Pendiente.objects.filter(rol='DIRECCION', severidad='URGENTE').count(), 1)

    def test_dos_procesos_no_contestan_el_mismo(self):
        com = self.comentario(estado='PROCESANDO', tomado_en=timezone.now())
        self.assertEqual(self.atender(com), '')
        self.assertEqual(self.meta.llamadas, [])

    def test_borrado_mientras_se_contesta_no_revive_el_texto(self):
        com = self.comentario()

        def _borra(*a, **k):
            services_comentarios.borrar(com.comentario_id)
            return 'RESPONDER', 'Listo.', {}
        with patch.object(services_comentarios, '_decidir', side_effect=_borra):
            self.atender(com)
        self.assertEqual((com.texto, com.autor), ('', ''))

    def test_borrador_no_publica_hasta_que_lo_piden(self):
        com = self.comentario()
        with self.settings(ERP_KOOXI_COMENTARIOS_MODO='BORRADOR'):
            self.assertEqual(self.atender(com, _decision('RESPONDER', 'Listo.')), 'BORRADOR')
            self.assertEqual(self.meta.publicados, [])
            self.assertEqual(self.atender(com), '')
            self.assertEqual(self.atender(com, publicar_borrador=True), 'RESPONDIDO')
        self.assertEqual(len(self.meta.publicados), 1)

    def test_instagram_contesta_en_el_hilo(self):
        com = self.comentario(plataforma='INSTAGRAM', comentario_id='i2', raiz_id='i1')
        self.atender(com, _decision('RESPONDER', 'Claro.'))
        self.assertEqual(self.meta.publicados[0][0], 'i1/replies')

    def test_el_token_nunca_va_en_la_url(self):
        self.atender(self.comentario(), _decision('GENERICA'))
        for _, url, params, headers in self.meta.llamadas:
            self.assertNotIn('SECRETO', f'{url}{params}')
            self.assertNotIn('TOKEN', f'{url}{params}')
        self.assertEqual(self.meta.llamadas[-1][3]['Authorization'], 'Bearer TOKEN_PAGINA')


@wa_settings(**COMENTARIOS)
class WebhookTest(TestCase):
    URL = '/api/comentarios/webhook/'

    def enviar(self, objeto, campo, valor, firma=None, entrada=None):
        cuerpo = json.dumps({'object': objeto, 'entry': [{'id': IG, 'time': int(timezone.now().timestamp()),
                                                          **(entrada or {}), 'changes': [{'field': campo, 'value': valor}]}]})
        firma = firma or 'sha256=' + hmac.new(SECRETO.encode(), cuerpo.encode(), hashlib.sha256).hexdigest()
        with patch.object(services_comentarios, 'atender') as self.atender, \
                self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.URL, cuerpo, content_type='application/json',
                                    headers={'X-Hub-Signature-256': firma})

    def facebook(self, **extra):
        return {'item': 'comment', 'verb': 'add', 'comment_id': 'p_1', 'post_id': 'p', 'parent_id': 'p',
                'from': {'id': '9', 'name': 'Ana'}, 'message': 'Precio', 'created_time': int(timezone.now().timestamp()),
                **extra}

    def test_verificacion(self):
        datos = {'hub.mode': 'subscribe', 'hub.challenge': '123'}
        self.assertEqual(self.client.get(self.URL, {**datos, 'hub.verify_token': TOKEN}).content, b'123')
        self.assertEqual(self.client.get(self.URL, {**datos, 'hub.verify_token': 'ñ'}).status_code, 403)

    def test_firma_invalida(self):
        self.assertEqual(self.enviar('page', 'feed', self.facebook(), firma='sha256=x').status_code, 403)
        self.assertFalse(ComentarioRed.objects.exists())

    def test_facebook_guarda_y_lanza_una_sola_vez(self):
        self.enviar('page', 'feed', self.facebook())
        com = ComentarioRed.objects.get()
        self.atender.assert_called_once_with(com.pk)
        self.assertEqual((com.raiz_id, com.publicacion_id, com.texto), ('p_1', 'p', 'Precio'))
        self.enviar('page', 'feed', self.facebook())
        self.atender.assert_not_called()

    def test_respuesta_en_un_hilo_e_ignora_lo_propio_y_lo_ajeno(self):
        self.enviar('page', 'feed', self.facebook(comment_id='p_2', parent_id='p_1'))
        self.assertEqual(ComentarioRed.objects.get().raiz_id, 'p_1')
        self.enviar('page', 'feed', self.facebook(comment_id='p_3', **{'from': {'id': PAGINA}}))
        self.enviar('page', 'feed', {'item': 'reaction', 'verb': 'add'})
        self.assertEqual(ComentarioRed.objects.count(), 1)

    def test_borrado_quita_los_datos(self):
        self.enviar('page', 'feed', self.facebook())
        self.enviar('page', 'feed', {'item': 'comment', 'verb': 'remove', 'comment_id': 'p_1'})
        com = ComentarioRed.objects.get()
        self.assertEqual((com.estado, com.texto, com.autor), ('OMITIDO', '', ''))

    def test_instagram(self):
        valor = {'id': 'i1', 'text': 'Info', 'from': {'id': '8', 'username': 'ana'}, 'media': {'id': 'm', 'ad_id': 'a'}}
        self.enviar('instagram', 'comments', valor)
        com = ComentarioRed.objects.get()
        self.assertEqual((com.plataforma, com.raiz_id, com.publicacion_id, com.autor), ('INSTAGRAM', 'i1', 'm', 'ana'))
        self.enviar('instagram', 'comments', {**valor, 'id': 'i2', 'from': {'id': IG}})
        self.assertEqual(ComentarioRed.objects.count(), 1)

    def test_apagado_o_sin_token_no_guarda_nada(self):
        for ajuste in ({'ERP_KOOXI_COMENTARIOS_MODO': 'APAGADO'}, {'ERP_KOOXI_COMENTARIOS_MODO': 'otro'},
                       {'META_PAGINA_TOKEN': ''}):
            with self.settings(**ajuste):
                self.assertEqual(self.enviar('page', 'feed', self.facebook()).status_code, 200)
        self.assertFalse(ComentarioRed.objects.exists())


@wa_settings(**COMENTARIOS)
class RepasoTest(Base):
    def repasar(self, lecturas, *respuestas):
        self.meta = MetaFalsa(lecturas)
        with patch('comunicacion.services_meta_social.requests.request', self.meta), \
                patch.object(services_agente, '_cliente_ia', return_value=_cliente_falso(*respuestas)), \
                patch('comunicacion.services_pendientes._avisar_urgente'):
            return services_comentarios.repasar()

    def test_cubre_los_anuncios_nuevos_sin_configurar_nada(self):
        lecturas = {
            'anuncio_fb/comments': {'data': [
                {'id': 'c1', 'message': '¿Precio?', 'from': {'id': '9', 'name': 'Ana'}, 'created_time': _hora()},
                {'id': 'c2', 'message': 'Hola', 'from': {'id': PAGINA}, 'created_time': _hora()},
                {'id': 'c3', 'message': 'Viejo', 'from': {'id': '7'},
                 'created_time': _hora(timezone.now() - timedelta(days=30))}]},
            'anuncio_ig/comments': {'data': [
                {'id': 'i1', 'text': 'Info', 'username': 'luis', 'timestamp': _hora(), 'replies': {'data': [
                    {'id': 'i2', 'text': 'Va', 'username': 'quinta', 'timestamp': _hora()}]}}]},
        }
        anuncios = {('FACEBOOK', 'anuncio_fb'), ('INSTAGRAM', 'anuncio_ig')}
        with self.settings(META_ADS_TOKEN='T', META_ADS_CUENTA_ID='1'), \
                patch('marketing.services.proveedores.ProveedorMeta.publicaciones_de_anuncios', return_value=anuncios):
            r = self.repasar(lecturas, _decision('GENERICA'), _decision('GENERICA'))
        self.assertEqual((r['nuevos'], r['atendidos'], r['fallas']), (2, 2, 0))
        self.assertEqual({ruta for ruta, _ in self.meta.publicados}, {'c1/comments', 'i1/replies'})

    def test_sin_permiso_en_instagram_sigue_con_facebook(self):
        r = self.repasar({
            f'{PAGINA}/published_posts': {'data': [{'id': 'pub'}]}, f'{IG}/media': {'data': [{'id': 'm1'}, {'id': 'm2'}]},
            'm1/comments': error_meta(10),
            'pub/comments': {'data': [{'id': 'c1', 'message': 'Hola', 'from': {'id': '9'}, 'created_time': _hora()}]},
        }, _decision('GENERICA'))
        self.assertEqual((r['atendidos'], r['fallas']), (1, 1))

    def test_retoma_lo_que_se_quedo_a_medias(self):
        com = self.comentario(estado='PROCESANDO', tomado_en=timezone.now() - timedelta(minutes=11))
        self.repasar({}, _decision('GENERICA'))
        com.refresh_from_db()
        self.assertEqual(com.estado, 'RESPONDIDO')

    def test_comandos(self):
        salida = StringIO()
        with self.settings(ERP_KOOXI_COMENTARIOS_MODO='APAGADO'):
            call_command('atender_comentarios', stdout=salida)
        self.assertIn('apagado', salida.getvalue())
        meta = MetaFalsa({'debug_token': {'data': {'scopes': ['pages_show_list']}}})
        with patch('comunicacion.services_meta_social.requests.request', meta):
            call_command('revisar_comentarios_meta', stdout=salida)
        self.assertIn('instagram_manage_comments', salida.getvalue())


@wa_settings(**COMENTARIOS)
class AdminYRetencionTest(Base):
    def test_admin_muestra_reintenta_y_pide_confirmar(self):
        login_superuser_con_totp(self.client, self._superusuario())
        com = self.comentario('<script>x</script>', estado='ERROR', enlace='https://facebook.com/x')
        borrador = self.comentario(comentario_id='b', raiz_id='b', estado='BORRADOR', respuesta='Hola')
        lista = reverse('admin:comunicacion_comentariored_changelist')
        self.assertContains(self.client.get(lista), '&lt;script&gt;x')
        self.assertContains(self.client.get(reverse('admin:comunicacion_comentariored_change', args=[com.pk])),
                            'Abrir en Facebook')
        self.client.post(lista, {'action': 'reintentar', '_selected_action': [com.pk]})
        com.refresh_from_db()
        self.assertEqual((com.estado, com.intentos), ('PENDIENTE', 0))
        with patch.object(services_comentarios, 'atender', return_value='RESPONDIDO') as atender:
            datos = {'action': 'publicar_borradores', '_selected_action': [borrador.pk]}
            self.client.post(lista, datos)
            atender.assert_not_called()
            self.client.post(lista, {**datos, 'confirmar': 'si'})
            atender.assert_called_once()

    def _superusuario(self):
        from django.contrib.auth.models import User
        return User.objects.create_superuser('dir', password='x')

    def test_se_borran_al_ano(self):
        self.comentario(publicado_en=timezone.now() - timedelta(days=366))
        self.comentario(comentario_id='nuevo')
        self.assertEqual(purgar_conversaciones(aplicar=True)['comentarios'], 1)
        self.assertEqual(ComentarioRed.objects.get().comentario_id, 'nuevo')
