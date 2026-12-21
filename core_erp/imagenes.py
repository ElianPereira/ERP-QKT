"""Imágenes públicas: validación al subir, limpieza de metadatos y versiones ligeras (Issue #563, Fase 1).

Las fotos de la landing, los espacios y los productos se sirven al público desde el bucket R2. Antes se
servían tal cual se subían (fotos de iPhone de hasta 2.5 MB, con sus metadatos). Ahora:

- `validar_imagen_publica`: solo JPEG, PNG o WebP verificados con Pillow (nunca SVG), máx. 10 MB y
  8,000 px por lado, con tope de píxeles contra imágenes bomba. Solo revisa archivos recién subidos.
- `limpiar_subida`: antes de guardar, rota según la orientación de la cámara y vuelve a codificar la
  imagen sin metadatos (EXIF/GPS), porque se vuelve pública.
- `generar_variantes`: tras guardar, en segundo plano, escribe copias WebP de 800, 1600 y 2400 px (las
  que no excedan el original) y las anota en el campo `variantes` del registro. `url_variante` elige la
  más chica que cubre el ancho pedido; sin variantes devuelve el original, así que nada se rompe mientras
  se generan.
"""
import io
import logging
import os
import warnings

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

FORMATOS = {'JPEG': 'JPEG', 'PNG': 'PNG', 'WEBP': 'WEBP', 'MPO': 'JPEG'}  # MPO = JPEG de iPhone con profundidad
MAX_BYTES = 10 * 1024 * 1024
MAX_LADO = 8000
MAX_PIXELES = 40_000_000
ANCHOS = (800, 1600, 2400)
CALIDAD = 82
ORIENTACION = 0x0112


def _abrir(contenido):
    """Abre una imagen tratando el aviso de imagen bomba de Pillow como error."""
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        return Image.open(contenido)


def validar_imagen_publica(archivo):
    if not archivo or getattr(archivo, '_committed', False):
        return  # ya guardada: se validó al subirla
    if archivo.size > MAX_BYTES:
        raise ValidationError('La imagen pesa más de 10 MB.')
    try:
        archivo.seek(0)
        im = _abrir(archivo)
        formato, (ancho, alto) = im.format, im.size
        if formato not in FORMATOS:
            raise ValidationError('Sube la imagen en JPG, PNG o WebP.')
        if max(ancho, alto) > MAX_LADO or ancho * alto > MAX_PIXELES:
            raise ValidationError('La imagen mide más de 8,000 px por lado.')
        im.verify()
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning, OSError, SyntaxError):
        raise ValidationError('El archivo no es una imagen válida.') from None
    finally:
        archivo.seek(0)


def limpiar_subida(instancia, campo):
    """Si `campo` trae un archivo nuevo, lo sustituye por la misma imagen sin metadatos.
    Devuelve True si había archivo nuevo."""
    archivo = getattr(instancia, campo)
    if not archivo or getattr(archivo, '_committed', True):
        return False
    archivo.seek(0)
    with _abrir(archivo) as im:
        formato = FORMATOS.get(im.format, 'JPEG')
        perfil = im.info.get('icc_profile')
        girada = im.getexif().get(ORIENTACION, 1) not in (None, 1)
        salida = io.BytesIO()
        if formato == 'JPEG' and not girada and im.mode in ('RGB', 'L', 'CMYK'):
            # Misma compresión que el original (sin pérdida extra ni archivo más pesado), sin EXIF.
            im.save(salida, 'JPEG', quality='keep', icc_profile=perfil)
        elif formato == 'JPEG':
            ImageOps.exif_transpose(im).convert('RGB').save(salida, 'JPEG', quality=90, icc_profile=perfil)
        elif formato == 'PNG':
            ImageOps.exif_transpose(im).save(salida, 'PNG', optimize=True, icc_profile=perfil)
        else:
            ImageOps.exif_transpose(im).save(salida, 'WEBP', quality=90, icc_profile=perfil)
    setattr(instancia, campo, ContentFile(salida.getvalue(), name=os.path.basename(archivo.name)))
    return True


def _nombre_variante(nombre, ancho):
    carpeta, base = os.path.split(nombre)
    return os.path.join(carpeta, 'variantes', f'{os.path.splitext(base)[0]}__w{ancho}.webp')


def generar_variantes(modelo, pk, campo, viejas=()):
    """Escribe las versiones WebP de la imagen y las anota en `variantes`. Idempotente.
    Borra las versiones anteriores (`viejas` y las anotadas) que ya no correspondan."""
    obj = modelo.objects.filter(pk=pk).first()
    archivo = getattr(obj, campo, None) if obj else None
    if not archivo:
        return {}
    storage = archivo.storage
    with storage.open(archivo.name, 'rb') as f, _abrir(f) as original:
        im = ImageOps.exif_transpose(original).convert('RGB')
    anchos = sorted({a for a in ANCHOS if a < im.width} | {min(im.width, ANCHOS[-1])})
    variantes = {}
    for ancho in anchos:
        copia = im if ancho == im.width else im.resize((ancho, round(im.height * ancho / im.width)), Image.LANCZOS)
        datos = io.BytesIO()
        copia.save(datos, 'WEBP', quality=CALIDAD, method=6)
        nombre = _nombre_variante(archivo.name, ancho)
        if storage.exists(nombre):
            storage.delete(nombre)
        variantes[str(ancho)] = storage.save(nombre, ContentFile(datos.getvalue()))
    for viejo in (set(viejas) | set((obj.variantes or {}).values())) - set(variantes.values()):
        try:
            storage.delete(viejo)
        except Exception:  # noqa: BLE001 — una variante huérfana no debe tumbar la generación
            logger.warning('No se pudo borrar la variante vieja %s', viejo)
    modelo.objects.filter(pk=pk).update(variantes=variantes)
    return variantes


def nombre_variante(obj, ancho, campo='imagen'):
    """`(storage, nombre)` de la variante más chica que cubre `ancho`; sin variantes, el original.

    `None` si el registro no tiene imagen. El PDF del catálogo lo usa para leer
    el archivo del storage sin pasar por una URL.
    """
    archivo = getattr(obj, campo, None)
    if not archivo:
        return None
    variantes = {int(k): v for k, v in (getattr(obj, 'variantes', None) or {}).items()}
    if not variantes:
        return archivo.storage, archivo.name
    cubren = [a for a in variantes if a >= int(ancho)]
    elegido = min(cubren) if cubren else max(variantes)
    return archivo.storage, variantes[elegido]


def url_variante(obj, ancho, campo='imagen'):
    """URL de la variante más chica que cubre `ancho`; sin variantes, la del original."""
    ref = nombre_variante(obj, ancho, campo)
    if ref is None:
        return ''
    storage, nombre = ref
    return storage.url(nombre)
