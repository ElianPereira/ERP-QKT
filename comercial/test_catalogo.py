"""Catálogo público por servicio (Issue #563, Fase 2)."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings

from comercial.models import Producto
from comercial.reglas_eventos import DESCRIPCION_NIVEL_PASADIA
from comercial.services_catalogo import armar_catalogo, precio_publico
from comunicacion.models import Pendiente
from core_erp.test_utils import login_superuser_con_totp

HOST = 'quintakooxtanil.com'


def _producto(nombre, base, **campos):
    datos = {'visible_cotizador': True}
    datos.update(campos)
    return Producto.objects.create(nombre=nombre, precio_venta_fijo=Decimal(base), **datos)


def _catalogo_base():
    """Catálogo mínimo: una base de cada servicio y extras de los dos.
    Las migraciones siembran productos de ejemplo: se parte de cero."""
    Producto.objects.all().delete()
    return {
        'renta': _producto('Renta de la Quinta', '3448.2759', rol_cotizador='BASE_EVENTO', cotizador_evento=True),
        'hora': _producto('Hora extra', '474.1379', rol_cotizador='HORA_EXTRA', cotizador_evento=True),
        'basico': _producto('Pasadía Básico', '1293.1034', rol_cotizador='BASE_PASADIA_BASICO'),
        'premium': _producto('Pasadía Premium', '2155.1724', rol_cotizador='BASE_PASADIA_PREMIUM'),
        'persona': _producto('Persona extra', '86.2069', rol_cotizador='PERSONA_EXTRA_PASADIA'),
        'tiffany': _producto('Paquete Tiffany', '1551.7241', cotizador_evento=True, grupo_cotizador='MOBILIARIO',
                             cantidad_por_persona=True, factor_personas=10, descripcion_corta='Mesa con sillas Tiffany'),
        'cerveza': _producto('Cerveza nacional', '560.3448', cotizador_evento=True, grupo_cotizador='BEBIDAS',
                             cantidad_por_persona=True, factor_personas=10),
        'brincolin': _producto('Brincolín', '431.0345', cotizador_evento=True, grupo_cotizador='MOBILIARIO'),
        'habitacion_dia': _producto('Uso de día de una habitación', '431.0259', cotizador_pasadia=True,
                                    grupo_cotizador='EXTRAS'),
        'oculto': _producto('Producto interno', '100', cotizador_evento=True, visible_cotizador=False),
        'hospedaje': _producto('Habitación Ka\'an', '829.88', cotizador_hospedaje=True,
                               rol_cotizador='HABITACION_HOSPEDAJE'),
    }


@override_settings(ALLOWED_HOSTS=[HOST, 'testserver'])
class ArmarCatalogoTest(TestCase):
    def setUp(self):
        self.p = _catalogo_base()

    def test_precio_publico_es_el_del_cotizador_con_iva(self):
        self.assertEqual(precio_publico(self.p['tiffany']), Decimal('1800.00'))

    def test_evento_trae_base_y_solo_productos_de_evento(self):
        cat = armar_catalogo('EVENTO', avisar=False)
        base = cat['pasos'][0]
        self.assertEqual(base['tipo'], 'base')
        self.assertEqual(base['base']['precio'], Decimal('4000.00'))
        self.assertEqual(base['base']['adicional']['precio'], Decimal('550.00'))
        nombres = [p['nombre'] for paso in cat['pasos'][1:] for p in paso['productos']]
        self.assertEqual(nombres, ['Brincolín', 'Paquete Tiffany', 'Cerveza nacional'])
        self.assertEqual([p['titulo'] for p in cat['pasos']], ['La base', 'Mobiliario', 'Bebidas'])
        self.assertEqual([p['numero'] for p in cat['pasos']], ['01', '02', '03'])

    def test_unidad_por_bloque_de_personas_o_por_evento(self):
        cat = armar_catalogo('EVENTO', avisar=False)
        mobiliario = {p['nombre']: p['unidad'] for p in cat['pasos'][1]['productos']}
        self.assertEqual(mobiliario, {'Brincolín': 'por evento', 'Paquete Tiffany': 'por cada 10 personas'})

    def test_pasadia_trae_niveles_persona_extra_y_sus_extras(self):
        cat = armar_catalogo('PASADIA', avisar=False)
        niveles = cat['pasos'][0]
        self.assertEqual([n['nivel'] for n in niveles['niveles']], ['Básico', 'Premium'])
        self.assertEqual([n['precio'] for n in niveles['niveles']], [Decimal('1500.00'), Decimal('2500.00')])
        self.assertEqual(niveles['niveles'][1]['incluye'], DESCRIPCION_NIVEL_PASADIA['PREMIUM'])
        self.assertEqual(niveles['persona_extra']['precio'], Decimal('100.00'))
        extras = [p['nombre'] for p in cat['pasos'][1]['productos']]
        self.assertEqual(extras, ['Uso de día de una habitación'])

    def test_sin_premium_solo_ofrece_basico(self):
        self.p['premium'].delete()
        niveles = armar_catalogo('PASADIA', avisar=False)['pasos'][0]['niveles']
        self.assertEqual([n['nivel'] for n in niveles], ['Básico'])

    def test_producto_sin_precio_no_sale_y_avisa_una_vez(self):
        sin_precio = _producto('Mesero', '0', cotizador_evento=True, grupo_cotizador='SERVICIOS')
        cat = armar_catalogo('EVENTO')
        armar_catalogo('EVENTO')
        nombres = [p['nombre'] for paso in cat['pasos'][1:] for p in paso['productos']]
        self.assertNotIn('Mesero', nombres)
        self.assertEqual(cat['omitidos'], [{'nombre': 'Mesero', 'motivo': 'Sin precio capturado'}])
        pendientes = Pendiente.objects.filter(clave_idempotencia=f'catalogo_sin_precio:{sin_precio.pk}')
        self.assertEqual(pendientes.count(), 1)
        self.assertEqual(pendientes.first().rol, 'DIRECCION')

    def test_paquete_cerrado_con_lo_que_se_cobra_aparte(self):
        from comercial.models import ProductoComponente
        paquete = _producto('Paquete Fiesta', '862.0690', es_paquete=True, cotizador_evento=True,
                            cantidad_por_persona=True, factor_personas=10)
        ProductoComponente.objects.create(producto_padre=paquete, producto_hijo=self.p['renta'],
                                          cantidad=1, fijo_por_evento=True)
        paso = armar_catalogo('EVENTO', avisar=False)['pasos'][1]
        self.assertEqual(paso['tipo'], 'paquetes')
        tarjeta = paso['productos'][0]
        self.assertEqual(tarjeta['precio'], Decimal('1000.00'))
        self.assertEqual(tarjeta['aparte'], [{'nombre': 'Renta de la Quinta', 'precio': Decimal('4000.00')}])

    def test_sin_productos_no_truena(self):
        Producto.objects.all().delete()
        self.assertEqual(armar_catalogo('PASADIA', avisar=False)['pasos'], [])

    def test_hospedaje_no_tiene_catalogo(self):
        with self.assertRaises(ValueError):
            armar_catalogo('HOSPEDAJE')


@override_settings(ALLOWED_HOSTS=[HOST, 'testserver'])
class PaginaCatalogoTest(TestCase):
    def setUp(self):
        cache.clear()
        _catalogo_base()

    def _get(self, url, **kw):
        return self.client.get(url, HTTP_HOST=HOST, **kw)

    def test_eventos_muestra_precios_con_iva_y_no_lo_ajeno(self):
        r = self._get('/catalogo/eventos/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for texto in ('Renta de la Quinta', '$4,000.00', 'Hora adicional: $550.00', 'Paquete Tiffany',
                      '$1,800.00', 'por cada 10 personas', 'IVA incluido',
                      '/cotizar/?servicio=EVENTO', 'qkt_publico.css', 'catalogo.css'):
            self.assertIn(texto, html)
        for ajeno in ('Producto interno', 'Uso de día de una habitación', "Ka&#x27;an", 'Pasadía Básico'):
            self.assertNotIn(ajeno, html)
        self.assertIn('aria-current="page">Eventos', html)
        self.assertIn('<link rel="canonical" href="https://quintakooxtanil.com/catalogo/eventos/">', html)

    def test_pasadia_muestra_niveles(self):
        html = self._get('/catalogo/pasadia/').content.decode()
        self.assertIn('Premium', html)
        self.assertIn('$2,500.00', html)
        self.assertIn('carrito de bolis con 25 piezas', html)
        self.assertIn('/cotizar/?servicio=PASADIA', html)
        self.assertNotIn('Renta de la Quinta', html)

    def test_servicio_desconocido_o_hospedaje_da_404(self):
        self.assertEqual(self._get('/catalogo/hospedaje/').status_code, 404)
        self.assertEqual(self._get('/catalogo/x/').status_code, 404)

    def test_indice_lleva_a_eventos(self):
        r = self._get('/catalogo/')
        self.assertRedirects(r, '/catalogo/eventos/', fetch_redirect_response=False)

    def test_solo_lectura(self):
        self.assertEqual(self.client.post('/catalogo/eventos/', HTTP_HOST=HOST).status_code, 405)

    def test_cacheable_sin_cookies_y_con_csp(self):
        r = self._get('/catalogo/eventos/')
        self.assertIn('s-maxage=300', r['Cache-Control'])
        self.assertIn('public', r['Cache-Control'])
        self.assertFalse(r.cookies)
        self.assertNotIn('csrfmiddlewaretoken', r.content.decode())
        self.assertIn('Content-Security-Policy', r)

    def test_query_string_no_se_refleja(self):
        r = self._get('/catalogo/eventos/?q=<script>alert(1)</script>')
        self.assertNotIn('alert(1)', r.content.decode())

    def test_texto_del_producto_se_escapa(self):
        _producto('<script>alert("x")</script>', '100', cotizador_evento=True, grupo_cotizador='EXTRAS')
        html = self._get('/catalogo/eventos/').content.decode()
        self.assertNotIn('<script>alert("x")', html)
        self.assertIn('&lt;script&gt;', html)

    def test_sitemap_incluye_los_dos_catalogos(self):
        cuerpo = self._get('/sitemap.xml').content.decode()
        self.assertIn('https://quintakooxtanil.com/catalogo/eventos/', cuerpo)
        self.assertIn('https://quintakooxtanil.com/catalogo/pasadia/', cuerpo)

    def test_la_descripcion_larga_se_ve_en_catalogo_cotizador_y_kooxi(self):
        from comunicacion.herramientas_agente import ver_extras
        Producto.objects.filter(nombre='Paquete Tiffany').update(descripcion='10 sillas <b>Tiffany</b>\n1 mesa')
        html = self.client.get('/catalogo/eventos/', HTTP_HOST=HOST).content.decode()
        self.assertIn('Qué incluye', html)
        self.assertIn('10 sillas &lt;b&gt;Tiffany', html)
        grupos = self.client.get('/api/cotizador/productos/?servicio=EVENTO', HTTP_HOST=HOST).json()['grupos']
        por_nombre = {p['nombre']: p for g in grupos for p in g['productos']}
        self.assertIn('1 mesa', por_nombre['Paquete Tiffany']['detalle'])
        self.assertEqual(por_nombre['Brincolín']['detalle'], '')
        extras = {p['nombre']: p for c in ver_extras(servicio='EVENTO')['categorias'] for p in c['productos']}
        self.assertIn('1 mesa', extras['Paquete Tiffany']['incluye'])
        self.assertNotIn('incluye', extras['Brincolín'])

    def test_cotizador_usa_la_misma_descripcion_de_niveles(self):
        html = self._get('/cotizar/').content.decode()
        self.assertIn('id="niveles-pasadia-json"', html)
        self.assertIn('carrito de bolis con 25 piezas', html)


@override_settings(ALLOWED_HOSTS=[HOST, 'testserver'])
class VistaPreviaCatalogoTest(TestCase):
    def setUp(self):
        _catalogo_base()
        self.sin_precio = _producto('Mesero', '0', cotizador_evento=True, grupo_cotizador='SERVICIOS')

    def test_anonimo_no_entra(self):
        r = self.client.get('/admin/comercial/catalogo/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/admin/login/', r['Location'])

    def test_direccion_ve_lo_que_no_se_publica_sin_abrir_pendientes(self):
        usuario = User.objects.create_superuser('dir', 'd@x.mx', 'clave-segura-123')
        login_superuser_con_totp(self.client, usuario)
        r = self.client.get('/admin/comercial/catalogo/?servicio=pasadia')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Vista previa del catálogo', html)
        self.assertIn('Premium', html)
        self.assertIn('noindex', html)
        self.assertIn('no-store', r['Cache-Control'])
        r = self.client.get('/admin/comercial/catalogo/')
        self.assertIn('Mesero — Sin precio capturado', r.content.decode())
        self.assertFalse(Pendiente.objects.filter(clave_idempotencia__startswith='catalogo_sin_precio').exists())
