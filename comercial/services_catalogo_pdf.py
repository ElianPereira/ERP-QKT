"""PDF del catálogo por servicio (Issue #563, Fase 3).

Mismos datos y diseño que `/catalogo/<servicio>/`: sale de `armar_catalogo`.
Nunca se genera dentro de una petición web: lo hace `generar_catalogo_pdf`
desde el programador cada 15 min, y solo si cambió algo (huella de los datos,
las fotos, la fecha y la plantilla). El archivo se publica en el storage con la
huella en el nombre, así ninguna caché sirve uno viejo, y `CatalogoPDF` guarda
cuál es el vigente.

Seguridad al renderizar: WeasyPrint solo puede leer las fuentes y el logo de
`static/` y las fotos que el propio servicio registró (`qktimg:<n>`, leídas del
storage por su nombre, nunca por URL). Cualquier otra dirección se rechaza.
"""
import hashlib
import io
import json
import logging
import mimetypes
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.template.loader import get_template, render_to_string
from django.urls import reverse
from django.utils import timezone

from core_erp import documentos
from core_erp.imagenes import nombre_variante

from .models import CatalogoPDF
from .services_catalogo import NOMBRES, armar_catalogo

logger = logging.getLogger(__name__)

# Súbela si cambia cómo se compone el PDF fuera de la plantilla (fotos, fetcher).
VERSION = 1
PLANTILLA = 'catalogo/catalogo_pdf.html'
CARPETA = 'catalogo'
DOMINIO_PUBLICO = 'https://quintakooxtanil.com'
ESQUEMA_FOTO = 'qktimg'
# Lo único de static/ que el PDF puede leer.
CARPETAS_ESTATICAS = ('fonts', 'img')
# Las fotos del PDF: suficiente para imprimir A4 sin inflar la descarga.
ANCHO_MAX_FOTO = 1600
CALIDAD_JPEG = 78


class _Fotos:
    """Resolver de `armar_catalogo` para el PDF: registra cada foto y devuelve `qktimg:<n>`."""

    def __init__(self):
        self.refs = {}

    def __call__(self, obj, ancho, campo='imagen'):
        ref = nombre_variante(obj, ancho, campo)
        if ref is None:
            return ''
        clave = f'{ESQUEMA_FOTO}:{len(self.refs)}'
        self.refs[clave] = ref
        return clave

    def nombres(self):
        """Nombres en el storage, en orden: entran en la huella (otra foto = otro PDF)."""
        return [nombre for _, nombre in self.refs.values()]


def _a_jpeg(archivo):
    """La foto como JPEG: el PDF incrusta un JPEG tal cual, pero un WebP lo
    descomprime y el catálogo pesaría ~10 MB en vez de ~2 MB."""
    from PIL import Image

    with Image.open(archivo) as imagen:
        imagen.thumbnail((ANCHO_MAX_FOTO, ANCHO_MAX_FOTO))
        salida = io.BytesIO()
        imagen.convert('RGB').save(salida, 'JPEG', quality=CALIDAD_JPEG, optimize=True, progressive=True)
    return salida.getvalue()


def _fetcher(fotos):
    """`url_fetcher` restringido: fotos registradas y archivos de `static/fonts|img`."""
    from weasyprint.urls import URLFetcher, URLFetcherResponse

    raiz = (Path(settings.BASE_DIR) / 'static').resolve()
    permitidas = [raiz / c for c in CARPETAS_ESTATICAS]

    class FetcherCatalogo(URLFetcher):
        def fetch(self, url, headers=None):
            if url.startswith(f'{ESQUEMA_FOTO}:'):
                ref = fotos.refs.get(url)
                if ref is None:
                    raise ValueError('Foto no registrada')
                storage, nombre = ref
                with storage.open(nombre, 'rb') as f:
                    return URLFetcherResponse(url, _a_jpeg(f), {'Content-Type': 'image/jpeg'})
            if url.startswith('file://'):
                from urllib.parse import unquote, urlparse
                ruta = Path(unquote(urlparse(url).path)).resolve()
                if any(ruta.is_relative_to(c) for c in permitidas) and ruta.is_file():
                    tipo = mimetypes.guess_type(ruta.name)[0] or 'application/octet-stream'
                    return URLFetcherResponse(url, ruta.read_bytes(), {'Content-Type': tipo})
            raise ValueError(f'Recurso no permitido en el PDF del catálogo: {url[:80]}')

    return FetcherCatalogo()


def _version_plantilla():
    origen = get_template(PLANTILLA).origin.name
    return hashlib.sha256(Path(origen).read_bytes()).hexdigest()


def _huella(catalogo, fotos):
    datos = {k: v for k, v in catalogo.items() if k != 'omitidos'}
    contenido = json.dumps([VERSION, datos, fotos.nombres(), _version_plantilla()],
                           sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(contenido.encode()).hexdigest()


def contexto_pdf(catalogo):
    return {
        'catalogo': catalogo,
        'url_pagina': f"{DOMINIO_PUBLICO}{reverse('catalogo', args=[catalogo['slug']])}",
        'url_cotizar': f"{DOMINIO_PUBLICO}{reverse('cotizador_publico')}?servicio={catalogo['servicio']}",
        'fuentes': documentos.ruta_estatica('fonts'),
        'whatsapp': documentos.WHATSAPP,
        'domicilio': documentos.DOMICILIO,
        'email': documentos.EMAIL,
    }


def render_catalogo_pdf(catalogo, fotos):
    from weasyprint import HTML

    html = render_to_string(PLANTILLA, contexto_pdf(catalogo))
    return HTML(string=html, base_url=str(settings.BASE_DIR), url_fetcher=_fetcher(fotos)).write_pdf()


def publicar(servicio, *, forzar=False):
    """Genera y publica el PDF de `servicio` si cambió algo. Devuelve qué pasó."""
    fotos = _Fotos()
    catalogo = armar_catalogo(servicio, foto=fotos)
    huella = _huella(catalogo, fotos)
    registro = CatalogoPDF.objects.filter(servicio=servicio).first()
    if registro and registro.huella == huella and not forzar:
        return {'servicio': servicio, 'estado': 'sin_cambios', 'archivo': registro.archivo}

    pdf = render_catalogo_pdf(catalogo, fotos)
    nombre = documentos.nombre_archivo('Catalogo', NOMBRES[servicio], huella[:12])
    archivo = default_storage.save(f'{CARPETA}/{nombre}', ContentFile(pdf))

    if registro is None:
        registro = CatalogoPDF(servicio=servicio)
        viejo = ''
    else:
        # Se borra el de hace dos versiones: el inmediato anterior queda por si
        # alguien lo estaba descargando justo en el cambio.
        viejo = registro.anterior
        registro.anterior = registro.archivo if registro.archivo != archivo else registro.anterior
    registro.archivo = archivo
    registro.huella = huella
    registro.tamano = len(pdf)
    registro.generado_en = timezone.now()
    registro.save()
    if viejo and viejo not in (registro.archivo, registro.anterior):
        try:
            default_storage.delete(viejo)
        except Exception:
            logger.warning('No se pudo borrar el PDF anterior del catálogo %s', viejo, exc_info=True)
    return {'servicio': servicio, 'estado': 'generado', 'archivo': archivo, 'tamano': len(pdf)}


def url_vigente(servicio):
    """URL del PDF vigente, armada con la ruta que guardó el servidor; vacía si no hay."""
    registro = CatalogoPDF.objects.filter(servicio=servicio).first()
    if registro is None:
        return ''
    return default_storage.url(registro.archivo)
