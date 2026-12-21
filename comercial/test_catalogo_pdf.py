"""PDF del catálogo por servicio (Issue #563, Fase 3)."""
import io
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.core.files.storage import InMemoryStorage, default_storage
from django.core.management import call_command
from django.test import TestCase, override_settings
from PIL import Image

from comercial import services_catalogo_pdf as pdf
from comercial.models import CatalogoPDF
from comercial.test_catalogo import HOST, _catalogo_base
from core_erp import documentos
from core_erp.programador import TAREAS

ALMACEN = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
PDF_FALSO = b'%PDF-1.7 falso'


@override_settings(STORAGES=ALMACEN, ALLOWED_HOSTS=[HOST, 'testserver'])
class PublicarCatalogoPDFTest(TestCase):
    def setUp(self):
        self.p = _catalogo_base()

    def test_genera_un_pdf_real_con_los_precios(self):
        r = pdf.publicar('EVENTO')
        self.assertEqual(r['estado'], 'generado')
        registro = CatalogoPDF.objects.get(servicio='EVENTO')
        self.assertTrue(registro.archivo.startswith('catalogo/QKT_Catalogo_Eventos_'))
        with default_storage.open(registro.archivo) as f:
            datos = f.read()
        self.assertTrue(datos.startswith(b'%PDF'))
        self.assertEqual(registro.tamano, len(datos))
        with documentos.CANDADO_PDFIUM:
            import pypdfium2
            documento = pypdfium2.PdfDocument(datos)
            texto = ''.join(documento[i].get_textpage().get_text_range() for i in range(len(documento)))
        for esperado in ('Renta de la Quinta', '$4,000.00', 'Paquete Tiffany', '$1,800.00', 'IVA incluido'):
            self.assertIn(esperado, texto)
        self.assertNotIn('Producto interno', texto)

    @mock.patch.object(pdf, 'render_catalogo_pdf', return_value=PDF_FALSO)
    def test_sin_cambios_no_vuelve_a_generar(self, render):
        pdf.publicar('PASADIA')
        self.assertEqual(pdf.publicar('PASADIA')['estado'], 'sin_cambios')
        self.assertEqual(render.call_count, 1)
        self.assertEqual(pdf.publicar('PASADIA', forzar=True)['estado'], 'generado')

    @mock.patch.object(pdf, 'render_catalogo_pdf', return_value=PDF_FALSO)
    def test_un_cambio_de_precio_publica_otro_archivo_y_borra_el_de_hace_dos(self, render):
        archivos = []
        for base in ('1551.7241', '1637.9310', '1724.1379'):
            self.p['tiffany'].precio_venta_fijo = Decimal(base)
            self.p['tiffany'].save()
            pdf.publicar('EVENTO')
            archivos.append(CatalogoPDF.objects.get(servicio='EVENTO').archivo)
        self.assertEqual(len(set(archivos)), 3)
        registro = CatalogoPDF.objects.get(servicio='EVENTO')
        self.assertEqual((registro.archivo, registro.anterior), (archivos[2], archivos[1]))
        self.assertFalse(default_storage.exists(archivos[0]))
        self.assertTrue(default_storage.exists(archivos[1]))

    @mock.patch.object(pdf, 'render_catalogo_pdf', return_value=PDF_FALSO)
    def test_comando_publica_los_dos_servicios(self, render):
        salida = io.StringIO()
        call_command('generar_catalogo_pdf', stdout=salida)
        self.assertEqual(set(CatalogoPDF.objects.values_list('servicio', flat=True)), {'EVENTO', 'PASADIA'})
        self.assertIn('generado', salida.getvalue())

    def test_el_programador_lo_corre_cada_15_minutos(self):
        tarea = next(t for t in TAREAS if t.nombre == 'generar_catalogo_pdf')
        self.assertEqual(tarea.comando, 'generar_catalogo_pdf')


class FetcherRestringidoTest(TestCase):
    """WeasyPrint solo lee las fotos registradas y las fuentes/logo de static/."""

    def setUp(self):
        self.fotos = pdf._Fotos()
        self.fetcher = pdf._fetcher(self.fotos)

    def test_rechaza_red_archivos_ajenos_y_fotos_no_registradas(self):
        for url in ('https://example.com/x.png', 'http://169.254.169.254/latest/meta-data/',
                    'file:///etc/passwd', f"{documentos.ruta_estatica('fonts')}/../../manage.py",
                    'qktimg:99', 'data:text/plain,hola'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.fetcher.fetch(url)

    def test_lee_fuentes_de_static(self):
        r = self.fetcher.fetch(f"{documentos.ruta_estatica('fonts')}/IBMPlexSans-300.woff")
        self.assertGreater(len(r.read()), 1000)

    def test_foto_registrada_se_lee_del_storage_como_jpeg(self):
        almacen = InMemoryStorage()
        datos = io.BytesIO()
        Image.new('RGB', (2400, 1200), (46, 125, 50)).save(datos, 'WEBP')
        almacen.save('productos/variantes/foto__w800.webp', io.BytesIO(datos.getvalue()))
        registro = mock.Mock(variantes={'800': 'productos/variantes/foto__w800.webp'})
        registro.imagen.storage = almacen
        clave = self.fotos(registro, 800)
        self.assertEqual(clave, 'qktimg:0')
        r = self.fetcher.fetch(clave)
        self.assertEqual(r.headers.get_content_type(), 'image/jpeg')
        with Image.open(io.BytesIO(r.read())) as imagen:
            self.assertEqual((imagen.format, imagen.width), ('JPEG', pdf.ANCHO_MAX_FOTO))


@override_settings(STORAGES=ALMACEN, ALLOWED_HOSTS=[HOST, 'testserver'])
class DescargaCatalogoTest(TestCase):
    def setUp(self):
        cache.clear()
        _catalogo_base()

    def _get(self, url, **kw):
        return self.client.get(url, HTTP_HOST=HOST, **kw)

    def test_sin_pdf_lleva_a_la_pagina_y_sin_boton(self):
        r = self._get('/catalogo/descargar/eventos/')
        self.assertRedirects(r, '/catalogo/eventos/', fetch_redirect_response=False)
        self.assertNotContains(self._get('/catalogo/eventos/'), 'Descargar PDF')

    @mock.patch.object(pdf, 'render_catalogo_pdf', return_value=PDF_FALSO)
    def test_con_pdf_redirige_a_la_ruta_guardada_aunque_manden_otra(self, render):
        pdf.publicar('EVENTO')
        archivo = CatalogoPDF.objects.get(servicio='EVENTO').archivo
        r = self._get('/catalogo/descargar/eventos/?next=https://malo.example/&url=//malo.example')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], default_storage.url(archivo))
        self.assertNotIn('malo', r['Location'])
        self.assertContains(self._get('/catalogo/eventos/'), 'href="/catalogo/descargar/eventos/"')

    def test_servicio_desconocido_y_solo_lectura(self):
        self.assertEqual(self._get('/catalogo/descargar/hospedaje/').status_code, 404)
        self.assertEqual(self.client.post('/catalogo/descargar/eventos/', HTTP_HOST=HOST).status_code, 405)

    @mock.patch.object(pdf, 'render_catalogo_pdf')
    def test_ninguna_peticion_web_genera_el_pdf(self, render):
        for url in ('/catalogo/eventos/', '/catalogo/pasadia/', '/catalogo/descargar/eventos/'):
            self._get(url)
        render.assert_not_called()
