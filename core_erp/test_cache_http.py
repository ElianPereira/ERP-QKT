"""Caché HTTP de las páginas públicas (Issue #543, PR 2).

Cada ruta pública de la lista blanca sale `public` y sin nada del visitante
(ni cookie ni `Vary: Cookie`); las privadas salen `private, no-store`.
"""
from datetime import date

from django.core.cache import cache
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings

from comercial.models import PreguntaFrecuente
from comercial.services_landing import CLAVE as CLAVE_LANDING
from core_erp.middleware import CACHE_PUBLICA, CacheHttpMiddleware
from legal.models import DocumentoLegal, TipoDocumento

PUBLICAS = {
    '/': 's-maxage=300',
    '/cotizar/': 's-maxage=300',
    '/aviso-de-privacidad/': 's-maxage=300',
    '/api/cotizador/productos/?servicio=EVENTO': 's-maxage=300',
    '/api/cotizador/habitaciones/': 's-maxage=300',
    '/api/cotizador/paquetes-evento/': 's-maxage=300',
    '/api/fechas-ocupadas/': 's-maxage=60',
}

PRIVADAS = (
    '/mi-evento/',
    '/mi-evento/token-inexistente/',
    '/admin/login/',
    '/cotizar/gracias/',
    '/api/cotizador/csrf/',
)


@override_settings(ALLOWED_HOSTS=['quintakooxtanil.com'])
class CabecerasPorRutaTest(TestCase):

    def setUp(self):
        cache.clear()
        DocumentoLegal.objects.create(
            tipo=TipoDocumento.AVISO_PRIVACIDAD, version='1.0', titulo='Aviso',
            contenido_md='Aviso de prueba', vigente_desde=date.today(), vigente=True,
        )
        self.client = Client(HTTP_HOST='quintakooxtanil.com')

    def test_publicas_se_pueden_cachear_y_no_llevan_nada_del_visitante(self):
        for ruta, borde in PUBLICAS.items():
            with self.subTest(ruta=ruta):
                r = self.client.get(ruta, secure=True)
                self.assertEqual(r.status_code, 200)
                cc = r.get('Cache-Control', '')
                self.assertIn('public', cc)
                self.assertIn('max-age=60', cc)
                self.assertIn(borde, cc)
                self.assertNotIn('cookie', r.get('Vary', '').lower())
                self.assertFalse(r.cookies)

    def test_privadas_llevan_private_no_store(self):
        for ruta in PRIVADAS:
            with self.subTest(ruta=ruta):
                cc = self.client.get(ruta, secure=True).get('Cache-Control', '')
                self.assertIn('private', cc)
                self.assertIn('no-store', cc)
                self.assertNotIn('public', cc)

    def test_envio_del_cotizador_y_webhooks_no_se_cachean(self):
        for ruta in ('/cotizar/enviar/', '/pagos/openpay/webhook/', '/api/whatsapp/webhook/'):
            with self.subTest(ruta=ruta):
                cc = self.client.post(ruta, '{}', content_type='application/json', secure=True).get('Cache-Control', '')
                self.assertIn('no-store', cc)

    def test_post_a_ruta_publica_no_se_marca_publica(self):
        r = self.client.post('/api/fechas-ocupadas/', secure=True)
        self.assertNotIn('public', r.get('Cache-Control', ''))

    def test_lista_blanca_no_incluye_rutas_con_datos_de_un_cliente(self):
        for ruta in CACHE_PUBLICA:
            self.assertFalse(ruta.startswith(('/mi-evento', '/admin', '/cotizar/enviar', '/cotizar/gracias')))


class SalvaguardaTest(TestCase):
    """Si una ruta pública empieza a poner cookies, deja de cachearse sola."""

    def _respuesta(self, vista):
        request = RequestFactory().get('/')
        return CacheHttpMiddleware(vista)(request)

    def test_con_cookie_no_se_marca_publica(self):
        def vista(request):
            r = HttpResponse('x')
            r.set_cookie('csrftoken', 'abc')
            return r
        self.assertNotIn('public', self._respuesta(vista).get('Cache-Control', ''))

    def test_con_vary_cookie_no_se_marca_publica(self):
        def vista(request):
            r = HttpResponse('x')
            r['Vary'] = 'Cookie'
            return r
        self.assertNotIn('public', self._respuesta(vista).get('Cache-Control', ''))

    def test_respeta_el_cache_control_de_la_vista(self):
        def vista(request):
            r = HttpResponse('x')
            r['Cache-Control'] = 'no-cache'
            return r
        self.assertEqual(self._respuesta(vista)['Cache-Control'], 'no-cache')

    def test_error_no_se_marca_publica(self):
        self.assertNotIn('Cache-Control', self._respuesta(lambda request: HttpResponse('x', status=500)))


@override_settings(ALLOWED_HOSTS=['quintakooxtanil.com'])
class LandingEnCacheTest(TestCase):

    def setUp(self):
        cache.clear()
        self.client = Client(HTTP_HOST='quintakooxtanil.com')

    def test_segunda_visita_no_consulta_el_contenido(self):
        self.client.get('/', secure=True)
        self.assertIsNotNone(cache.get(CLAVE_LANDING))
        with self.assertNumQueries(1):  # solo la lectura de la caché
            self.client.get('/', secure=True)

    def test_guardar_o_borrar_contenido_invalida_la_cache(self):
        self.client.get('/', secure=True)
        pregunta = PreguntaFrecuente.objects.create(pregunta='¿Hay alberca?', respuesta='Sí.', activo=True)
        self.assertIsNone(cache.get(CLAVE_LANDING))
        self.assertContains(self.client.get('/', secure=True), '¿Hay alberca?')
        pregunta.delete()
        self.assertIsNone(cache.get(CLAVE_LANDING))
        self.assertNotContains(self.client.get('/', secure=True), '¿Hay alberca?')
