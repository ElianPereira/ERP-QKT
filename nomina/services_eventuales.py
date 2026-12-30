"""
Personal eventual de eventos: del «necesito a alguien el sábado» al CFDI de nómina.

Cada persona en un evento (`TurnoEvento`) avanza por siete pasos. `pasos()` es la fuente única de qué falta,
qué se puede hacer ya y qué es urgente: la usan las pantallas y el aviso diario.

Reglas que no se negocian en pantalla:
- Nadie gana menos del salario mínimo de su actividad.
- A un empleado fijo no se le contrata como eventual: su evento es jornada, horas extra o descanso trabajado.
- Pagar exige asistencia confirmada; si la póliza no puede asentarse, el pago no queda registrado.
- Lo pagado no se edita. Se cancela el pago (y su póliza), se corrige y se vuelve a pagar.
"""
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core_erp.impuestos import centavos

from . import validadores
from .calculo_eventuales import CERO, calcular, mover_habiles
from .models import CuotaEventual, DispersionEventual, Empleado, TurnoEvento, ValoresEventuales

logger = logging.getLogger(__name__)

ESTADOS_EVENTO = ('CONFIRMADA', 'EJECUTADA', 'CERRADA')
DIAS_BAJA = 5                 # hábiles para presentar la baja (y el alta, aunque aquí se exige antes)
REPETICIONES_ALERTA = 6       # turnos de la misma persona en 60 días: ya parece una relación permanente
DIA_PAGO_CUOTAS = 17
CLAVE_PENDIENTE = 'eventual'


# --- Datos de la persona -------------------------------------------------------------------------

def datos_faltantes(empleado) -> list:
    """Lo que falta para contratarla, darla de alta, pagarle y timbrar. Nunca devuelve el dato, solo su nombre."""
    e = empleado
    revisiones = [
        ('nombre legal', bool(e.nombre_legal)), ('CURP', _valido(e.curp, validadores.validar_curp)),
        ('NSS', _valido(e.nss, validadores.validar_nss)), ('RFC', _valido(e.rfc, validadores.validar_rfc)),
        ('CLABE', _valido(e.clabe, validadores.validar_clabe)), ('domicilio completo', bool(e.domicilio_completo)),
        ('identificación', bool(e.identificacion_texto)),
    ]
    return [nombre for nombre, listo in revisiones if not listo]


def _valido(valor, validador) -> bool:
    try:
        validador(valor or '')
    except ValidationError:
        return False
    return True


def salario_minimo(actividad, valores) -> Decimal:
    return valores.salario_minimo_velador if actividad == 'SEGURIDAD' else valores.salario_minimo


def salario_para_recibir(objetivo, actividad, inicio, fin):
    """Salario del día que hace llegar a la persona `objetivo` pesos (sin ISR), o el centavo siguiente."""
    valores = ValoresEventuales.vigentes(timezone.localtime(inicio).date())
    if valores is None:
        raise ValidationError('Primero captura los valores del año (salario mínimo y UMA).')
    minimo = salario_minimo(actividad, valores)
    con_minimo = calcular(minimo, inicio, fin, valores).neto
    if objetivo < con_minimo:
        raise ValidationError(f'Lo mínimo que debe recibir por ese turno son ${con_minimo:,.2f}.')
    salario = centavos(minimo * objetivo / con_minimo)
    while calcular(salario, inicio, fin, valores).neto < objetivo:
        salario += Decimal('0.01')
    while salario > minimo and calcular(salario - Decimal('0.01'), inicio, fin, valores).neto >= objetivo:
        salario -= Decimal('0.01')
    return salario


def turnos_recientes(empleado, fecha: date) -> int:
    return TurnoEvento.objects.filter(
        empleado=empleado, estado='ACTIVO', inicio__date__gt=fecha - timedelta(days=60),
        inicio__date__lte=fecha).count()


@transaction.atomic
def guardar_persona(empleado, usuario):
    """Alta o cambio de una persona eventual; al completar sus datos se cierra el aviso que los pedía."""
    if empleado.pk is None:
        empleado.created_by = usuario
    empleado.contratacion, empleado.updated_by = 'EVENTUAL', usuario
    empleado.save()
    if not datos_faltantes(empleado):
        for turno in empleado.turnos.filter(estado='ACTIVO', alta_presentada__isnull=True):
            _cerrar_pendientes(turno, usuario)
    return empleado


# --- Turno ---------------------------------------------------------------------------------------

CAMPOS_CALCULO = {
    'jornada': 'jornada', 'horas': 'horas', 'horas_extra': 'horas_extra', 'dias_imss': 'dias_imss',
    'salario_base': 'salario_base', 'salario': 'salario', 'descanso': 'descanso',
    'prima_dominical': 'prima_dominical', 'extra': 'extra', 'prestaciones': 'prestaciones', 'isr': 'isr',
    'neto': 'neto', 'imss': 'imss', 'rcv_infonavit': 'rcv_infonavit', 'impuesto_estatal': 'impuesto_estatal',
    'costo': 'costo',
}


def recalcular(turno):
    """Llena los importes del turno (sin guardar)."""
    fecha = timezone.localtime(turno.inicio).date()
    valores = ValoresEventuales.vigentes(fecha)
    if valores is None:
        raise ValidationError('Primero captura los valores del año (salario mínimo y UMA).')
    minimo = salario_minimo(turno.actividad, valores)
    if turno.salario_diario < minimo:
        raise ValidationError(f'El salario del día no puede ser menor a ${minimo:,.2f}, el mínimo de esta actividad.')
    calculo = calcular(turno.salario_diario, turno.inicio, turno.fin, valores, isr=turno.isr,
                       asistio=turno.estado != 'NO_ASISTIO')
    for campo, atributo in CAMPOS_CALCULO.items():
        setattr(turno, campo, getattr(calculo, atributo))
    return calculo


def _exigir_editable(turno):
    if turno.estado == 'CANCELADO':
        raise ValidationError('Este turno está cancelado.')
    if turno.dispersion_id:
        raise ValidationError('Este turno ya está en un pago. Cancela primero ese pago.')


@transaction.atomic
def guardar_turno(turno, usuario):
    """Alta o cambio de horario, salario o ISR. Valida y recalcula."""
    nuevo = turno.pk is None
    if not nuevo:
        _exigir_editable(TurnoEvento.objects.select_for_update().get(pk=turno.pk))
    if turno.cotizacion.estado not in ESTADOS_EVENTO:
        raise ValidationError('Solo se asigna personal a una venta confirmada.')
    if turno.empleado.contratacion != 'EVENTUAL':
        raise ValidationError(
            f'{turno.empleado.nombre} es empleado fijo. Su trabajo en un evento o pasadía es parte de su jornada, horas extra '
            'o descanso trabajado: no se le contrata aparte.')
    entrada = timezone.localtime(turno.inicio).date()
    ultimo = turno.cotizacion.fecha_salida or turno.cotizacion.fecha_evento
    if not turno.cotizacion.fecha_evento - timedelta(days=3) <= entrada <= ultimo + timedelta(days=3):
        raise ValidationError('La fecha del turno está muy lejos de la fecha del servicio. Revísala.')
    otros = TurnoEvento.objects.filter(empleado=turno.empleado).exclude(estado='CANCELADO').exclude(pk=turno.pk)
    if otros.filter(cotizacion=turno.cotizacion).exists():
        raise ValidationError(f'{turno.empleado.nombre} ya está en este servicio.')
    if otros.filter(inicio__lt=turno.fin, fin__gt=turno.inicio).exists():
        raise ValidationError(f'{turno.empleado.nombre} ya tiene otro turno a esa hora.')
    recalcular(turno)
    if nuevo:
        turno.created_by = usuario
    turno.updated_by = usuario
    turno.save()
    return turno


@transaction.atomic
def cancelar_turno(turno, usuario):
    turno = TurnoEvento.objects.select_for_update().get(pk=turno.pk)
    _exigir_editable(turno)
    if turno.alta_presentada and not turno.baja_presentada:
        raise ValidationError('Ya presentaste su alta en el IMSS. Si no vino, marca «No asistió» para que también '
                              'quede su baja.')
    turno.estado, turno.updated_by = 'CANCELADO', usuario
    turno.save()
    _cerrar_pendientes(turno, usuario)


# --- Pasos ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Paso:
    clave: str
    nombre: str
    hecho: bool
    posible: bool           # ya se puede hacer
    limite: date = None     # hasta cuándo, si tiene fecha
    detalle: str = ''


def pasos(turno, hoy=None) -> list:
    hoy = hoy or timezone.localdate()
    entrada, salida = (timezone.localtime(m).date() for m in (turno.inicio, turno.fin))
    faltan = datos_faltantes(turno.empleado)
    completos = not faltan
    termino = timezone.now() >= turno.fin
    todos = [
        Paso('datos', 'Datos', completos, True, mover_habiles(entrada, -2),
             '' if completos else 'Falta: ' + ', '.join(faltan) + '.'),
        Paso('alta', 'Alta IMSS', bool(turno.alta_presentada), completos, mover_habiles(entrada, -1)),
        Paso('contrato', 'Contrato', bool(turno.contrato_firmado), completos, entrada),
        Paso('asistencia', 'Asistencia', turno.asistencia_confirmada or turno.estado == 'NO_ASISTIO', termino, salida),
        Paso('pago', 'Pago BBVA', turno.pagado, turno.asistencia_confirmada, salida + timedelta(days=1)),
        Paso('baja', 'Baja IMSS', bool(turno.baja_presentada), bool(turno.alta_presentada) and termino,
             mover_habiles(salida, DIAS_BAJA)),
        Paso('cfdi', 'CFDI', bool(turno.cfdi_fecha), turno.pagado, mover_habiles(salida, 3)),
    ]
    if turno.estado == 'NO_ASISTIO':
        claves = ('alta', 'asistencia', 'baja') if turno.alta_presentada else ('asistencia',)
        return [p for p in todos if p.clave in claves]
    return todos


def siguiente(turno, hoy=None):
    """El paso que toca, o None si no hay nada que hacer todavía."""
    return next((p for p in pasos(turno, hoy) if not p.hecho and p.posible), None)


def tono(paso, hoy=None) -> str:
    """error = se pasó la fecha; alerta = es hoy; info = a tiempo."""
    hoy = hoy or timezone.localdate()
    if paso.limite is None or paso.limite > hoy:
        return 'info'
    return 'error' if paso.limite < hoy else 'alerta'


def turnos_abiertos(hoy=None):
    """Turnos con algo por hacer, lo más urgente primero: [(turno, paso)]."""
    qs = (TurnoEvento.objects.exclude(estado='CANCELADO')
          .filter(Q(estado='ACTIVO', cfdi_fecha__isnull=True) | Q(baja_presentada__isnull=True))
          .select_related('empleado', 'cotizacion', 'dispersion'))
    filas = [(t, siguiente(t, hoy)) for t in qs]
    return sorted((f for f in filas if f[1]), key=lambda f: (f[1].limite or date.max, f[0].inicio))


def _registrar(turno, usuario, permitido, **cambios):
    with transaction.atomic():
        actual = TurnoEvento.objects.select_for_update().get(pk=turno.pk)
        if actual.estado == 'CANCELADO':
            raise ValidationError('Este turno está cancelado.')
        error = permitido(actual)
        if error:
            raise ValidationError(error)
        for campo, valor in cambios.items():
            if valor:
                setattr(actual, campo, valor)
        actual.updated_by = usuario
        actual.save()
    _cerrar_pendientes(actual, usuario)
    return actual


def _fecha_valida(fecha):
    if fecha > timezone.localdate():
        raise ValidationError('La fecha no puede ser futura: regístralo cuando ya esté hecho.')
    return fecha


def registrar_contrato(turno, usuario, fecha, archivo=None):
    return _registrar(turno, usuario, lambda t: '', contrato_firmado=_fecha_valida(fecha), contrato_archivo=archivo)


def registrar_alta(turno, usuario, fecha, archivo=None):
    def revisar(t):
        faltan = [d for d in datos_faltantes(t.empleado) if d in ('CURP', 'NSS')]
        return f'Sin {" ni ".join(faltan)} el IMSS no recibe el alta.' if faltan else ''
    return _registrar(turno, usuario, revisar, alta_presentada=_fecha_valida(fecha), alta_acuse=archivo)


def registrar_baja(turno, usuario, fecha, archivo=None):
    salida = timezone.localtime(turno.fin).date()

    def revisar(t):
        if not t.alta_presentada:
            return 'No hay un alta que dar de baja.'
        return 'La baja se presenta cuando ya terminó su turno.' if fecha < salida else ''
    return _registrar(turno, usuario, revisar, baja_presentada=_fecha_valida(fecha), baja_acuse=archivo)


def registrar_cfdi(turno, usuario, fecha, archivo=None):
    return _registrar(turno, usuario, lambda t: '' if t.pagado else 'Primero registra su pago.',
                      cfdi_fecha=_fecha_valida(fecha), cfdi_archivo=archivo)


@transaction.atomic
def confirmar_asistencia(turno, usuario, inicio, fin, isr=CERO):
    """Horario real: recalcula el pago con las horas que de verdad trabajó."""
    turno = TurnoEvento.objects.select_for_update().select_related('empleado', 'cotizacion').get(pk=turno.pk)
    if fin > timezone.now():
        raise ValidationError('Todavía no termina el turno.')
    turno.inicio, turno.fin, turno.isr = inicio, fin, isr or CERO
    turno.estado, turno.asistencia_confirmada = 'ACTIVO', True
    guardar_turno(turno, usuario)
    _cerrar_pendientes(turno, usuario)
    return turno


@transaction.atomic
def marcar_no_asistio(turno, usuario):
    turno = TurnoEvento.objects.select_for_update().select_related('empleado', 'cotizacion').get(pk=turno.pk)
    _exigir_editable(turno)
    if timezone.now() < turno.inicio:
        raise ValidationError('El turno todavía no empieza. Si ya no va a venir, cancélalo.')
    turno.estado, turno.asistencia_confirmada, turno.isr, turno.updated_by = 'NO_ASISTIO', False, CERO, usuario
    recalcular(turno)
    if not turno.alta_presentada:
        turno.imss = turno.rcv_infonavit = turno.costo = CERO
    turno.save()
    _cerrar_pendientes(turno, usuario)
    return turno


# --- Pago por BBVA -------------------------------------------------------------------------------

def _solo_direccion(usuario):
    if not getattr(usuario, 'is_superuser', False):
        raise PermissionDenied('Solo Dirección registra pagos.')


def turnos_por_pagar():
    return (TurnoEvento.objects.filter(estado='ACTIVO', asistencia_confirmada=True, dispersion__isnull=True)
            .select_related('empleado', 'cotizacion').order_by('inicio', 'id'))


def cuentas_de_pago():
    from contabilidad.models import CuentaBancaria

    return CuentaBancaria.objects.filter(activa=True, cuenta_contable__isnull=False)


def cuenta_sugerida():
    from contabilidad.models import CuentaBancaria, UnidadNegocio

    unidad = UnidadNegocio.objects.filter(clave='QUINTA').first()
    return CuentaBancaria.pagadora(unidad.pk) if unidad else None


@transaction.atomic
def preparar_dispersion(turnos, cuenta, usuario):
    _solo_direccion(usuario)
    ids = {t.pk for t in turnos}
    if not ids:
        raise ValidationError('Elige al menos a una persona.')
    turnos = list(TurnoEvento.objects.select_for_update().filter(
        pk__in=ids, estado='ACTIVO', asistencia_confirmada=True, dispersion__isnull=True))
    if len(turnos) != len(ids):
        raise ValidationError('Alguno de esos turnos ya está en otro pago. Vuelve a elegir.')
    sin_clabe = [t.empleado.nombre for t in turnos if 'CLABE' in datos_faltantes(t.empleado)]
    if sin_clabe:
        raise ValidationError(f'Falta una CLABE válida de: {", ".join(sin_clabe)}.')
    dispersion = DispersionEventual.objects.create(
        cuenta_bancaria=cuenta, total=sum((t.neto for t in turnos), CERO), created_by=usuario, updated_by=usuario)
    TurnoEvento.objects.filter(pk__in=ids).update(dispersion=dispersion, updated_at=timezone.now())
    return dispersion


@transaction.atomic
def registrar_pago(dispersion, usuario, *, fecha, cargos='UNO', referencia='', comprobante=None):
    from contabilidad.signals import poliza_de_nomina

    _solo_direccion(usuario)
    d = DispersionEventual.objects.select_for_update().get(pk=dispersion.pk)
    if d.estado != 'PREPARADA':
        raise ValidationError('Este pago ya no está pendiente.')
    d.estado, d.fecha_pago, d.cargos = 'PAGADA', _fecha_valida(fecha), cargos
    d.referencia, d.pagada_por, d.updated_by = referencia.strip()[:60], usuario, usuario
    if comprobante:
        d.comprobante = comprobante
    d.save()  # la señal de contabilidad asienta la póliza
    if poliza_de_nomina(d) is None:
        raise ValidationError('No se pudo asentar la póliza, así que el pago no quedó registrado. Revisa en '
                              'Contabilidad → Configuración las cuentas de personal eventual.')
    for turno in d.turnos.all():
        transaction.on_commit(lambda t=turno: _cerrar_pendientes(t, usuario))
    return d


def _exigir_sin_conciliar(poliza):
    from contabilidad.models import MovimientoEstadoCuenta

    if poliza and MovimientoEstadoCuenta.objects.filter(movimiento_contable__poliza=poliza).exists():
        raise ValidationError('Ese pago ya está ligado al estado de cuenta del banco. Desliga primero ese renglón.')


@transaction.atomic
def cancelar_dispersion(dispersion, usuario):
    """Libera a las personas para volver a pagarles. Si ya estaba pagada, cancela también la póliza."""
    from contabilidad.signals import poliza_de_nomina

    _solo_direccion(usuario)
    d = DispersionEventual.objects.select_for_update().get(pk=dispersion.pk)
    if d.estado == 'CANCELADA':
        raise ValidationError('Este pago ya estaba cancelado.')
    if d.turnos.filter(cfdi_fecha__isnull=False).exists():
        raise ValidationError('Ya hay CFDI de nómina de este pago. Pide al contador que lo cancele antes.')
    _exigir_sin_conciliar(poliza_de_nomina(d))
    d.estado, d.updated_by = 'CANCELADA', usuario
    d.save()  # la señal cancela la póliza
    d.turnos.update(dispersion=None, updated_at=timezone.now())
    return d


# --- Cuotas --------------------------------------------------------------------------------------

def _periodo(tipo, fecha: date):
    """(año, mes) de la cuota; el bimestre se identifica con su segundo mes."""
    return fecha.year, fecha.month + fecha.month % 2 if tipo == 'RCV' else fecha.month


def limite_cuota(cuota) -> date:
    """Día 17 del mes siguiente, o el siguiente hábil."""
    anio, mes = (cuota.anio + 1, 1) if cuota.mes == 12 else (cuota.anio, cuota.mes + 1)
    return mover_habiles(date(anio, mes, DIA_PAGO_CUOTAS) - timedelta(days=1), 1)


@transaction.atomic
def actualizar_cuotas(hoy=None):
    """Recalcula el estimado de cada cuota por pagar con los turnos que ya pasaron. Lo pagado no se toca."""
    hoy = hoy or timezone.localdate()
    campos = {'IMSS': 'imss', 'RCV': 'rcv_infonavit', 'ESTATAL': 'impuesto_estatal'}
    sumas = {}
    for turno in TurnoEvento.objects.exclude(estado='CANCELADO').filter(inicio__date__lte=hoy):
        fecha = timezone.localtime(turno.inicio).date()
        for tipo, campo in campos.items():
            if tipo != 'ESTATAL' and not turno.alta_presentada:
                continue  # sin alta no hay cuota que pagar (y es un problema mayor, que avisa el paso)
            clave = (tipo, *_periodo(tipo, fecha))
            sumas[clave] = sumas.get(clave, CERO) + getattr(turno, campo)
    for (tipo, anio, mes), estimado in sumas.items():
        if estimado:
            cuota, nueva = CuotaEventual.objects.get_or_create(
                tipo=tipo, anio=anio, mes=mes, defaults={'estimado': estimado})
            if not nueva and cuota.estado == 'PENDIENTE' and cuota.estimado != estimado:
                CuotaEventual.objects.filter(pk=cuota.pk).update(estimado=estimado, updated_at=timezone.now())
    for cuota in CuotaEventual.objects.filter(estado='PENDIENTE'):
        if not sumas.get((cuota.tipo, cuota.anio, cuota.mes)):
            CuotaEventual.objects.filter(pk=cuota.pk).update(estimado=CERO)


@transaction.atomic
def pagar_cuota(cuota, usuario, *, importe, fecha, cuenta, comprobante=None):
    from contabilidad.signals import poliza_de_nomina

    _solo_direccion(usuario)
    c = CuotaEventual.objects.select_for_update().get(pk=cuota.pk)
    if c.estado != 'PENDIENTE':
        raise ValidationError('Esta cuota ya está pagada.')
    if importe <= 0:
        raise ValidationError('El importe debe ser mayor que cero.')
    c.estado, c.importe, c.fecha_pago = 'PAGADA', centavos(importe), _fecha_valida(fecha)
    c.cuenta_bancaria, c.updated_by = cuenta, usuario
    if comprobante:
        c.comprobante = comprobante
    c.save()
    if poliza_de_nomina(c) is None:
        raise ValidationError('No se pudo asentar la póliza, así que el pago no quedó registrado. Revisa en '
                              'Contabilidad → Configuración las cuentas de personal eventual.')
    transaction.on_commit(lambda: _cerrar_pendientes(c, usuario))
    return c


@transaction.atomic
def cancelar_pago_cuota(cuota, usuario):
    from contabilidad.signals import poliza_de_nomina

    _solo_direccion(usuario)
    c = CuotaEventual.objects.select_for_update().get(pk=cuota.pk)
    if c.estado != 'PAGADA':
        raise ValidationError('Esta cuota no está pagada.')
    _exigir_sin_conciliar(poliza_de_nomina(c))
    c.estado, c.importe, c.fecha_pago, c.updated_by = 'PENDIENTE', None, None, usuario
    c.save()
    return c


# --- Costo del evento ----------------------------------------------------------------------------

def costo_personal(cotizacion) -> Decimal:
    """Lo que cuesta el personal eventual de una venta: pago más cuotas estimadas."""
    return sum((t.costo for t in cotizacion.turnos.all() if t.estado != 'CANCELADO'), CERO)


# --- Contador ------------------------------------------------------------------------------------

def enviar_al_contador(turnos, asunto_de):
    """Correo con la lista en Excel. `asunto_de`: 'ALTA', 'BAJA' o 'CFDI'. Los datos personales van solo en el
    adjunto y no quedan en la bitácora de comunicaciones ni en los logs."""
    from io import BytesIO

    from core_erp.excel import libro_excel
    from facturacion.models import ConfiguracionContador

    contador = ConfiguracionContador.get_activo()
    if contador is None:
        raise ValidationError('No hay un contador activo. Captúralo en Facturación → Contador.')
    textos = {
        'ALTA': ('Alta en el IMSS', 'Por favor presenta el ALTA de estas personas antes de su primer turno y mándame '
                                    'los acuses. Después, la baja con la fecha de su último día.'),
        'BAJA': ('Baja en el IMSS', 'Ya terminaron su turno. Por favor presenta su BAJA con la fecha indicada y '
                                    'mándame los acuses.'),
        'CFDI': ('CFDI de nómina', 'Ya se les pagó. Por favor timbra su CFDI de nómina con este desglose y mándame '
                                   'los archivos.'),
    }
    titulo, cuerpo = textos[asunto_de]
    encabezados, filas = tabla_contador(turnos)
    archivo = BytesIO()
    libro_excel(titulo, [(titulo, encabezados, filas)]).save(archivo)
    correo = EmailMessage(
        subject=f'{titulo}: {len(filas)} persona(s) para Quinta Ko\'ox Tanil',
        body=f'Hola {contador.nombre}:\n\n{cuerpo}\n\nEl detalle va en el archivo adjunto.\n\nQuinta Ko\'ox Tanil',
        from_email=settings.ERP_EMAIL_REMITENTE_NOTIFICACIONES, to=[contador.email])
    correo.attach(f'QKT_{titulo.replace(" ", "-")}_{timezone.localdate():%Y%m%d}.xlsx', archivo.getvalue(),
                  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    try:
        correo.send()
    except Exception as e:
        logger.exception('Personal eventual: no salió el correo al contador')
        raise ValidationError('No se pudo enviar el correo. Inténtalo de nuevo en unos minutos.') from e
    return contador.nombre


def tabla_contador(turnos):
    encabezados = ['Nombre', 'CURP', 'NSS', 'RFC', 'C.P.', 'Actividad', 'Servicio', 'Fecha de alta', 'Fecha de baja',
                   'Entrada', 'Salida', 'Salario base (SBC)', 'Salario', 'Descanso', 'Prima dominical', 'Horas extra',
                   'Pago horas extra', 'Aguinaldo y vacaciones', 'ISR', 'Neto', 'Fecha de pago']
    filas = []
    for t in turnos:
        e, entrada, salida = t.empleado, timezone.localtime(t.inicio), timezone.localtime(t.fin)
        filas.append([
            e.nombre_para_documentos, e.curp, e.nss, e.rfc, e.codigo_postal, t.get_actividad_display(),
            f'COT-{t.cotizacion_id:03d}', entrada.date(), salida.date(), f'{entrada:%d/%m/%Y %H:%M}',
            f'{salida:%d/%m/%Y %H:%M}', t.salario_base, t.salario, t.descanso, t.prima_dominical, str(t.horas_extra),
            t.extra, t.prestaciones, t.isr, t.neto, t.dispersion.fecha_pago if t.pagado else None])
    return encabezados, filas


# --- Avisos --------------------------------------------------------------------------------------

def _cerrar_pendientes(obj, usuario=None):
    from comunicacion.services_pendientes import resolver_de_objeto

    try:
        resolver_de_objeto(obj, usuario)
    except Exception:
        logger.exception('Personal eventual: no se pudieron cerrar los pendientes de %s', obj.pk)


AVISOS = {
    'datos': 'Completa los datos de {}', 'contrato': 'Firma el contrato de {}',
    'alta': 'Presenta el alta en el IMSS de {}', 'asistencia': 'Confirma si trabajó {}',
    'pago': 'Págale a {}', 'baja': 'Presenta la baja en el IMSS de {}', 'cfdi': 'Falta el CFDI de nómina de {}',
}


def revisar(hoy=None) -> dict:
    """Tarea diaria: un pendiente a Dirección por cada paso que ya toca (urgente si arriesga a la persona o el
    plazo legal) y por cada cuota a 5 días de vencer. Una vez por paso."""
    from comunicacion.services_pendientes import registrar_pendiente

    hoy = hoy or timezone.localdate()
    actualizar_cuotas(hoy)
    avisados = 0
    for turno, paso in turnos_abiertos(hoy):
        aviso_desde = paso.limite - timedelta(days=1 if paso.clave in ('datos', 'alta', 'baja') else 0)
        if aviso_desde > hoy:
            continue
        entrada = timezone.localtime(turno.inicio)
        avisados += registrar_pendiente(
            titulo=AVISOS[paso.clave].format(turno.empleado.nombre), rol='DIRECCION', tipo='OTRO',
            severidad='URGENTE' if paso.clave in ('datos', 'alta', 'baja') else 'NORMAL',
            detalle=f'{turno.cotizacion.get_tipo_servicio_display()}: COT-{turno.cotizacion_id:03d}\n'
                    f'Turno: {entrada:%d/%m/%Y %H:%M}\n'
                    f'Fecha límite: {paso.limite:%d/%m/%Y}\nHazlo en Nómina → Eventuales.',
            objeto=turno, clave_idempotencia=f'{CLAVE_PENDIENTE}:{turno.pk}:{paso.clave}') is not None
    for cuota in CuotaEventual.objects.filter(estado='PENDIENTE', estimado__gt=0):
        limite = limite_cuota(cuota)
        if limite - timedelta(days=5) <= hoy:
            avisados += registrar_pendiente(
                titulo=f'Paga {cuota}', rol='DIRECCION', tipo='OTRO', objeto=cuota,
                severidad='URGENTE' if limite <= hoy + timedelta(days=1) else 'NORMAL',
                detalle=f'Estimado: ${cuota.estimado:,.2f}\nVence: {limite:%d/%m/%Y}\nPide la línea de pago al '
                        'contador y regístralo en Nómina → Eventuales → Cuotas.',
                clave_idempotencia=f'{CLAVE_PENDIENTE}:cuota:{cuota.pk}') is not None
    return {'avisados': avisados}


def total_por_pagar() -> Decimal:
    return turnos_por_pagar().aggregate(t=Sum('neto'))['t'] or CERO


# --- Documentos ----------------------------------------------------------------------------------

def pdf_contrato(turno, request=None):
    from core_erp.documentos import DOMICILIO, TITULAR_LEGAL, nombre_archivo, render_pdf

    faltan = datos_faltantes(turno.empleado)
    if faltan:
        raise ValidationError(f'Para el contrato falta: {", ".join(faltan)}.')
    contexto = {
        'titulo': 'Contrato individual de trabajo por tiempo determinado', 'turno': turno, 'e': turno.empleado,
        'titular': TITULAR_LEGAL, 'lugar': DOMICILIO, 'folio': f'COT-{turno.cotizacion_id:03d}',
        'jornada': turno.jornada_texto, 'dos_dias': turno.dias_imss > 1,
        'marca_agua': '' if settings.ERP_NOMINA_CONTRATO_VALIDADO else 'BORRADOR',
    }
    nombre = nombre_archivo('Contrato', 'Eventual', contexto['folio'], turno.empleado.nombre)
    return render_pdf('nomina/pdf_contrato_eventual.html', contexto, request=request), nombre


def pdf_recibo(turno, request=None):
    from core_erp.documentos import nombre_archivo, render_pdf

    if not turno.asistencia_confirmada:
        raise ValidationError('El recibo sale cuando confirmes su asistencia.')
    contexto = {'titulo': f'Recibo de pago por {turno.cotizacion.get_tipo_servicio_display().lower()}', 'turno': turno, 'e': turno.empleado,
                'folio': f'COT-{turno.cotizacion_id:03d}', 'jornada': turno.jornada_texto}
    nombre = nombre_archivo('Recibo', 'Eventual', contexto['folio'], turno.empleado.nombre)
    return render_pdf('nomina/pdf_recibo_eventual.html', contexto, request=request), nombre
