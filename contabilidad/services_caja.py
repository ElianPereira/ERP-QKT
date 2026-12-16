"""
Efectivo en Caja (cuenta CAJA): saldo según libros, aviso de saldo negativo y arqueos.

Entra a Caja: cobros en efectivo, depósitos en garantía en efectivo. Sale: compras pagadas en efectivo,
cortes de comisión pagados en efectivo, devoluciones en efectivo y el depósito al banco (regla «Depósito
de efectivo a banco»). El arqueo compara el conteo físico contra ese saldo y regulariza la diferencia con
una póliza que solo aplica Dirección.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import ArqueoCaja, ConfiguracionContable, MovimientoContable, Poliza

logger = logging.getLogger(__name__)

CERO = Decimal('0.00')
# Si pasan más días sin arqueo aplicado (y hubo efectivo), se le recuerda a Dirección.
DIAS_ENTRE_ARQUEOS = 14


def cuenta_caja():
    return ConfiguracionContable.obtener_cuenta('CAJA')


def saldo_caja(fecha=None) -> Decimal:
    """Saldo de Caja según libros al cierre de `fecha` (hoy por defecto): solo pólizas aplicadas."""
    cuenta = cuenta_caja()
    if cuenta is None:
        return CERO
    movimientos = cuenta.movimientos.filter(poliza__estado='APLICADA')
    if fecha is not None:
        movimientos = movimientos.filter(poliza__fecha__lte=fecha)
    t = movimientos.aggregate(d=Sum('debe'), h=Sum('haber'))
    debe, haber = t['d'] or CERO, t['h'] or CERO
    return debe - haber if cuenta.naturaleza == 'D' else haber - debe


def efectivo_por_entregar(fecha=None) -> Decimal:
    """Cobros en efectivo de la vendedora aún no entregados a Dirección (hasta `fecha`): Caja ya los tiene en
    libros, pero el dinero todavía no está en la caja que se cuenta."""
    try:
        from ventas.services_efectivo import pagos_por_entregar, saldos_pendientes
    except ImportError:
        return CERO
    total = CERO
    for vendedor, _saldo in saldos_pendientes():
        pagos = pagos_por_entregar(vendedor)
        if fecha is not None:
            pagos = pagos.filter(fecha_pago__lte=fecha)
        total += pagos.aggregate(t=Sum('monto'))['t'] or CERO
    return total


def avisar_si_caja_negativa(fecha, que: str, clave: str):
    """Pendiente a Dirección si una salida de efectivo deja Caja en negativo: falta registrar un cobro en
    efectivo o el dinero no salió de Caja (lo pagó el dueño). Nunca lanza."""
    try:
        saldo = saldo_caja(fecha)
        if saldo >= 0:
            return None
        from comunicacion.services_pendientes import registrar_pendiente
        return registrar_pendiente(
            titulo=f"Caja queda en negativo: ${saldo:,.2f}",
            rol='DIRECCION', tipo='ALERTA',
            detalle=(f"Con {que} del {fecha:%d/%m/%Y}, Caja según libros queda en ${saldo:,.2f}.\n"
                     "Revisa si faltó registrar un cobro en efectivo o si en realidad lo pagó el dueño "
                     "(acción «Cambiar forma de pago» en Compras)."),
            clave_idempotencia=f"caja_negativa:{clave}",
        )
    except Exception:
        logger.exception("No se pudo revisar el saldo de Caja (%s)", clave)
        return None


def ultimo_arqueo():
    return ArqueoCaja.objects.filter(estado='APLICADO').order_by('-fecha', '-id').first()


def _contrapartida(clasificacion):
    return {
        'RETIRO_DUENO': 'RETIROS_DUENO',
        'FALTANTE': 'FALTANTES_CAJA',
        'APORTACION_DUENO': 'APORTACIONES_DUENO',
        'SOBRANTE': 'SOBRANTES_CAJA',
    }[clasificacion]


def _exigir_direccion(usuario):
    if not getattr(usuario, 'is_superuser', False):
        raise PermissionDenied("Solo Dirección aplica o cancela un arqueo de caja.")


def aplicar_arqueo(arqueo, usuario):
    """Dirección aplica el arqueo: recalcula el saldo de libros, valida la clasificación de la diferencia y,
    si no es cero, asienta la póliza de ajuste (fechada el día del conteo). Tras aplicarlo, el saldo de
    Caja a esa fecha es lo contado."""
    from .signals import get_unidad_negocio

    _exigir_direccion(usuario)
    with transaction.atomic():
        arqueo = ArqueoCaja.objects.select_for_update().get(pk=arqueo.pk)
        if arqueo.estado != 'BORRADOR':
            raise ValidationError("Solo se aplica un arqueo en borrador.")
        posterior = ArqueoCaja.objects.filter(estado='APLICADO', fecha__gte=arqueo.fecha).exclude(pk=arqueo.pk)
        if posterior.exists():
            raise ValidationError("Ya hay un arqueo aplicado en esa fecha o después: este ya no refleja la caja.")
        caja = cuenta_caja()
        if caja is None:
            raise ValidationError("No hay cuenta de Caja configurada (Contabilidad → Configuración).")
        arqueo.save()  # recalcula saldo_libros y diferencia con lo asentado hasta hoy
        diferencia = arqueo.diferencia
        if diferencia != 0:
            permitidas = ArqueoCaja.PARA_FALTANTE if diferencia < 0 else ArqueoCaja.PARA_SOBRANTE
            if arqueo.clasificacion not in permitidas:
                que = "faltante" if diferencia < 0 else "sobrante"
                raise ValidationError(f"Hay un {que} de ${abs(diferencia):,.2f}: elige qué fue antes de aplicar.")
            contra = ConfiguracionContable.obtener_cuenta(_contrapartida(arqueo.clasificacion))
            if contra is None:
                raise ValidationError(f"Falta configurar la cuenta de «{arqueo.get_clasificacion_display()}».")
            monto = abs(diferencia)
            poliza = Poliza.objects.create(
                tipo='D', folio=Poliza.siguiente_folio('D', arqueo.fecha), fecha=arqueo.fecha,
                concepto=f"Arqueo de caja del {arqueo.fecha:%d/%m/%Y}: {arqueo.get_clasificacion_display()}",
                unidad_negocio=get_unidad_negocio('QUINTA'), estado='BORRADOR', origen='ARQUEO',
                content_type=ContentType.objects.get_for_model(arqueo), object_id=arqueo.pk, created_by=usuario,
            )
            cargo, abono = (contra, caja) if diferencia < 0 else (caja, contra)
            MovimientoContable.objects.create(poliza=poliza, cuenta=cargo, debe=monto, haber=CERO,
                                              concepto="Arqueo de caja")
            MovimientoContable.objects.create(poliza=poliza, cuenta=abono, debe=CERO, haber=monto,
                                              concepto="Arqueo de caja")
            poliza.aplicar(usuario)
            arqueo.poliza = poliza
        elif arqueo.clasificacion:
            arqueo.clasificacion = ''
        arqueo.estado = 'APLICADO'
        arqueo.aplicado_por = usuario
        arqueo.aplicado_en = timezone.now()
        arqueo.updated_by = usuario
        arqueo.save()
    return arqueo


def cancelar_arqueo(arqueo, usuario, motivo: str):
    """Cancela un arqueo (y su póliza de ajuste). Uno aplicado solo si es el más reciente: los posteriores
    se contaron sobre su ajuste."""
    _exigir_direccion(usuario)
    motivo = (motivo or '').strip()
    if not motivo:
        raise ValidationError("Escribe el motivo de la cancelación.")
    with transaction.atomic():
        arqueo = ArqueoCaja.objects.select_for_update().get(pk=arqueo.pk)
        if arqueo.estado == 'CANCELADO':
            raise ValidationError("El arqueo ya está cancelado.")
        if arqueo.estado == 'APLICADO':
            posterior = ArqueoCaja.objects.filter(estado='APLICADO', fecha__gte=arqueo.fecha).exclude(pk=arqueo.pk)
            if posterior.exists():
                raise ValidationError("Hay un arqueo aplicado después de este: cancela primero el más reciente.")
            if arqueo.poliza_id and arqueo.poliza.estado != 'CANCELADA':
                arqueo.poliza.cancelar(usuario, f"Arqueo cancelado: {motivo}")
        arqueo.estado = 'CANCELADO'
        arqueo.cancelado_por = usuario
        arqueo.cancelado_en = timezone.now()
        arqueo.motivo_cancelacion = motivo[:300]
        arqueo.updated_by = usuario
        arqueo.save()
    return arqueo


def hubo_efectivo_desde(fecha) -> bool:
    cuenta = cuenta_caja()
    if cuenta is None:
        return False
    movimientos = cuenta.movimientos.filter(poliza__estado='APLICADA')
    if fecha is not None:
        movimientos = movimientos.filter(poliza__fecha__gt=fecha)
    return movimientos.exists()


def linea_resumen(hoy) -> str:
    """Línea del resumen del lunes a Dirección. Si toca arqueo (más de DIAS_ENTRE_ARQUEOS sin uno aplicado
    y hubo movimientos de Caja), además deja un pendiente a Dirección, que guarda el efectivo, uno por semana."""
    ultimo = ultimo_arqueo()
    desde = ultimo.fecha if ultimo else None
    if not hubo_efectivo_desde(desde) and ultimo is None:
        return ''
    linea = f"Efectivo en caja según libros: ${saldo_caja(hoy):,.2f}"
    dias = (hoy - ultimo.fecha).days if ultimo else None
    linea += f" · último arqueo hace {dias} días" if ultimo else " · sin arqueos todavía"
    if (dias is None or dias > DIAS_ENTRE_ARQUEOS) and hubo_efectivo_desde(desde):
        _pedir_arqueo(hoy)
    return linea


def _pedir_arqueo(hoy):
    from comunicacion.services_pendientes import registrar_pendiente
    anio, semana, _ = hoy.isocalendar()
    registrar_pendiente(
        titulo="Toca arqueo de caja",
        rol='DIRECCION', tipo='OTRO',
        detalle=("Cuenta el efectivo de la caja y regístralo en Contabilidad → Arqueos.\n"
                 "Si no cuadra, elige qué fue la diferencia y aplícalo."),
        vence_en=timezone.now() + timedelta(days=3),
        clave_idempotencia=f"arqueo_caja:{anio}-W{semana:02d}",
    )
