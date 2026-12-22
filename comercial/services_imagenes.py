"""Versiones ligeras de las imágenes públicas (landing, espacios, productos), en segundo plano."""
from django.apps import apps
from django.db.models import Q

from core_erp import imagenes, segundo_plano


def _generar(etiqueta_modelo, pk, campo, viejas=()):
    imagenes.generar_variantes(apps.get_model(etiqueta_modelo), pk, campo, viejas)
    from comercial import services_landing
    services_landing.invalidar()


def programar_variantes(obj, campo, viejas=()):
    segundo_plano.enviar('general', _generar, obj._meta.label, obj.pk, campo, tuple(viejas))


def modelos_con_imagen_publica():
    from comercial.models import EspacioLanding, ImagenLanding, Producto
    return (ImagenLanding, EspacioLanding, Producto)


def pendientes():
    """(modelo, pk, campo) de los registros con imagen sin versiones ligeras o sin enfoque."""
    for modelo in modelos_con_imagen_publica():
        campo = modelo.CAMPO_IMAGEN_PUBLICA
        qs = modelo.objects.exclude(**{campo: ''}).exclude(**{f'{campo}__isnull': True}).filter(Q(variantes={}) | Q(enfoque=''))
        for pk in qs.values_list('pk', flat=True):
            yield modelo, pk, campo


def generar_pendientes(limite=50):
    """Genera las versiones o el enfoque que falten. Devuelve (hechas, fallidas).

    Una imagen que ya tiene versiones solo calcula su enfoque, sin reescribirlas."""
    hechas = fallidas = 0
    for modelo, pk, campo in list(pendientes())[:limite]:
        try:
            if modelo.objects.filter(pk=pk, variantes={}).exists():
                imagenes.generar_variantes(modelo, pk, campo)
            else:
                imagenes.actualizar_enfoque(modelo, pk, campo)
            hechas += 1
        except Exception:  # noqa: BLE001 — una imagen dañada no detiene a las demás
            imagenes.logger.exception('No se pudieron generar las versiones de %s #%s', modelo.__name__, pk)
            fallidas += 1
    if hechas:
        from comercial import services_landing
        services_landing.invalidar()
    return hechas, fallidas
