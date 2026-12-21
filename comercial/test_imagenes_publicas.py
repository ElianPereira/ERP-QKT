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
