"""Kooxi cotiza productos adicionales con las reglas del cotizador web (Issue #587, fase 4)."""
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from comercial.models import Producto, ProductoComponente
from comercial.services_extras import revisar_extras
from comunicacion import herramientas_agente as h
from comunicacion import services_agente


def _extra(nombre, precio='100', **campos):
    return Producto.objects.create(**{
        'nombre': nombre, 'precio_venta_fijo': Decimal(precio), 'visible_cotizador': True,
        'cotizador_evento': True, 'grupo_cotizador': 'BEBIDAS', **campos})


class ExtrasTest(TestCase):
    def setUp(self):
        cache.clear()
        _extra('Renta', '3448.275862', rol_cotizador='BASE_EVENTO', visible_cotizador=False)
        self.paquete = _extra('Paquete Fiesta', '9000', es_paquete=True)
        self.silla = _extra('Silla Tiffany', '431.034483', grupo_cotizador='MOBILIARIO', grupo_exclusion='SILLAS',
                            cantidad_por_persona=True, factor_personas=10)
        self.silla2 = _extra('Silla Avant', '500', grupo_cotizador='MOBILIARIO', grupo_exclusion='SILLAS')
        self.refrescos = _extra('Refrescos', componente_barra='REFRESCOS')
        self.licor = _extra('Licores Nacionales', componente_barra='LICOR_NACIONAL')
        self.cocteles = _extra('Coctelería', requiere_licor=True)
        ProductoComponente.objects.create(producto_padre=self.paquete, producto_hijo=self.refrescos, cantidad=1)

    def _nombres(self, r):
        return [p['nombre'] for c in r['categorias'] for p in c['productos']]

    def _error(self, *productos, paquete=None):
        return revisar_extras('EVENTO', [p.id for p in productos], paquete and paquete.id)[1]

    def test_ofrece_lo_mismo_que_la_web(self):
        for paquete in (None, self.paquete.id):
            params = {'servicio': 'EVENTO', **({'paquete_id': paquete} if paquete else {})}
            web = self.client.get(reverse('api_productos_cotizador'), params).json()
            agente = h.ver_extras(servicio='EVENTO', paquete_id=paquete)
            self.assertCountEqual(self._nombres(agente), [p['nombre'] for g in web['grupos'] for p in g['productos']])
        self.assertNotIn('Refrescos', self._nombres(agente))
        self.assertEqual(agente['categorias'][0]['categoria'], 'Mobiliario')

    def test_no_ofrece_ni_cotiza_ocultos_sin_precio_o_de_otro_servicio(self):
        malos = [_extra('Oculto', visible_cotizador=False), _extra('Gratis', '0'),
                 _extra('Solo pasadía', cotizador_evento=False, cotizador_pasadia=True)]
        for p in [*malos, self.paquete]:
            self.assertNotIn(p.nombre, self._nombres(h.ver_extras(servicio='EVENTO')))
            self.assertIn('no está disponible', h.cotizar_estimado(
                servicio='EVENTO', personas=60, extras_ids=[p.id])['error'])
        self.assertIn('error', h.cotizar_estimado(servicio='EVENTO', personas=60, extras_ids=['x']))

    def test_no_revela_costos(self):
        self.silla.costo_unidad = Decimal('77.77')
        self.silla.save()
        salida, _ = h.ejecutar('ver_extras', {'servicio': 'EVENTO', 'personas': 60})
        self.assertNotIn('77.77', salida)
        self.assertNotIn('costo', salida)

    def test_total_igual_al_de_la_web_y_cantidad_por_personas(self):
        r = h.cotizar_estimado(servicio='EVENTO', personas=55, extras_ids=[self.silla.id, self.silla.id])
        self.assertEqual(r['total'], '$7,000.00')  # renta 4,000 + 6 bloques de 500
        web = self.client.get(reverse('api_total_cotizador'), {
            'servicio': 'EVENTO', 'personas': 55, 'extras': self.silla.id}).json()
        self.assertEqual(r['total'], web['total_formateado'])
        tarjeta = h.ver_extras(servicio='EVENTO', personas=55)['categorias'][0]['productos']
        silla = next(p for p in tarjeta if p['extra_id'] == self.silla.id)
        self.assertEqual((silla['precio'], silla['precio_para_su_grupo']),
                         ('$500.00 por cada 10 personas', '$3,000.00'))
        self.assertIn('Silla Avant', silla['regla'])

    def test_reglas_de_combinacion(self):
        self.assertIn('no se combinan', self._error(self.silla, self.silla2))
        self.assertIn('refrescos', self._error(self.licor))
        self.assertIn('licores', self._error(self.cocteles, self.refrescos))
        self.assertEqual(self._error(self.licor, self.cocteles, self.refrescos), '')
        # El paquete ya trae refrescos: cumple la regla y no se vuelve a cobrar.
        self.assertEqual(self._error(self.licor, paquete=self.paquete), '')
        self.assertIn('ya viene incluido', self._error(self.refrescos, paquete=self.paquete))

    def test_el_prompt_y_la_herramienta_estan_conectados(self):
        self.assertIn('ver_extras', services_agente.SYSTEM_PROMPT)
        self.assertIn('ver_extras', {t['name'] for t in h.HERRAMIENTAS})
