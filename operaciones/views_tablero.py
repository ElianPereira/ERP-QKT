"""Tablero de actividades de la Quinta: el día por persona, la revisión y el desempeño.
La lógica vive en `services_supervision`."""
from datetime import date, time, timedelta

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core_erp.descargas import url_descarga
from nomina.models import Empleado

from . import services_supervision as supervision
from .forms import ActividadForm
from .models import TareaProgramada

PERIODOS = ((7, '7 días'), (30, '30 días'), (90, '90 días'))


def _fecha(texto, hoy):
    try:
        return date.fromisoformat(texto or '')
    except ValueError:
        return hoy


def _url_dia(dia) -> str:
    return f"{reverse('operaciones:tablero')}?dia={dia.isoformat()}"


@staff_member_required
@permission_required('operaciones.view_tareaprogramada', raise_exception=True)
def tablero(request):
    hoy = timezone.localdate()
    contexto = supervision.tablero(_fecha(request.GET.get('dia'), hoy))
    contexto['title'] = 'Actividades'
    return render(request, 'operaciones/tablero.html', contexto)


@staff_member_required
@permission_required('operaciones.add_tareaprogramada', raise_exception=True)
def nueva(request):
    hoy = timezone.localdate()
    form = ActividadForm(request.POST or None, hoy=hoy, initial={'fecha': max(_fecha(request.GET.get('dia'), hoy), hoy)})
    if request.method == 'POST' and form.is_valid():
        tarea = supervision.crear_actividad(usuario=request.user, **form.cleaned_data)
        messages.success(request, f'«{tarea.titulo}» quedó asignada a {tarea.responsable.nombre}.')
        return redirect(_url_dia(tarea.fecha))
    return render(request, 'operaciones/nueva.html', {'form': form, 'title': 'Nueva actividad'})


@staff_member_required
@permission_required('operaciones.view_tareaprogramada', raise_exception=True)
def actividad(request, pk):
    tarea = get_object_or_404(supervision._base(), pk=pk)
    tarjeta = supervision._tarjeta(tarea, supervision.ahora_local())
    # Una tarea anterior a los puntos propios muestra los de su plantilla.
    puntos = list(tarea.puntos.all()) or [{'texto': t} for t in tarea.textos()]
    fotos = [{'url': url_descarga(f, 'archivo'), 'pdf': f.archivo.name.lower().endswith('.pdf'), 'en': f.created_at}
             for f in tarea.fotos.all()]
    empleados = Empleado.objects.filter(activo=True).order_by('nombre')
    return render(request, 'operaciones/actividad.html', {
        't': tarjeta, 'tarea': tarea, 'puntos': puntos, 'fotos': fotos, 'empleados': empleados, 'title': tarea.titulo,
        'abierta': tarjeta['situacion'] in ('PROGRAMADA', 'EN_CURSO', 'ATRASADA', 'CORREGIR'),
        'ya_llego': tarea.fecha <= timezone.localdate(), 'volver': _url_dia(tarea.fecha),
    })


@staff_member_required
@permission_required('operaciones.change_tareaprogramada', raise_exception=True)
@require_POST
def accion(request, pk):
    tarea = get_object_or_404(TareaProgramada, pk=pk)
    datos, que = request.POST, request.POST.get('accion')
    try:
        if que == 'aprobar':
            supervision.aprobar(tarea, request.user)
            aviso = 'Actividad aprobada.'
        elif que == 'corregir':
            mal = [int(x) for x in datos.getlist('mal') if x.isdigit()]
            supervision.pedir_correccion(tarea, request.user, mal, datos.get('nota', ''))
            aviso = 'Se le regresó al responsable con lo que falta.'
        elif que == 'terminada':
            supervision.marcar_terminada(tarea, request.user, _hora(datos.get('hora')))
            aviso = 'Quedó como terminada. Falta revisarla.'
        elif que == 'reasignar':
            empleado = get_object_or_404(Empleado, pk=datos.get('responsable') or 0, activo=True)
            supervision.reasignar(tarea, empleado)
            aviso = f'Ahora le toca a {empleado.nombre}.'
        elif que == 'cancelar':
            supervision.cancelar(tarea, request.user, datos.get('motivo', ''))
            aviso = 'Quedó como «No se hará».'
        else:
            raise ValidationError('Elige una acción.')
    except ValidationError as e:
        messages.error(request, ' '.join(e.messages))
        return redirect('operaciones:actividad', pk=pk)
    messages.success(request, aviso)
    if que in ('aprobar', 'corregir', 'cancelar'):
        # De una actividad de otro día revisada desde «hoy» se regresa a hoy.
        return redirect(_url_dia(_fecha(datos.get('dia'), tarea.fecha)))
    return redirect('operaciones:actividad', pk=pk)


def _hora(texto):
    if not texto:
        return None
    try:
        return time.fromisoformat(texto)
    except ValueError:
        raise ValidationError('Escribe la hora como 13:30.') from None


@staff_member_required
@permission_required('operaciones.view_tareaprogramada', raise_exception=True)
def desempeno(request):
    hoy = timezone.localdate()
    elegido = request.GET.get('dias', '')
    dias = int(elegido) if elegido in {str(n) for n, _ in PERIODOS} else 30
    contexto = supervision.rendimiento(hoy - timedelta(days=dias - 1), hoy)
    contexto.update(title='Desempeño', periodos=PERIODOS, dias=dias)
    return render(request, 'operaciones/desempeno.html', contexto)
