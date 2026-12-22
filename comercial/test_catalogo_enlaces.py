"""Enlaces al catálogo público (Issue #563, Fase 4): web, portal y Kooxi."""
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Cotizacion, ItemCotizacion, PortalCliente
from comercial.test_catalogo import HOST, _catalogo_base
from comunicacion.herramientas_agente import ver_opciones
from comunicacion.models import ConversacionWhatsApp
from comunicacion.services_guardia import revisar_filtro


@override_settings(ALLOWED_HOSTS=[HOST, 'testserver'])
class EnlacesCatalogoTest(TestCase):
    def setUp(self):
        cache.clear()
        _catalogo_base()

    def test_menu_y_pie_de_la_landing_y_del_catalogo_llevan_al_catalogo(self):
        for url in ('/', '/catalogo/pasadia/'):
            html = self.client.get(url, HTTP_HOST=HOST).content.decode()
            # Menú de escritorio, menú del celular y pie.
            self.assertEqual(html.count('href="/catalogo/eventos/">Catálogo</a>'), 3, url)

    def test_tarjetas_de_la_landing_llevan_al_catalogo_y_conservan_cotizar(self):
        html = self.client.get('/', HTTP_HOST=HOST).content.decode()
        cotizador = reverse('cotizador_publico')
        for tipo, slug, texto, corto in (('EVENTO', 'eventos', 'eventos', 'evento'),
                                         ('PASADIA', 'pasadia', 'pasadía', 'pasadía')):
            # La superficie de la tarjeta y su enlace visible.
            self.assertEqual(html.count(f'href="/catalogo/{slug}/" class="srv-'), 2, tipo)
            self.assertIn(f'class="srv-lnk">Ver catálogo de {texto} ', html)
            self.assertIn(f'href="{cotizador}?servicio={tipo}" class="srv-cot">Cotizar {corto}</a>', html)
        self.assertIn(f'href="{cotizador}?servicio=HOSPEDAJE" class="srv-card"', html)

    def _portal(self, tipo):
        cliente = Cliente.objects.create(nombre='Ana Pech', telefono='5555550001', email='ana@example.com')
        fecha = timezone.localdate() + timedelta(days=60)
        cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Prueba', tipo_servicio=tipo, fecha_evento=fecha,
            incluye_refrescos=False, fecha_salida=fecha + timedelta(days=1) if tipo == 'HOSPEDAJE' else None)
        ItemCotizacion.objects.create(cotizacion=cot, descripcion='Servicio', cantidad=1,
                                      precio_unitario=Decimal('1000.00'))
        portal = PortalCliente.objects.get(cotizacion=cot)
        return self.client.get(reverse('portal_evento', args=[portal.token]), HTTP_HOST=HOST, secure=True)

    def test_portal_ofrece_el_catalogo_de_su_servicio_sin_mandar_el_token(self):
        html = self._portal('PASADIA').content.decode()
        self.assertIn('href="/catalogo/pasadia/"', html)
        self.assertIn('Catálogo de Pasadía', html)
        enlace = html[html.index('href="/catalogo/pasadia/"'):][:200]
        self.assertIn('noreferrer', enlace)

    def test_portal_de_hospedaje_no_tiene_catalogo(self):
        self.assertNotIn('/catalogo/', self._portal('HOSPEDAJE').content.decode())

    def test_kooxi_trae_el_catalogo_y_el_filtro_lo_deja_pasar(self):
        conv = ConversacionWhatsApp.objects.create(telefono='529990000001')
        for servicio, slug in (('EVENTO', 'eventos'), ('PASADIA', 'pasadia')):
            catalogo = ver_opciones(servicio)['catalogo']
            self.assertEqual(catalogo, {
                'pagina': f'https://quintakooxtanil.com/catalogo/{slug}/',
                'pdf': f'https://quintakooxtanil.com/catalogo/descargar/{slug}/',
            })
            self.assertEqual(reverse('catalogo', args=[slug]), f'/catalogo/{slug}/')
            self.assertEqual(reverse('catalogo_descargar', args=[slug]), f'/catalogo/descargar/{slug}/')
            texto = f"Aquí está el catálogo: {catalogo['pagina']} y en PDF: {catalogo['pdf']}"
            self.assertEqual(revisar_filtro(conv, texto), '')
        self.assertNotIn('catalogo', ver_opciones('HOSPEDAJE'))
