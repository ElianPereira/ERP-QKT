"""Contexto de la landing pública guardado en caché (Issue #543, PR 2).

La landing hace ~8 consultas por visita para datos que cambian solo cuando
alguien edita imágenes, testimonios, espacios o preguntas en el admin. Se
guarda el contexto ya evaluado en la caché `default` (compartida entre
procesos) y las señales de `comercial/signals.py` lo borran al guardar o
borrar cualquiera de esos registros. La hora de vida es solo el respaldo para
un cambio hecho sin señales (`update()` masivo).
"""
from django.core.cache import cache
from django.db.models import Q

from .models import EspacioLanding, ImagenLanding, PreguntaFrecuente, TestimonioLanding

CLAVE = 'landing:contexto:v1'
SEGUNDOS = 3600
MODELOS = (ImagenLanding, TestimonioLanding, EspacioLanding, PreguntaFrecuente)
SECCIONES = ('HERO', 'NOSOTROS', 'EVENTO', 'PASADIA', 'HOSPEDAJE')


def _armar():
    imagenes = ImagenLanding.objects.filter(activo=True)
    img = {sec.lower(): imagenes.filter(seccion=sec).first() for sec in SECCIONES}
    galeria = list(imagenes.filter(Q(seccion='GALERIA') | Q(mostrar_en_galeria=True)))
    img['galeria'] = galeria

    cats_con_fotos = {foto.categoria_galeria for foto in galeria}
    return {
        'img': img,
        'galeria_categorias': [
            (c, d) for c, d in ImagenLanding.CATEGORIA_GALERIA_CHOICES if c in cats_con_fotos
        ],
        'testimonios': list(TestimonioLanding.objects.filter(activo=True)),
        'espacios': list(EspacioLanding.objects.filter(activo=True)),
        'preguntas': list(PreguntaFrecuente.objects.filter(activo=True)),
    }


def contexto_landing():
    contexto = cache.get(CLAVE)
    if contexto is None:
        contexto = _armar()
        cache.set(CLAVE, contexto, SEGUNDOS)
    return contexto


def invalidar(**kwargs):
    cache.delete(CLAVE)
