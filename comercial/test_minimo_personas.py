"""Un producto con mínimo de personas cobra lo mismo en web, Kooxi y admin."""
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.urls import reverse

from comercial.models import ItemCotizacion
from comercial.services_catalogo import unidad
from comercial.services_lineas import ajustar_cantidades, cantidades_por_debajo
from comercial.test_conceptos_automaticos import POR_10, BaseConceptos, producto
from comunicacion import herramientas_agente as h


class MinimoPersonasTest(BaseConceptos):
    def setUp(self):
        self.taquiza = producto('Servicio de Taquiza y Botanas', '1500', minimo_personas=50,
                                grupo_cotizador='ALIMENTOS', origen='SUBCONTRATADO', **POR_10)

    def test_cantidad(self):
        self.assertEqual([self.taquiza.cantidad_para(n) for n in (None, 20, 50, 51, 80)], [5, 5, 5, 6, 8])
        self.assertEqual(self.mesas.cantidad_para(20), 2)
        self.taquiza.cantidad_por_persona = False
        self.assertEqual(self.taquiza.cantidad_para(20), 1)

    def test_web_y_kooxi_cobran_el_minimo_y_lo_dicen(self):
        for personas, total in ((20, '11500.00'), (50, '11500.00'), (80, '16000.00')):
            web = self.client.get(reverse('api_total_cotizador'), {
                'servicio': 'EVENTO', 'personas': personas, 'extras': self.taquiza.pk}).json()
            self.assertEqual(Decimal(web['total']), Decimal(total))
            chat = h.cotizar_estimado(servicio='EVENTO', personas=personas, extras_ids=[self.taquiza.pk])
            self.assertEqual(chat['total'], web['total_formateado'])
        self.assertEqual(unidad(self.taquiza, 'EVENTO'), 'por cada 10 personas (mínimo 50)')
        extra = next(p for c in h.ver_extras(servicio='EVENTO', personas=20)['categorias'] for p in c['productos']
                     if p['extra_id'] == self.taquiza.pk)
        self.assertEqual(extra['precio_para_su_grupo'], '$7,500.00')
        self.assertIn('mínimo por 50', extra['minimo'])

    def test_cotizacion_abierta_ajusta_cobro_y_texto(self):
        cot = self.cotizacion(num_personas=20)
        item = ItemCotizacion.objects.create(
            cotizacion=cot, producto=self.taquiza, cantidad=5, descripcion=self.taquiza.descripcion_para(20),
            precio_unitario=self.taquiza.sugerencia_precio())
        self.assertEqual(item.descripcion, 'Servicio de Taquiza y Botanas (20 Pax, mínimo 50)')
        for antes, ahora, cantidad, texto in ((20, 40, 5, '(40 Pax, mínimo 50)'), (40, 80, 8, '(80 Pax)')):
            cot.num_personas = ahora
            ajustar_cantidades(cot, antes, 6)
            item.refresh_from_db()
            self.assertEqual(item.cantidad, cantidad)
            self.assertTrue(item.descripcion.endswith(texto), item.descripcion)

    def test_cotizacion_hecha_antes_no_se_mueve_pero_avisa(self):
        cot = self.cotizacion(num_personas=20)
        ItemCotizacion.objects.create(cotizacion=cot, producto=self.taquiza, cantidad=2, descripcion='Taquiza',
                                      precio_unitario=self.taquiza.sugerencia_precio())
        cot.refresh_from_db()
        cot.save()
        self.assertEqual(cot.precio_final, Decimal('3000.00'))
        self.assertEqual(len(cantidades_por_debajo(cot)), 1)

    def test_migracion_solo_marca_la_taquiza(self):
        type(self.taquiza).objects.update(minimo_personas=None)
        import_module('comercial.migrations.0152_minimo_taquiza').taquiza(apps, None)
        self.taquiza.refresh_from_db()
        self.mesas.refresh_from_db()
        self.assertEqual((self.taquiza.minimo_personas, self.mesas.minimo_personas), (50, None))
