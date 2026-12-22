"""Imágenes públicas: validación, limpieza de metadatos y versiones ligeras (Issue #563, Fase 1)."""
import io

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from comercial import services_imagenes
from comercial.models import EspacioLanding, ImagenLanding, Producto
from core_erp import imagenes

ALMACEN = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


def _imagen(ancho=1200, alto=900, formato='JPEG', exif=None, nombre=None):
    im = Image.new('RGB', (ancho, alto), (46, 125, 50))
    datos = io.BytesIO()
    extra = {'exif': exif} if exif is not None else {}
    im.save(datos, formato, **extra)
    ext = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp', 'GIF': 'gif'}[formato]
    return SimpleUploadedFile(nombre or f'foto.{ext}', datos.getvalue(), content_type=f'image/{ext}')


def _exif_con_gps(orientacion=1):
    exif = Image.Exif()
    exif[0x0112] = orientacion
    exif[0x010F] = 'Apple'
    exif.get_ifd(0x8825)[2] = (20.0, 55.0, 0.0)  # latitud
    return exif.tobytes()


class ValidacionTest(TestCase):
    def test_acepta_jpeg_png_y_webp(self):
        for formato in ('JPEG', 'PNG', 'WEBP'):
            imagenes.validar_imagen_publica(_imagen(formato=formato))

    def test_rechaza_gif_y_svg(self):
        with self.assertRaises(ValidationError):
            imagenes.validar_imagen_publica(_imagen(formato='GIF'))
        svg = SimpleUploadedFile('x.svg', b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        with self.assertRaises(ValidationError):
            imagenes.validar_imagen_publica(svg)

    def test_rechaza_lado_mayor_a_8000(self):
        with self.assertRaisesMessage(ValidationError, '8,000 px'):
            imagenes.validar_imagen_publica(_imagen(8001, 10, 'PNG'))

    def test_rechaza_demasiados_pixeles(self):
        with self.assertRaises(ValidationError):
            imagenes.validar_imagen_publica(_imagen(7000, 7000, 'PNG'))

    def test_rechaza_mas_de_10_mb(self):
        archivo = _imagen()
        archivo.size = imagenes.MAX_BYTES + 1
        with self.assertRaisesMessage(ValidationError, '10 MB'):
            imagenes.validar_imagen_publica(archivo)

    @override_settings(STORAGES=ALMACEN)
    def test_full_clean_del_modelo_rechaza_un_no_imagen(self):
        o = ImagenLanding(seccion='GALERIA', imagen=SimpleUploadedFile('x.jpg', b'no soy una imagen'))
        with self.assertRaises(ValidationError):
            o.full_clean()


@override_settings(STORAGES=ALMACEN)
class LimpiezaYVariantesTest(TestCase):
    """Las versiones se generan tras el commit (segundo plano, en línea durante las pruebas)."""

    def _crear(self, modelo, **campos):
        with self.captureOnCommitCallbacks(execute=True):
            return modelo.objects.create(**campos)

    def _guardar(self, obj):
        with self.captureOnCommitCallbacks(execute=True):
            obj.save()

    def test_quita_exif_y_gps_al_guardar(self):
        o = self._crear(ImagenLanding, seccion='GALERIA', imagen=_imagen(exif=_exif_con_gps()))
        with o.imagen.open('rb') as f, Image.open(f) as im:
            self.assertEqual(dict(im.getexif()), {})

    def test_aplica_la_orientacion_de_la_camara(self):
        # Orientación 6 = girar 90°: la foto guardada debe quedar vertical.
        o = self._crear(ImagenLanding, seccion='GALERIA', imagen=_imagen(1200, 900, exif=_exif_con_gps(6)))
        with o.imagen.open('rb') as f, Image.open(f) as im:
            self.assertEqual(im.size, (900, 1200))

    def test_genera_variantes_webp_que_no_exceden_el_original(self):
        o = self._crear(ImagenLanding, seccion='HERO', imagen=_imagen(3000, 2000))
        o.refresh_from_db()
        self.assertEqual(sorted(int(k) for k in o.variantes), [800, 1600, 2400])
        chica = self._crear(EspacioLanding, nombre='Jardín', imagen=_imagen(1000, 750), capacidad='50')
        chica.refresh_from_db()
        self.assertEqual(sorted(int(k) for k in chica.variantes), [800, 1000])
        with o.imagen.storage.open(o.variantes['800'], 'rb') as f, Image.open(f) as im:
            self.assertEqual((im.format, im.width), ('WEBP', 800))

    def test_url_variante_elige_la_mas_chica_que_cubre(self):
        o = self._crear(ImagenLanding, seccion='HERO', imagen=_imagen(3000, 2000))
        o.refresh_from_db()
        self.assertIn('__w1600.webp', imagenes.url_variante(o, 1000))
        self.assertIn('__w2400.webp', imagenes.url_variante(o, 1920))
        self.assertIn('__w2400.webp', imagenes.url_variante(o, 5000))

    def test_sin_variantes_usa_el_original(self):
        o = self._crear(ImagenLanding, seccion='HERO', imagen=_imagen())
        ImagenLanding.objects.filter(pk=o.pk).update(variantes={})
        o.refresh_from_db()
        self.assertEqual(imagenes.url_variante(o, 800), o.imagen.url)

    def test_cambiar_la_foto_regenera_y_borra_las_viejas(self):
        o = self._crear(ImagenLanding, seccion='HERO', imagen=_imagen(2000, 1500, nombre='a.jpg'))
        o.refresh_from_db()
        viejas = list(o.variantes.values())
        o.imagen = _imagen(2000, 1500, nombre='b.jpg')
        self._guardar(o)
        o.refresh_from_db()
        self.assertTrue(all('b__w' in n for n in o.variantes.values()))
        self.assertFalse(any(o.imagen.storage.exists(n) for n in viejas))

    def test_editar_otro_campo_no_regenera(self):
        o = self._crear(ImagenLanding, seccion='HERO', imagen=_imagen())
        o.refresh_from_db()
        antes = dict(o.variantes)
        o.titulo = 'Nuevo título'
        self._guardar(o)
        o.refresh_from_db()
        self.assertEqual(o.variantes, antes)

    def test_producto_usa_imagen_promocional(self):
        p = self._crear(Producto, nombre='Brincolín', imagen_promocional=_imagen(900, 900))
        p.refresh_from_db()
        self.assertEqual(sorted(int(k) for k in p.variantes), [800, 900])

    def test_generar_pendientes_cubre_las_imagenes_anteriores(self):
        o = self._crear(ImagenLanding, seccion='HERO', imagen=_imagen())
        ImagenLanding.objects.filter(pk=o.pk).update(variantes={})
        self.assertEqual(services_imagenes.generar_pendientes(), (1, 0))
        o.refresh_from_db()
        self.assertTrue(o.variantes)
        self.assertEqual(services_imagenes.generar_pendientes(), (0, 0))

    def test_la_landing_sirve_la_version_ligera(self):
        self._crear(ImagenLanding, seccion='HERO', imagen=_imagen(3000, 2000), activo=True)
        html = self.client.get('/').content.decode()
        self.assertIn('__w2400.webp', html)
        self.assertIn('css/qkt_publico.css', html)
        self.assertIn('lang="es-MX"', html)


def _con_detalle(ancho=1200, alto=900, caja=(0.7, 0.3, 0.95, 0.6)):
    """Fondo liso con un bloque de rayas de colores en `caja` (fracciones x0, y0, x1, y1)."""
    im = Image.new('RGB', (ancho, alto), (200, 200, 200))
    x0, y0, x1, y1 = (int(c * lado) for c, lado in zip(caja, (ancho, alto, ancho, alto)))
    for x in range(x0, x1, 12):
        for y in range(y0, y1):
            im.putpixel((x, y), (220, 30, 30))
            im.putpixel((x + 1, y), (20, 160, 40))
    return im


class EnfoqueTest(TestCase):
    """El recorte de cada foto se centra en la zona con más detalle (Issue #563)."""

    def _crear(self, modelo, **campos):
        with self.captureOnCommitCallbacks(execute=True):
            return modelo.objects.create(**campos)

    def _archivo(self, im, nombre='foto.jpg'):
        datos = io.BytesIO()
        im.save(datos, 'JPEG', quality=95)
        return SimpleUploadedFile(nombre, datos.getvalue(), content_type='image/jpeg')

    def test_ubica_el_detalle_a_la_derecha(self):
        x, y = (int(v[:-1]) for v in imagenes.calcular_enfoque(_con_detalle()).split())
        self.assertGreaterEqual(x, 70)
        self.assertTrue(30 <= y <= 60)

    def test_ubica_el_detalle_abajo_a_la_izquierda(self):
        x, y = (int(v[:-1]) for v in imagenes.calcular_enfoque(_con_detalle(caja=(0.05, 0.7, 0.3, 0.95))).split())
        self.assertLessEqual(x, 30)
        self.assertGreaterEqual(y, 70)

    def test_imagen_lisa_queda_al_centro_y_nunca_en_la_orilla(self):
        self.assertEqual(imagenes.calcular_enfoque(Image.new('RGB', (800, 600), (46, 125, 50))), '50% 50%')
        x, _ = (int(v[:-1]) for v in imagenes.calcular_enfoque(_con_detalle(caja=(0.97, 0.4, 1.0, 0.6))).split())
        self.assertLessEqual(x, imagenes.ENFOQUE_MAX)

    @override_settings(STORAGES=ALMACEN)
    def test_se_calcula_al_subir_y_se_borra_al_cambiar_la_foto(self):
        o = self._crear(ImagenLanding, seccion='EVENTO', imagen=self._archivo(_con_detalle()))
        o.refresh_from_db()
        self.assertTrue(o.enfoque.startswith(('70%', '75%', '80%', '85%')))
        o.imagen = self._archivo(_con_detalle(caja=(0.05, 0.3, 0.3, 0.6)), 'otra.jpg')
        o.save()  # sin ejecutar on_commit: queda pendiente hasta generar las versiones
        o.refresh_from_db()
        self.assertEqual(o.enfoque, '')

    def test_posicion_respeta_el_vertical_capturado(self):
        o = ImagenLanding(seccion='EVENTO', enfoque='70% 40%')
        self.assertEqual(imagenes.posicion(o), '70% 40%')
        o.posicion_vertical = 'top'
        self.assertEqual(imagenes.posicion(o), '70% top')
        self.assertEqual(imagenes.posicion(Producto(nombre='x')), '50% 50%')

    @override_settings(STORAGES=ALMACEN)
    def test_pendientes_calcula_el_enfoque_sin_reescribir_versiones(self):
        o = self._crear(ImagenLanding, seccion='EVENTO', imagen=self._archivo(_con_detalle()))
        ImagenLanding.objects.filter(pk=o.pk).update(enfoque='')
        o.refresh_from_db()
        antes = dict(o.variantes)
        self.assertEqual(services_imagenes.generar_pendientes(), (1, 0))
        o.refresh_from_db()
        self.assertEqual(o.variantes, antes)
        self.assertTrue(o.enfoque)
        self.assertEqual(services_imagenes.generar_pendientes(), (0, 0))

    @override_settings(STORAGES=ALMACEN)
    def test_landing_y_catalogo_usan_el_enfoque(self):
        o = self._crear(ImagenLanding, seccion='EVENTO', imagen=_imagen(1600, 1200), activo=True)
        ImagenLanding.objects.filter(pk=o.pk).update(enfoque='80% 35%')
        from comercial import services_landing
        services_landing.invalidar()
        self.assertIn('background-position:80% 35%', self.client.get('/').content.decode())
        self.assertIn('background-position:80% 35%', self.client.get('/catalogo/eventos/').content.decode())
