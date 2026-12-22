"""Filtro de imágenes públicas: elige la versión ligera adecuada al ancho de uso (Issue #563).

    {% load qkt_imagenes %}
    background-image:url('{{ img.hero|imagen_url:1920 }}')

Recibe el registro (ImagenLanding, EspacioLanding o Producto), no la URL.
"""
from django import template

from core_erp.imagenes import posicion, url_variante

register = template.Library()


@register.filter
def imagen_url(obj, ancho=1600):
    if not obj:
        return ''
    return url_variante(obj, ancho, getattr(obj, 'CAMPO_IMAGEN_PUBLICA', 'imagen'))


@register.filter
def imagen_posicion(obj):
    """Posición CSS del recorte: centrado en la zona con más detalle de la foto."""
    return posicion(obj) if obj else 'center'
