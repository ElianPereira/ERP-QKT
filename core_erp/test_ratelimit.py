"""Pruebas del cache compartido y del rate limiting del admin."""

import time
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from core_erp import contadores
from core_erp.cloudflare_ips import es_ip_de_cloudflare
from core_erp.ratelimit import (
    _client_ip,
    limpiar_intentos_login,
    rate_limit,
    registrar_login_fallido,
)


class CacheCompartidoTest(TestCase):
    def tearDown(self):
        cache.clear()

    def test_backend_no_es_memoria_local(self):
        backend = settings.CACHES['default']['BACKEND']
        self.assertEqual(backend, 'django.core.cache.backends.db.DatabaseCache')
        self.assertNotIn('LocMemCache', backend)

    def test_valor_del_cache_se_guarda_en_base_de_datos(self):
        clave = 'test-cache-compartido'
        cache.set(clave, 'visible-entre-workers', timeout=60)

        tabla = connection.ops.quote_name(settings.CACHES['default']['LOCATION'])
        with connection.cursor() as cursor:
            cursor.execute(
                f'SELECT cache_key FROM {tabla} WHERE cache_key = %s',  # noqa: S608 -- tabla viene de settings.CACHES, no de entrada externa; valor va parametrizado
                [cache.make_key(clave)],
            )
            fila = cursor.fetchone()

        self.assertIsNotNone(fila)

    def test_rate_limit_respeta_limite_y_cambia_de_ventana(self):
        request = RequestFactory().get('/prueba-rate-limit/')
        inicio_ventana = int(time.time() // 60) * 60

        @rate_limit(key='prueba_ventana', limit=2, window=60)
        def vista(_request):
            return HttpResponse('ok')

        with patch('core_erp.ratelimit.time.time', return_value=inicio_ventana):
            self.assertEqual(vista(request).status_code, 200)
            self.assertEqual(vista(request).status_code, 200)
            self.assertEqual(vista(request).status_code, 429)

        with patch('core_erp.ratelimit.time.time', return_value=inicio_ventana + 60):
            self.assertEqual(vista(request).status_code, 200)

    def test_contar_no_extiende_el_ttl_al_incrementar(self):
        # Un incremento no alarga la vida del contador: vence a window*2 de
        # su creación aunque se siga sumando.
        from core_erp.ratelimit import _contar

        bucket = 'rl:test-ttl:0'
        ahora = int(time.time())
        with patch('core_erp.contadores.time.time', return_value=ahora):
            _contar(bucket, window=1)
            _contar(bucket, window=1)
            self.assertEqual(contadores.leer(bucket), 2)
        with patch('core_erp.contadores.time.time', return_value=ahora + 2):
            self.assertEqual(contadores.leer(bucket), 0)


@override_settings(
    ERP_ADMIN_LOGIN_VENTANA_SEGUNDOS=900,
    ERP_ADMIN_LOGIN_MAX_IP=3,
    ERP_ADMIN_LOGIN_MAX_USUARIO=4,
    ERP_RATELIMIT_PROXIES=1,
)
class AdminLoginRateLimitTest(TestCase):
    username = 'admin_issue_179'
    password = 'Segura-179!'

    def setUp(self):
        cache.clear()
        # Ventana fija durante toda la prueba: si el reloj cruza un corte de
        # ERP_ADMIN_LOGIN_VENTANA_SEGUNDOS (cada 15 min) a mitad del test, los contadores
        # vuelven a cero y el bloqueo esperado no llega (pasó en CI a las 22:45).
        bucket_fijo = patch('core_erp.ratelimit._bucket',
                            side_effect=lambda key, ident, window: f'rl:{key}:{ident}:prueba')
        bucket_fijo.start()
        self.addCleanup(bucket_fijo.stop)
        self.usuario = get_user_model().objects.create_superuser(
            username=self.username,
            email='admin179@example.test',
            password=self.password,
        )
        self.url = reverse('admin:login')

    def tearDown(self):
        cache.clear()

    def _post(self, password='incorrecta', ip='192.0.2.10', username=None, **extra):
        return self.client.post(
            self.url,
            {'username': username or self.username, 'password': password},
            REMOTE_ADDR=ip,
            **extra,
        )

    def test_bloquea_por_ip_incluso_con_credenciales_correctas(self):
        for _ in range(settings.ERP_ADMIN_LOGIN_MAX_IP):
            self.assertEqual(self._post().status_code, 200)

        response = self._post(password=self.password)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers['Retry-After'], str(settings.ERP_ADMIN_LOGIN_VENTANA_SEGUNDOS))

        response_get = self.client.get(self.url, REMOTE_ADDR='192.0.2.10')
        self.assertEqual(response_get.status_code, 429)

    def test_bloquea_usuario_con_fallos_desde_ips_distintas(self):
        for numero in range(settings.ERP_ADMIN_LOGIN_MAX_USUARIO):
            response = self._post(ip=f'192.0.2.{numero + 20}')
            self.assertEqual(response.status_code, 200)

        response = self._post(password=self.password, ip='192.0.2.99')
        self.assertEqual(response.status_code, 429)

    def test_login_correcto_limpia_solo_el_contador_de_usuario(self):
        # Cada fallo desde una IP distinta para no tocar el límite por IP;
        # lo que se prueba es que el propio usuario recupera su cupo tras
        # autenticar correctamente.
        for numero in range(3):
            self.assertEqual(self._post(ip=f'192.0.2.{60 + numero}').status_code, 200)

        self.assertEqual(
            self._post(password=self.password, ip='192.0.2.63').status_code, 302
        )
        self.client.get(reverse('logout'))

        # Si el login correcto no hubiera limpiado el contador del usuario,
        # este segundo bloque ya arrastraría los 3 fallos previos y el
        # intento final quedaría bloqueado en vez de autenticar.
        for numero in range(3):
            self.assertEqual(self._post(ip=f'192.0.2.{70 + numero}').status_code, 200)
        self.assertEqual(
            self._post(password=self.password, ip='192.0.2.73').status_code, 302
        )

    def test_login_correcto_no_limpia_el_contador_de_ip(self):
        ip = '192.0.2.80'
        # Password spraying: 2 fallos contra usuarios distintos desde la
        # misma IP (el límite por IP es 3).
        self.assertEqual(self._post(ip=ip, username='otro_admin').status_code, 200)
        self.assertEqual(self._post(ip=ip).status_code, 200)

        # Login correcto de la cuenta real, misma IP.
        self.assertEqual(self._post(password=self.password, ip=ip).status_code, 302)
        self.client.get(reverse('logout'))

        # El contador de IP debe seguir en 2, no en 0: un tercer fallo lo deja
        # en el límite y el siguiente intento —aunque traiga la contraseña
        # correcta— debe bloquearse. Si el login correcto hubiera limpiado
        # bucket_ip, este último intento pasaría con 302.
        self.assertEqual(self._post(ip=ip).status_code, 200)
        response = self._post(password=self.password, ip=ip)
        self.assertEqual(response.status_code, 429)

    def test_ip_distinta_no_hereda_el_bloqueo(self):
        for _ in range(settings.ERP_ADMIN_LOGIN_MAX_IP):
            self.assertEqual(self._post(ip='192.0.2.30').status_code, 200)

        response = self._post(password=self.password, ip='192.0.2.31')
        self.assertEqual(response.status_code, 302)

    def test_login_normal_conserva_formulario_y_sesion(self):
        response_get = self.client.get(self.url, REMOTE_ADDR='192.0.2.40')
        self.assertEqual(response_get.status_code, 200)
        self.assertContains(response_get, 'name="username"')

        response_post = self._post(password=self.password, ip='192.0.2.40')
        self.assertEqual(response_post.status_code, 302)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.usuario.pk)

    def test_x_forwarded_for_no_permite_rotar_la_ip(self):
        ip_proxy = '198.51.100.70'
        for numero in range(settings.ERP_ADMIN_LOGIN_MAX_IP):
            response = self._post(
                ip='10.0.0.1',
                HTTP_X_FORWARDED_FOR=f'203.0.113.{numero}, {ip_proxy}',
            )
            self.assertEqual(response.status_code, 200)

        response = self._post(
            password=self.password,
            ip='10.0.0.1',
            HTTP_X_FORWARDED_FOR=f'203.0.113.99, {ip_proxy}',
        )
        self.assertEqual(response.status_code, 429)

    def test_senales_sin_request_no_lanzan(self):
        request = RequestFactory().post('/admin/login/', REMOTE_ADDR='192.0.2.50')
        registrar_login_fallido(None, None)
        registrar_login_fallido(request, None)
        limpiar_intentos_login(request, None)
        limpiar_intentos_login(None, None)

        self.assertFalse(self.client.login(username='inexistente', password='incorrecta'))
        self.client.force_login(self.usuario)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.usuario.pk)

    def test_log_no_incluye_password_ni_credenciales_completas(self):
        with self.assertLogs('core_erp.ratelimit', level='WARNING') as logs:
            self._post(password='secreto-que-no-debe-aparecer')

        salida = '\n'.join(logs.output)
        self.assertIn(self.username, salida)
        self.assertIn('192.0.2.10', salida)
        self.assertNotIn('secreto-que-no-debe-aparecer', salida)
        self.assertNotIn("'password'", salida)

    def test_buckets_de_usuario_no_guardan_username_en_claro(self):
        self._post()
        tabla = connection.ops.quote_name(settings.CACHES['default']['LOCATION'])
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT cache_key FROM {tabla}')  # noqa: S608 -- tabla viene de settings.CACHES, no de entrada externa
            claves = [fila[0] for fila in cursor.fetchall()]
        self.assertFalse(any(self.username in clave_cache for clave_cache in claves))


@override_settings(ERP_RATELIMIT_PROXIES=1, ERP_IP_CLOUDFLARE=True)
class IpRealDetrasDeCloudflareTest(TestCase):
    """_client_ip lee CF-Connecting-IP solo si el par es de Cloudflare."""

    def setUp(self):
        self.rf = RequestFactory()

    def _ip(self, xff=None, cf=None, remote='100.64.0.2'):
        extra = {'REMOTE_ADDR': remote}
        if xff is not None:
            extra['HTTP_X_FORWARDED_FOR'] = xff
        if cf is not None:
            extra['HTTP_CF_CONNECTING_IP'] = cf
        return _client_ip(self.rf.get('/', **extra))

    def test_detras_de_cloudflare_usa_cf_connecting_ip(self):
        self.assertEqual(
            self._ip('160.79.106.151, 162.158.175.163', cf='160.79.106.151'),
            '160.79.106.151',
        )

    def test_par_cloudflare_ipv6(self):
        self.assertEqual(
            self._ip('2a06:98c0:3600::103', cf='160.79.106.151'), '160.79.106.151'
        )

    def test_cliente_ipv6_se_normaliza(self):
        self.assertEqual(
            self._ip('162.158.175.163', cf=' 2001:DB8::1 '), '2001:db8::1'
        )

    def test_par_fuera_de_cloudflare_ignora_la_cabecera(self):
        self.assertEqual(self._ip('203.0.113.9', cf='1.2.3.4'), '203.0.113.9')

    def test_xff_falsificado_por_el_cliente_no_engana(self):
        self.assertEqual(
            self._ip('162.158.1.1, 203.0.113.9', cf='1.2.3.4'), '203.0.113.9'
        )

    def test_cabecera_ausente_o_invalida_cae_al_par(self):
        for cf in (None, '', 'basura', '1.2.3.4, 5.6.7.8', '999.1.1.1'):
            with self.subTest(cf=cf):
                self.assertEqual(self._ip('162.158.175.163', cf=cf), '162.158.175.163')

    @override_settings(ERP_IP_CLOUDFLARE=False)
    def test_variable_apagada_usa_el_par(self):
        self.assertEqual(
            self._ip('162.158.175.163', cf='160.79.106.151'), '162.158.175.163'
        )

    def test_sin_xff_usa_remote_addr(self):
        self.assertEqual(self._ip(remote='198.51.100.7'), '198.51.100.7')
        self.assertEqual(self._ip(remote='198.51.100.7', cf='1.2.3.4'), '198.51.100.7')

    def test_cubetas_independientes_tras_el_mismo_nodo(self):
        cache.clear()
        self.addCleanup(cache.clear)
        fijo = patch('core_erp.ratelimit._bucket',
                     side_effect=lambda key, ident, window: f'rl:{key}:{ident}:prueba')
        fijo.start()
        self.addCleanup(fijo.stop)

        @rate_limit(key='cf_test', limit=2, window=60)
        def vista(request):
            return HttpResponse('ok')

        def pedir(cf):
            return vista(self.rf.get(
                '/', HTTP_X_FORWARDED_FOR='162.158.175.163', HTTP_CF_CONNECTING_IP=cf,
                REMOTE_ADDR='100.64.0.2',
            )).status_code

        self.assertEqual([pedir('198.51.100.1') for _ in range(3)], [200, 200, 429])
        self.assertEqual(pedir('198.51.100.2'), 200)


class EsIpDeCloudflareTest(TestCase):
    def test_dentro_de_rangos(self):
        for ip in ('162.158.175.163', '104.21.28.254', '172.67.171.51',
                   '2a06:98c0:3600::103', '2606:4700::1'):
            with self.subTest(ip=ip):
                self.assertTrue(es_ip_de_cloudflare(ip))

    def test_fuera_de_rangos(self):
        for ip in ('160.79.106.151', '203.0.113.9', '2001:db8::1', '100.64.0.2'):
            with self.subTest(ip=ip):
                self.assertFalse(es_ip_de_cloudflare(ip))

    def test_invalidas(self):
        for ip in ('', 'basura', '1.2.3.4, 5.6.7.8', None):
            with self.subTest(ip=ip):
                self.assertFalse(es_ip_de_cloudflare(ip))


class ContadoresSinCullTest(TestCase):
    """Issue #543, PR 1: contadores y candados fuera de la caché de Django."""

    def test_incrementar_es_una_sola_sentencia(self):
        contadores.incrementar('rl:una:1', 60)
        with self.assertNumQueries(1):
            self.assertEqual(contadores.incrementar('rl:una:1', 60), 2)

    def test_con_tope_no_cuenta_lo_ya_rechazado(self):
        for esperado in (1, 2, 3):
            self.assertEqual(contadores.incrementar('rl:tope:1', 60, tope=2), esperado)
        # Ya rebasó: devuelve tope+1 sin escribir.
        self.assertEqual(contadores.incrementar('rl:tope:1', 60, tope=2), 3)
        self.assertEqual(contadores.leer('rl:tope:1'), 3)

    def test_vencido_vuelve_a_empezar(self):
        ahora = int(time.time())
        with patch('core_erp.contadores.time.time', return_value=ahora):
            contadores.incrementar('rl:vence:1', 10)
            contadores.incrementar('rl:vence:1', 10)
        with patch('core_erp.contadores.time.time', return_value=ahora + 11):
            self.assertEqual(contadores.incrementar('rl:vence:1', 10), 1)

    def test_candado_equivale_a_cache_add(self):
        self.assertTrue(contadores.tomar_candado('candado:x', 30))
        self.assertFalse(contadores.tomar_candado('candado:x', 30))
        self.assertFalse(contadores.tomar_candado('candado:x', 30))
        contadores.soltar_candado('candado:x')
        self.assertTrue(contadores.tomar_candado('candado:x', 30))

    def test_candado_vencido_se_puede_tomar(self):
        ahora = int(time.time())
        with patch('core_erp.contadores.time.time', return_value=ahora):
            self.assertTrue(contadores.tomar_candado('candado:v', 5))
        with patch('core_erp.contadores.time.time', return_value=ahora + 6):
            self.assertTrue(contadores.tomar_candado('candado:v', 5))

    def test_purgar_solo_borra_lo_vencido(self):
        ahora = int(time.time())
        with patch('core_erp.contadores.time.time', return_value=ahora - 100):
            contadores.incrementar('rl:viejo:1', 10)
        contadores.incrementar('rl:vivo:1', 60)
        self.assertEqual(contadores.purgar(), 1)
        self.assertEqual(contadores.leer('rl:vivo:1'), 1)

    def test_saturar_con_mas_de_20000_claves_no_suelta_el_candado(self):
        """El caso de la Fase 0: ~18,000 IPs borraban el candado de Openpay."""
        candado = 'pago_openpay_en_curso:999'
        # Vigencia larga: el relleno tarda más de un minuto en Postgres y aquí
        # se prueba el volumen, no el vencimiento.
        self.assertTrue(contadores.tomar_candado(candado, 3600))

        # La caché de Django rebasa MAX_ENTRIES y hace cull...
        for inicio in range(0, 21000, 1000):
            cache.set_many({f'relleno:{i}': 1 for i in range(inicio, inicio + 1000)}, 60)
        # ...y el rate limit recibe más de 20,000 IPs distintas.
        @rate_limit(key='saturacion', limit=5, window=60)
        def vista(_request):
            return HttpResponse('ok')

        factory = RequestFactory()
        for i in range(20500):
            vista(factory.get('/', REMOTE_ADDR=f'10.{i // 65536}.{(i // 256) % 256}.{i % 256}'))

        self.assertFalse(contadores.tomar_candado(candado, 3600))
        self.assertEqual(contadores.leer(candado), 2)
