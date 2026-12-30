"""Pantallas de Nómina → Eventuales. Solo arman y registran: las reglas viven en `services_eventuales`."""
from datetime import timedelta
from functools import wraps

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from comercial.models import Cotizacion
from core_erp.descargas import url_descarga
from core_erp.documentos import nombre_archivo
from core_erp.excel import respuesta_excel

from . import services_eventuales as svc
from .forms_eventuales import (
    AjusteForm,
    AsistenciaForm,
    CuotaForm,
    EvidenciaForm,
    HorarioForm,
    PagoForm,
    PersonaForm,
    TurnoForm,
)
from .models import CuotaEventual, DispersionEventual, Empleado, TurnoEvento, ValoresEventuales

PERMISOS = ('nomina.change_turnoevento', 'nomina.ver_expediente_empleado')


def _con_permiso(vista):
    """CURP, NSS y CLABE de terceros: exige además el permiso del expediente."""
    @staff_member_required
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if not request.user.has_perms(PERMISOS):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return envuelta


def _solo_direccion(vista):
    @_con_permiso
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return envuelta


def _render(request, plantilla, titulo, **contexto):
    return render(request, f'admin/nomina/eventuales/{plantilla}.html',
                  {**admin.site.each_context(request), 'title': titulo, **contexto})


def _errores(request, error):
    for texto in error.messages:
        messages.error(request, texto)


def _errores_form(request, form):
    for campo, errores in form.errors.items():
        etiqueta = form[campo].label + ': ' if campo in form.fields else ''
        for texto in errores:
            messages.error(request, f'{etiqueta}{texto}')


@_con_permiso
@require_GET
def inicio(request):
    hoy = timezone.localdate()
    svc.actualizar_cuotas(hoy)
    abiertos = [{'turno': t, 'paso': p, 'tono': svc.tono(p, hoy)} for t, p in svc.turnos_abiertos(hoy)]
    eventos = list(Cotizacion.objects.filter(
        estado='CONFIRMADA', fecha_evento__gte=hoy, tipo_servicio__in=('EVENTO', 'PASADIA'), es_historica=False,
    ).select_related('cliente').prefetch_related('turnos').order_by('fecha_evento')[:12])
    filas = [{'cot': c, 'personas': sum(t.estado == 'ACTIVO' for t in c.turnos.all()),
              'costo': svc.costo_personal(c)} for c in eventos]
    cuotas = [{'cuota': c, 'limite': svc.limite_cuota(c)}
              for c in CuotaEventual.objects.filter(estado='PENDIENTE', estimado__gt=0)]
    return _render(
        request, 'inicio', 'Eventuales', abiertos=abiertos, eventos=filas,
        por_pagar=svc.total_por_pagar(), personas_por_pagar=svc.turnos_por_pagar().count(),
        cuotas_total=sum((c['cuota'].estimado for c in cuotas), svc.CERO),
        proxima_cuota=min((c['limite'] for c in cuotas), default=None),
        preparadas=DispersionEventual.objects.filter(estado='PREPARADA') if request.user.is_superuser else [],
        personas=[{'e': e, 'faltan': svc.datos_faltantes(e)} for e in Empleado.objects.filter(
            activo=True, contratacion='EVENTUAL').order_by('nombre')],
        valores=ValoresEventuales.vigentes(hoy))


def _tarjeta(turno, hoy):
    """Todo lo que la plantilla necesita de una persona en el evento."""
    pasos = svc.pasos(turno, hoy)
    actual = svc.siguiente(turno, hoy)
    formularios = []
    for paso in pasos:
        if paso.hecho or not paso.posible:
            continue
        form = None
        if paso.clave in ('alta', 'contrato', 'baja', 'cfdi'):
            form = EvidenciaForm(auto_id=f'id_{turno.pk}_{paso.clave}_%s', cfdi=paso.clave == 'cfdi')
        elif paso.clave == 'asistencia':
            form = AsistenciaForm(auto_id=f'id_{turno.pk}_asistencia_%s', initial=HorarioForm.de_turno(turno))
        formularios.append({'paso': paso, 'form': form, 'tono': svc.tono(paso, hoy),
                            'actual': actual is not None and paso.clave == actual.clave})
    archivos = [(titulo, fecha, url_descarga(turno, campo)) for titulo, fecha, campo in (
        ('Alta en el IMSS', turno.alta_presentada, 'alta_acuse'),
        ('Contrato firmado', turno.contrato_firmado, 'contrato_archivo'),
        ('Baja en el IMSS', turno.baja_presentada, 'baja_acuse'),
        ('CFDI de nómina', turno.cfdi_fecha, 'cfdi_archivo')) if fecha]
    editable = turno.estado == 'ACTIVO' and not turno.dispersion_id
    return {
        't': turno, 'pasos': pasos, 'actual': actual, 'formularios': formularios, 'archivos': archivos,
        'editable': editable, 'empezo': timezone.now() >= turno.inicio,
        'ajuste': AjusteForm(auto_id=f'id_{turno.pk}_ajuste_%s',
                             initial={**HorarioForm.de_turno(turno), 'recibe': turno.neto}) if editable else None,
        'repite': svc.turnos_recientes(turno.empleado, timezone.localtime(turno.inicio).date())
        >= svc.REPETICIONES_ALERTA,
    }


@_con_permiso
@require_http_methods(['GET', 'POST'])
def evento(request, pk):
    cot = get_object_or_404(Cotizacion.objects.select_related('cliente'), pk=pk)
    inicial = {'fecha': cot.fecha_evento, 'entrada': cot.hora_inicio, 'salida': cot.hora_fin,
               'empleado': request.GET.get('persona')}
    form = TurnoForm(request.POST or None, initial=inicial)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        try:
            turno = TurnoEvento(cotizacion=cot, empleado=d['empleado'], actividad=d['actividad'],
                                inicio=d['inicio'], fin=d['fin'], salario_diario=_salario(d, d['actividad']))
            svc.guardar_turno(turno, request.user)
        except ValidationError as e:
            form.add_error(None, e)
        else:
            messages.success(request, f'{turno.empleado.nombre} quedó en COT-{cot.pk:03d}. Abajo está su siguiente paso.')
            return redirect(f'{request.path}#turno-{turno.pk}')
    hoy = timezone.localdate()
    turnos = list(cot.turnos.exclude(estado='CANCELADO').select_related('empleado', 'dispersion', 'cotizacion'))
    return _render(
        request, 'evento', f'Personal de COT-{cot.pk:03d}', cot=cot, form=form,
        tarjetas=[_tarjeta(t, hoy) for t in turnos], hay_personas=form.fields['empleado'].queryset.exists(),
        recibe=sum((t.neto for t in turnos), svc.CERO), cuotas=sum((t.cuotas for t in turnos), svc.CERO),
        costo=sum((t.costo for t in turnos), svc.CERO), admite=cot.estado in svc.ESTADOS_EVENTO,
        por_enviar={clave: sum(1 for t in turnos if t.estado == 'ACTIVO' or t.alta_presentada
                               for p in svc.pasos(t, hoy) if p.clave == clave and p.posible and not p.hecho)
                    for clave in ('alta', 'baja', 'cfdi')})


def _salario(datos, actividad):
    if datos.get('recibe'):
        return svc.salario_para_recibir(datos['recibe'], actividad, datos['inicio'], datos['fin'])
    valores = ValoresEventuales.vigentes(datos['fecha'])
    if valores is None:
        raise ValidationError('Primero captura los valores del año (salario mínimo y UMA).')
    return svc.salario_minimo(actividad, valores)


EVIDENCIAS = {
    'alta': (svc.registrar_alta, 'Alta registrada.'), 'contrato': (svc.registrar_contrato, 'Contrato registrado.'),
    'baja': (svc.registrar_baja, 'Baja registrada.'), 'cfdi': (svc.registrar_cfdi, 'CFDI registrado.'),
}
AVISO_CONTADOR = {'enviar-alta': 'alta', 'enviar-baja': 'baja', 'enviar-cfdi': 'cfdi'}


@_con_permiso
@require_POST
def accion_turno(request, pk, accion):
    turno = get_object_or_404(TurnoEvento.objects.select_related('empleado', 'cotizacion', 'dispersion'), pk=pk)
    destino = reverse('eventuales:evento', args=[turno.cotizacion_id]) + f'#turno-{turno.pk}'
    try:
        if accion in EVIDENCIAS:
            registrar, mensaje = EVIDENCIAS[accion]
            form = EvidenciaForm(request.POST, request.FILES, cfdi=accion == 'cfdi', prefijo=f'{accion}_{turno.pk}')
            if not form.is_valid():
                _errores_form(request, form)
                return redirect(destino)
            registrar(turno, request.user, form.cleaned_data['fecha'], form.cleaned_data['archivo'])
        elif accion in ('asistencia', 'ajuste'):
            form = (AsistenciaForm if accion == 'asistencia' else AjusteForm)(request.POST)
            if not form.is_valid():
                _errores_form(request, form)
                return redirect(destino)
            d = form.cleaned_data
            if accion == 'asistencia':
                svc.confirmar_asistencia(turno, request.user, d['inicio'], d['fin'], d['isr'])
                mensaje = 'Asistencia confirmada. Ya se le puede pagar.'
            else:
                turno.inicio, turno.fin = d['inicio'], d['fin']
                if d['recibe'] != turno.neto:
                    turno.salario_diario = _salario(d, turno.actividad)
                turno.asistencia_confirmada = False  # con otro horario, la asistencia se confirma otra vez
                svc.guardar_turno(turno, request.user)
                mensaje = 'Cambio guardado.'
        elif accion == 'falta':
            svc.marcar_no_asistio(turno, request.user)
            mensaje = 'Quedó como «No asistió»: no se le paga.'
        elif accion == 'cancelar':
            svc.cancelar_turno(turno, request.user)
            mensaje = f'{turno.empleado.nombre} ya no está en este servicio.'
        elif accion in AVISO_CONTADOR:
            clave = AVISO_CONTADOR[accion]
            hoy = timezone.localdate()
            juntos = [t for t in turno.cotizacion.turnos.exclude(estado='CANCELADO').select_related(
                'empleado', 'cotizacion', 'dispersion')
                if any(p.clave == clave and p.posible and not p.hecho for p in svc.pasos(t, hoy))]
            if not juntos:
                raise ValidationError('No hay nadie pendiente de ese trámite en este servicio.')
            nombre = svc.enviar_al_contador(juntos, clave.upper())
            mensaje = f'Correo enviado a {nombre} con {len(juntos)} persona(s).'
        else:
            raise Http404
    except ValidationError as e:
        _errores(request, e)
    else:
        messages.success(request, mensaje)
    return redirect(destino)


@_con_permiso
@require_GET
def documento(request, pk, tipo):
    turno = get_object_or_404(TurnoEvento.objects.select_related('empleado', 'cotizacion', 'dispersion'), pk=pk)
    generar = {'contrato': svc.pdf_contrato, 'recibo': svc.pdf_recibo}.get(tipo)
    if generar is None:
        raise Http404
    try:
        contenido, nombre = generar(turno, request)
    except ValidationError as e:
        _errores(request, e)
        return redirect('eventuales:evento', pk=turno.cotizacion_id)
    respuesta = HttpResponse(contenido, content_type='application/pdf')
    respuesta['Content-Disposition'] = f'inline; filename="{nombre}"'
    return respuesta


@_con_permiso
@require_http_methods(['GET', 'POST'])
def persona(request, pk=None):
    empleado = get_object_or_404(Empleado, pk=pk, contratacion='EVENTUAL') if pk else None
    evento_id = request.GET.get('evento', '')
    form = PersonaForm(request.POST or None, instance=empleado, initial={} if pk else {'puesto': 'STAFF',
                                                                                     'estado': 'Yucatán'})
    if request.method == 'POST' and form.is_valid():
        empleado = svc.guardar_persona(form.save(commit=False), request.user)
        faltan = svc.datos_faltantes(empleado)
        if faltan:
            messages.warning(request, f'Guardado. Todavía falta: {", ".join(faltan)}.')
        else:
            messages.success(request, f'{empleado.nombre} tiene todos sus datos.')
        if evento_id.isdigit():
            return redirect(reverse('eventuales:evento', args=[evento_id]) + f'?persona={empleado.pk}')
        return redirect('eventuales:inicio')
    return _render(request, 'persona', empleado.nombre if empleado else 'Nueva persona', form=form,
                   empleado=empleado, faltan=svc.datos_faltantes(empleado) if empleado else [])


@_solo_direccion
@require_http_methods(['GET', 'POST'])
def pagos(request):
    if request.method == 'POST':
        try:
            cuenta = svc.cuentas_de_pago().filter(pk=request.POST.get('cuenta') or 0).first()
            if cuenta is None:
                raise ValidationError('Elige la cuenta de la que sale el dinero.')
            elegidos = svc.turnos_por_pagar().filter(pk__in=[i for i in request.POST.getlist('turno') if i.isdigit()])
            dispersion = svc.preparar_dispersion(list(elegidos), cuenta, request.user)
        except ValidationError as e:
            _errores(request, e)
        else:
            return redirect('eventuales:pago', pk=dispersion.pk)
    sugerida = svc.cuenta_sugerida()
    return _render(
        request, 'pagos', 'Pagar en BBVA',
        turnos=[{'t': t, 'sin_clabe': 'CLABE' in svc.datos_faltantes(t.empleado)} for t in svc.turnos_por_pagar()],
        total=svc.total_por_pagar(), cuentas=svc.cuentas_de_pago(), sugerida=sugerida.pk if sugerida else None,
        dispersiones=DispersionEventual.objects.exclude(estado='CANCELADA').prefetch_related('turnos')[:20])


@_solo_direccion
@require_http_methods(['GET', 'POST'])
def pago(request, pk):
    dispersion = get_object_or_404(DispersionEventual.objects.select_related('cuenta_bancaria'), pk=pk)
    form = PagoForm(request.POST or None, request.FILES or None)
    if request.method == 'POST':
        try:
            if 'cancelar' in request.POST:
                svc.cancelar_dispersion(dispersion, request.user)
                messages.success(request, 'Pago cancelado. Las personas quedaron otra vez por pagar.')
                return redirect('eventuales:pagos')
            if form.is_valid():
                d = form.cleaned_data
                svc.registrar_pago(dispersion, request.user, fecha=d['fecha_pago'], cargos=d['cargos'],
                                   referencia=d['referencia'], comprobante=d['comprobante'])
                messages.success(request, 'Pago registrado y contabilizado. Falta la baja del IMSS y el CFDI de '
                                          'nómina de cada persona.')
                return redirect('eventuales:pago', pk=pk)
        except ValidationError as e:
            _errores(request, e)
            dispersion.refresh_from_db()
    from contabilidad.signals import poliza_de_nomina

    turnos = list(dispersion.turnos.select_related('empleado', 'cotizacion').order_by('empleado__nombre'))
    return _render(request, 'pago', dispersion.folio, d=dispersion, form=form, turnos=turnos,
                   poliza=poliza_de_nomina(dispersion), comprobante=url_descarga(dispersion, 'comprobante'),
                   eventos=sorted({t.cotizacion_id for t in turnos}))


@_solo_direccion
@require_GET
def pago_excel(request, pk):
    d = get_object_or_404(DispersionEventual, pk=pk)
    filas = [(n, t.empleado.nombre_para_documentos, t.empleado.banco, t.empleado.clabe, t.neto,
              f'NOMINA COT-{t.cotizacion_id:03d}')
             for n, t in enumerate(d.turnos.select_related('empleado').order_by('empleado__nombre'), 1)]
    respuesta = respuesta_excel(f'Dispersión {d.folio}', [
        ('Dispersión', ['No.', 'Nombre', 'Banco', 'CLABE', 'Importe', 'Concepto'], filas)],
        nombre_archivo('Dispersion', d.folio, extension='xlsx'))
    respuesta['Cache-Control'] = 'private, no-store'
    return respuesta


@_solo_direccion
@require_http_methods(['GET', 'POST'])
def cuotas(request):
    svc.actualizar_cuotas()
    con_error = None
    if request.method == 'POST':
        cuota = get_object_or_404(CuotaEventual, pk=request.POST.get('cuota') or 0)
        try:
            if 'cancelar' in request.POST:
                svc.cancelar_pago_cuota(cuota, request.user)
                messages.success(request, 'Pago cancelado: la cuota volvió a quedar por pagar.')
                return redirect('eventuales:cuotas')
            form = CuotaForm(request.POST, request.FILES, auto_id=f'id_{cuota.pk}_%s')
            if form.is_valid():
                d = form.cleaned_data
                svc.pagar_cuota(cuota, request.user, importe=d['importe'], fecha=d['fecha'], cuenta=d['cuenta'],
                                comprobante=d['comprobante'])
                messages.success(request, 'Pago registrado y contabilizado.')
                return redirect('eventuales:cuotas')
            con_error = (cuota.pk, form)
        except ValidationError as e:
            _errores(request, e)
    sugerida = svc.cuenta_sugerida()
    hoy = timezone.localdate()
    pendientes = []
    for c in CuotaEventual.objects.filter(estado='PENDIENTE', estimado__gt=0).order_by('anio', 'mes', 'tipo'):
        limite = svc.limite_cuota(c)
        form = con_error[1] if con_error and con_error[0] == c.pk else CuotaForm(
            auto_id=f'id_{c.pk}_%s', initial={'cuenta': sugerida})
        pendientes.append({'c': c, 'form': form, 'limite': limite, 'abierta': bool(con_error and con_error[0] == c.pk),
                           'tono': 'error' if limite < hoy else 'alerta' if limite <= hoy + timedelta(days=5)
                           else 'info'})
    return _render(request, 'cuotas', 'Cuotas', pendientes=pendientes, pagadas=[
        {'c': c, 'url': url_descarga(c, 'comprobante')} for c in CuotaEventual.objects.filter(estado='PAGADA')[:24]])
