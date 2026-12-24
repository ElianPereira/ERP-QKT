"""Pantalla «Marketing» (Issue #468, fase 3). Solo lectura y solo Dirección (superusuario); toda la
lógica vive en `marketing/services/kpis.py`."""
from functools import wraps

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Decision, ParametroMarketing
from .services import acciones, decisiones, kpis

PERIODOS = (30, 90, 180, 365)   # días; se agrega la ventana de Supuestos si es otra


def solo_direccion(vista):
    @wraps(vista)
    @staff_member_required
    def envoltura(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return envoltura


@solo_direccion
def tablero(request):
    propia = ParametroMarketing.vigente().ventana_dias
    periodos = sorted({*PERIODOS, propia})
    dias = request.GET.get('dias', '')
    dias = int(dias) if dias in {str(n) for n in periodos} else propia
    datos = kpis.resumen(dias=dias)
    ventana = datos['ventana']

    def por_gasto(filas):
        return sorted(filas, key=lambda g: (-g['gasto'], -g['prospectos']))

    return render(request, 'marketing/tablero.html', {
        **admin.site.each_context(request),
        'title': 'Marketing', 'd': datos, 'total': ventana['total'], 'periodos': periodos,
        'grupos': [
            {'titulo': 'Por servicio', 'es_servicio': True, 'filas': list(ventana['por_servicio'].values()),
             'vacio': 'Aún no hay campañas con servicio asignado. Marca el servicio de cada una en Campañas.',
             'ayuda': 'El tope de CAC sale del margen de contribución de Indicadores × '
                      f'{datos["parametros"].pct_reinversion} % de reinversión, o del tope manual de Supuestos.'},
            {'titulo': 'Por plataforma', 'filas': por_gasto(ventana['por_plataforma']),
             'vacio': 'Sin pauta en el periodo.',
             'ayuda': 'Los prospectos de Google se cuentan por su fuente (anuncio de Google): el clic no dice '
                      'qué anuncio fue.'},
            {'titulo': 'Por campaña', 'es_campana': True, 'filas': por_gasto(ventana['por_campana']),
             'vacio': 'Sin campañas en el periodo.',
             'ayuda': 'Solo cuentan los prospectos ligados a un anuncio de la campaña.'},
        ],
        'cohortes': datos['cohortes'][::-1], 'pronostico': datos['pronostico'],
        'aprobadas': [{'decision': d, 'lineas': acciones.vista_previa(d)} for d in Decision.objects.filter(
            estado=Decision.APROBADA, expira_en__gt=timezone.now(), tipo_accion__in=acciones.EJECUTABLES)],
        'modo_simulacion': acciones.modo_actual() == 'SIMULACION',
        'decisiones': Decision.objects.filter(estado__in=Decision.ABIERTAS).select_related('hallazgo'),
        'decisiones_recientes': Decision.objects.exclude(estado__in=Decision.ABIERTAS)[:5],
    })


@solo_direccion
@require_POST
def decidir(request, pk, accion):
    """Aprobar, rechazar o posponer una decisión. Aprobar solo deja constancia; ejecutar es otro paso."""
    hecho, mensaje = decisiones.resolver(pk, accion, request.user)
    (messages.success if hecho else messages.warning)(request, mensaje)
    return redirect(f"{reverse('marketing:tablero')}#decisiones")


@solo_direccion
@require_POST
def ejecutar(request, pk):
    """Ejecuta (o simula, con el interruptor apagado) una decisión ya aprobada. Solo superusuario, POST + CSRF."""
    hecho, mensaje = acciones.ejecutar(pk, request.user)
    (messages.success if hecho else messages.warning)(request, mensaje)
    return redirect(f"{reverse('marketing:tablero')}#decisiones")
