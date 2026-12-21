"""Catálogo público por servicio (Issue #563, Fase 2).

Solo lectura: no recibe datos del visitante, ignora la query string y no pone
cookies, así que `CacheHttpMiddleware` la deja guardar 5 min en el navegador y
en Cloudflare. Lo que muestra sale de `services_catalogo.armar_catalogo`.
"""
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import permission_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_safe

from core_erp.ratelimit import rate_limit

from .services_catalogo import SERVICIOS, armar_catalogo

DOMINIO_PUBLICO = 'https://quintakooxtanil.com'


def _contexto(servicio, **extra):
    catalogo = armar_catalogo(servicio, **extra)
    return {
        'catalogo': catalogo,
        'pestanas': [{'slug': slug, 'nombre': nombre, 'actual': slug == catalogo['slug']}
                     for slug, nombre in (('eventos', 'Eventos'), ('pasadia', 'Pasadía'))],
        'url_canonica': f"{DOMINIO_PUBLICO}{reverse('catalogo', args=[catalogo['slug']])}",
        # Anclas del menú y el pie apuntan a las secciones de la landing.
        'ancla_base': '/',
    }


@require_safe
def catalogo_indice(request):
    return redirect('catalogo', servicio='eventos')


@require_safe
@rate_limit(key='catalogo_publico', limit=60, window=60)
def catalogo_publico(request, servicio):
    clave = SERVICIOS.get(servicio)
    if clave is None:
        raise Http404
    return render(request, 'catalogo/catalogo.html', _contexto(clave))


@staff_member_required
@permission_required('comercial.view_producto', raise_exception=True)
@require_safe
def catalogo_vista_previa(request):
    """El mismo catálogo sin caché, con la lista de lo que no se publica y por qué."""
    clave = SERVICIOS.get(request.GET.get('servicio', 'eventos'), 'EVENTO')
    contexto = _contexto(clave, avisar=False)
    contexto['vista_previa'] = True
    return render(request, 'catalogo/catalogo.html', contexto)
