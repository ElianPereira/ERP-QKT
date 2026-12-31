"""«Mis recibos»: cada empleado con usuario ve sus propios recibos de nómina y nada más (grupo Staff).

El candado vive aquí: el Empleado sale SIEMPRE de `request.user`, nunca de un parámetro. El grupo Staff no
tiene permisos sobre Empleados ni Recibos, así que no abre las listas, los reportes ni las descargas del área.
"""
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import permission_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render

from core_erp.documentos import nombre_archivo

from .models import Empleado, ReciboNomina

PERMISO = 'nomina.ver_mis_recibos'
MAX_RECIBOS = 60


def _empleado(usuario):
    return Empleado.objects.filter(usuario=usuario, activo=True).first()


def _recibos(empleado):
    return ReciboNomina.objects.filter(empleado=empleado).exclude(estado='CANCELADO')


@staff_member_required
@permission_required(PERMISO, raise_exception=True)
def mis_recibos(request):
    empleado = _empleado(request.user)
    if empleado is None and request.user.is_superuser:
        messages.info(request, '«Mis recibos» es la pantalla de cada empleado. Como Dirección, los de todos están aquí.')
        return redirect('admin:nomina_recibonomina_changelist')
    contexto = {'title': 'Mis recibos', 'empleado': empleado}
    if empleado is not None:
        contexto['recibos'] = _recibos(empleado).order_by('-fecha_generacion', '-pk')[:MAX_RECIBOS]
    return render(request, 'nomina/mis_recibos.html', contexto)


@staff_member_required
@permission_required(PERMISO, raise_exception=True)
def mi_recibo_pdf(request, pk):
    """PDF de un recibo propio. Uno ajeno responde 404, igual que uno inexistente."""
    empleado = _empleado(request.user)
    if empleado is None:
        raise Http404
    recibo = get_object_or_404(_recibos(empleado), pk=pk)
    if not recibo.archivo_pdf:
        raise Http404
    try:
        archivo = recibo.archivo_pdf.open('rb')
    except OSError:
        raise Http404 from None
    respuesta = FileResponse(archivo, content_type='application/pdf',
                             filename=nombre_archivo('Recibo', f'NOM-{recibo.pk:03d}'))
    respuesta['X-Content-Type-Options'] = 'nosniff'
    respuesta['Cache-Control'] = 'private, no-store'
    return respuesta
