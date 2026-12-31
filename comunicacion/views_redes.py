"""
Webhook de Facebook e Instagram: comentarios (`changes`) y mensajes privados (`messaging`).

Es la misma app de Meta que WhatsApp, así que comparte su firma y su token de verificación. Lo que esté
apagado se responde con 200 y no se guarda.
"""
import hmac
import json
import logging
from datetime import datetime, timezone

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, HttpResponseForbidden
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core_erp.ratelimit import rate_limit

from . import services_agente, services_comentarios, services_redes
from .views_whatsapp import _firma_valida

logger = logging.getLogger(__name__)


def _momento(segundos):
    return datetime.fromtimestamp(int(segundos), tz=timezone.utc) if segundos else None


def _facebook(valor: dict):
    if valor.get('item') != 'comment' or not valor.get('comment_id'):
        return None
    accion, autor = valor.get('verb'), valor.get('from') or {}
    if accion == 'remove':
        services_comentarios.borrar(valor['comment_id'])
    elif accion == 'edited':
        services_comentarios.editar(valor['comment_id'], valor.get('message', ''))
    elif accion == 'add' and str(autor.get('id', '')) != settings.META_PAGINA_ID.strip():
        padre, publicacion = valor.get('parent_id', ''), valor.get('post_id', '')
        return services_comentarios.recibir(
            'FACEBOOK', comentario_id=valor['comment_id'], raiz_id='' if padre == publicacion else padre,
            publicacion_id=publicacion, texto=valor.get('message', ''), autor_id=str(autor.get('id', '')),
            autor=autor.get('name', ''), publicado_en=_momento(valor.get('created_time')),
            enlace=(valor.get('post') or {}).get('permalink_url', ''))
    return None


def _instagram(valor: dict, cuenta_id: str, momento):
    autor = valor.get('from') or {}
    if not valor.get('id') or str(autor.get('id', '')) == cuenta_id or autor.get('self_ig_scoped_id'):
        return None
    return services_comentarios.recibir(
        'INSTAGRAM', comentario_id=str(valor['id']), raiz_id=str(valor.get('parent_id') or ''),
        publicacion_id=str((valor.get('media') or {}).get('id', '')), texto=valor.get('text', ''),
        autor_id=str(autor.get('id', '')), autor=autor.get('username', ''), publicado_en=momento)


@rate_limit(key='redes_webhook', limit=300, window=60)
@csrf_exempt
@require_http_methods(['GET', 'POST'])
def redes_webhook(request):
    if request.method == 'GET':
        token = settings.META_WA_WEBHOOK_TOKEN
        if (token and request.GET.get('hub.mode') == 'subscribe'
                and hmac.compare_digest(request.GET.get('hub.verify_token', '').encode(), token.encode())):
            return HttpResponse(request.GET.get('hub.challenge', ''), content_type='text/plain')
        return HttpResponseForbidden()
    if not _firma_valida(request):
        logger.warning('Webhook de redes con firma inválida o sin META_WA_APP_SECRET')
        return HttpResponseForbidden()
    try:
        datos = json.loads(request.body)
    except ValueError:
        return HttpResponse(status=400)

    objeto = datos.get('object')
    comentarios = services_comentarios.modo() != services_comentarios.APAGADO
    canal = {'page': 'MESSENGER', 'instagram': 'INSTAGRAM'}.get(objeto)
    mensajes = canal and services_redes.modo() != services_redes.APAGADO
    por_contestar = set()
    # Un evento mal formado no debe hacer que Meta reintente el lote; los comentarios los recupera el repaso.
    for entrada in datos.get('entry') or []:
        for cambio in (entrada.get('changes') or []) if comentarios else []:
            try:
                comentario = None
                valor = cambio.get('value') or {}
                if objeto == 'page' and cambio.get('field') == 'feed':
                    comentario = _facebook(valor)
                elif objeto == 'instagram' and cambio.get('field') == 'comments':
                    comentario = _instagram(valor, str(entrada.get('id', '')), _momento(entrada.get('time')))
                if comentario:
                    services_comentarios.lanzar(comentario)
            except Exception:
                logger.exception('Webhook de redes: no se pudo procesar un comentario')
        for evento in (entrada.get('messaging') or []) if mensajes else []:
            try:
                conv = services_redes.recibir(canal, evento)
                if conv:
                    por_contestar.add(conv.pk)
            except Exception:
                logger.exception('Webhook de redes: no se pudo procesar un mensaje')
    for conv_id in por_contestar:
        transaction.on_commit(lambda cid=conv_id: services_agente.lanzar_procesamiento(cid))
    return HttpResponse('ok')
