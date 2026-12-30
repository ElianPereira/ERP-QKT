"""
Página de Facebook y cuenta de Instagram de la Quinta en la Graph API: comentarios y mensajes privados.

Basta el token de un usuario del sistema con acceso a la página: el token de la página y la cuenta de
Instagram ligada se piden a Meta. El token viaja en la cabecera, nunca en la URL ni en un mensaje de error.
"""
import json

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

TIMEOUT = 20
MAX_PAGINAS = 5
AVISOS_DE_META = 'feed,messages,message_echoes,messaging_postbacks,messaging_referrals'
CODIGOS_CREDENCIAL = {10, 102, 190}


class MetaError(Exception):
    """Meta no hizo lo que se pidió."""


class CredencialMetaError(MetaError):
    """Token vencido o sin el permiso necesario."""


class YaNoExisteError(MetaError):
    """El comentario o la publicación se borró (o no es visible)."""


def fecha_meta(valor):
    """`2026-12-30T18:00:00+0000` → datetime con zona, o None."""
    fecha = parse_datetime(valor or '')
    return timezone.make_aware(fecha) if fecha and timezone.is_naive(fecha) else fecha


class PaginaMeta:
    def __init__(self):
        self.pagina_id = settings.META_PAGINA_ID.strip()
        self._token = ''
        self._instagram = {}

    @staticmethod
    def configurada() -> bool:
        return bool(settings.META_PAGINA_ID.strip() and settings.META_PAGINA_TOKEN)

    def _cargar(self):
        if self._token:
            return
        datos = self._pedir('GET', self.pagina_id, {'fields': 'access_token,instagram_business_account{id,username}'},
                            token=settings.META_PAGINA_TOKEN)
        self._token = datos.get('access_token') or settings.META_PAGINA_TOKEN
        self._instagram = datos.get('instagram_business_account') or {}

    @property
    def instagram_id(self) -> str:
        self._cargar()
        return str(self._instagram.get('id') or '')

    def _limpiar(self, texto) -> str:
        texto = str(texto)
        for secreto in (settings.META_PAGINA_TOKEN, self._token):
            if secreto:
                texto = texto.replace(secreto, '***')
        return texto

    def _pedir(self, metodo, ruta, datos=None, token=None) -> dict:
        if token is None:
            self._cargar()
            token = self._token
        try:
            r = requests.request(
                metodo, f'https://graph.facebook.com/{settings.META_PAGINA_API_VERSION}/{ruta}',
                params=datos if metodo == 'GET' else None, data=datos if metodo == 'POST' else None,
                headers={'Authorization': f'Bearer {token}'}, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise MetaError(f'Sin respuesta de Meta: {self._limpiar(exc)}') from exc
        try:
            cuerpo = r.json()
        except ValueError:
            cuerpo = {}
        error = cuerpo.get('error') if isinstance(cuerpo, dict) else None
        if error or r.status_code >= 400:
            error = error or {}
            codigo = error.get('code') or 0
            mensaje = f'Meta respondió ({codigo or r.status_code}): {self._limpiar(error.get("message") or "")}'
            if codigo in CODIGOS_CREDENCIAL or 200 <= codigo < 300:
                raise CredencialMetaError(mensaje)
            if codigo == 100 and error.get('error_subcode') == 33:
                raise YaNoExisteError(mensaje)
            raise MetaError(mensaje)
        return cuerpo

    def _paginar(self, ruta, datos):
        """Sigue los cursores; no usa `paging.next` porque esa URL lleva el token."""
        datos = dict(datos)
        for _ in range(MAX_PAGINAS):
            cuerpo = self._pedir('GET', ruta, datos)
            yield from cuerpo.get('data') or []
            paginas = cuerpo.get('paging') or {}
            datos['after'] = (paginas.get('cursors') or {}).get('after')
            if not paginas.get('next') or not datos['after']:
                return

    def es_propio(self, plataforma, autor_id='', usuario='') -> bool:
        if plataforma == 'FACEBOOK':
            return str(autor_id) == self.pagina_id
        self._cargar()
        return bool((autor_id and str(autor_id) == self.instagram_id)
                    or (usuario and usuario == self._instagram.get('username')))

    # ── Lectura ──

    def publicaciones_recientes(self, limite=25) -> set:
        """Publicaciones normales de la página y de Instagram; las de anuncios las da la cuenta publicitaria."""
        publicaciones = {('FACEBOOK', p['id']) for p in self._pedir(
            'GET', f'{self.pagina_id}/published_posts', {'fields': 'id', 'limit': limite}).get('data') or []}
        if self.instagram_id:
            publicaciones |= {('INSTAGRAM', p['id']) for p in self._pedir(
                'GET', f'{self.instagram_id}/media', {'fields': 'id', 'limit': limite}).get('data') or []}
        return publicaciones

    def comentarios(self, plataforma, publicacion_id, desde):
        """Comentarios de otras personas posteriores a `desde`, como argumentos de `services_comentarios.recibir`."""
        if plataforma == 'FACEBOOK':
            for c in self._paginar(f'{publicacion_id}/comments', {
                    'filter': 'stream', 'order': 'reverse_chronological', 'limit': 100,
                    'fields': 'id,message,from{id,name},created_time,parent{id},permalink_url'}):
                fecha = fecha_meta(c.get('created_time'))
                if fecha and fecha < desde:
                    return
                autor = c.get('from') or {}
                if not self.es_propio(plataforma, autor.get('id', '')):
                    yield dict(comentario_id=c['id'], raiz_id=(c.get('parent') or {}).get('id', ''),
                               texto=c.get('message', ''), autor_id=autor.get('id', ''),
                               autor=autor.get('name', ''), publicado_en=fecha, enlace=c.get('permalink_url', ''))
            return
        campos = 'id,text,username,timestamp,from{id,username}'
        for raiz in self._paginar(f'{publicacion_id}/comments', {'fields': f'{campos},replies{{{campos}}}',
                                                                 'limit': 50}):
            for c in [raiz, *((raiz.get('replies') or {}).get('data') or [])]:
                fecha = fecha_meta(c.get('timestamp'))
                autor = c.get('from') or {}
                usuario = c.get('username') or autor.get('username', '')
                if (fecha and fecha < desde) or self.es_propio(plataforma, autor.get('id', ''), usuario):
                    continue
                yield dict(comentario_id=c['id'], raiz_id='' if c is raiz else raiz['id'], texto=c.get('text', ''),
                           autor_id=autor.get('id', ''), autor=usuario, publicado_en=fecha)

    def ya_contestado(self, comentario) -> bool:
        """¿La página ya escribió en ese hilo después del comentario? (una persona, la respuesta automática de
        Meta o un envío nuestro cuya confirmación se perdió)."""
        if comentario.plataforma == 'FACEBOOK':
            hilo = self._paginar(f'{comentario.raiz_id}/comments', {
                'filter': 'stream', 'fields': 'from{id},created_time', 'limit': 100})
        else:
            hilo = self._paginar(f'{comentario.raiz_id}/replies', {
                'fields': 'from{id,username},username,timestamp', 'limit': 50})
        for r in hilo:
            autor = r.get('from') or {}
            fecha = fecha_meta(r.get('created_time') or r.get('timestamp'))
            if (self.es_propio(comentario.plataforma, autor.get('id', ''), r.get('username', ''))
                    and fecha and fecha >= comentario.publicado_en.replace(microsecond=0)):
                return True
        return False

    # ── Escritura ──

    def contestar(self, comentario, texto) -> str:
        ruta = 'comments' if comentario.plataforma == 'FACEBOOK' else 'replies'
        return str(self._pedir('POST', f'{comentario.raiz_id}/{ruta}', {'message': texto}).get('id', ''))

    # ── Mensajes privados (Messenger e Instagram) ──

    def enviar_mensaje(self, contacto_id, texto) -> str:
        return str(self._pedir('POST', f'{self.pagina_id}/messages', {
            'recipient': json.dumps({'id': contacto_id}), 'messaging_type': 'RESPONSE',
            'message': json.dumps({'text': texto})}).get('message_id', ''))

    def nombre_de(self, canal, contacto_id) -> str:
        if canal == 'INSTAGRAM':
            datos = self._pedir('GET', contacto_id, {'fields': 'name,username'})
            return datos.get('name') or datos.get('username') or ''
        datos = self._pedir('GET', contacto_id, {'fields': 'first_name,last_name'})
        return ' '.join(filter(None, (datos.get('first_name'), datos.get('last_name'))))

    # ── Puesta en marcha ──

    def diagnostico(self) -> dict:
        self._cargar()
        permisos = self._pedir('GET', 'debug_token', {'input_token': settings.META_PAGINA_TOKEN},
                               token=settings.META_PAGINA_TOKEN).get('data') or {}
        avisos = self._pedir('GET', f'{self.pagina_id}/subscribed_apps').get('data') or []
        return {
            'pagina': self._pedir('GET', self.pagina_id, {'fields': 'name'}).get('name', ''),
            'instagram': self._instagram.get('username', ''),
            'permisos': sorted(permisos.get('scopes') or []),
            'avisos': sorted({campo for app in avisos for campo in app.get('subscribed_fields') or []}),
        }

    def suscribir(self) -> None:
        self._pedir('POST', f'{self.pagina_id}/subscribed_apps', {'subscribed_fields': AVISOS_DE_META})
