"""
Signals del Módulo de Contabilidad
==================================
Genera pólizas automáticas cuando se registran operaciones en otros módulos.

Para desactivar temporalmente (migraciones masivas):
    settings.CONTABILIDAD_SIGNALS_ENABLED = False

Mejoras v2.0:
- Desglose de IVA trasladado en pagos de clientes
- Registro de retenciones ISR de clientes morales
- Mapeo de categorías de gasto a cuentas específicas
"""
import logging
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from core_erp import impuestos

logger = logging.getLogger(__name__)

from .categorias_gasto import GRUPO_POR_CATEGORIA, NO_DEDUCIBLE_POR_GRUPO, OPERACION_POR_CATEGORIA
from .models import ConfiguracionContable, MovimientoContable, Poliza, UnidadNegocio


def signals_enabled():
    """Verifica si los signals están habilitados."""
    return getattr(settings, 'CONTABILIDAD_SIGNALS_ENABLED', True)


def get_usuario_sistema():
    """Obtiene o crea el usuario del sistema para pólizas automáticas."""
    usuario, _ = User.objects.get_or_create(
        username='sistema_contable',
        defaults={
            'first_name': 'Sistema',
            'last_name': 'Contable',
            'is_active': False,
        }
    )
    return usuario


def get_cuenta(operacion):
    """Obtiene la cuenta configurada para una operación."""
    try:
        config = ConfiguracionContable.objects.get(operacion=operacion, activa=True)
        return config.cuenta
    except ConfiguracionContable.DoesNotExist:
        return None


def cuenta_banco_de(obj, metodo):
    """Cuenta contable de bancos de un Pago/MovimientoDeposito: CAJA si es efectivo,
    la de su cuenta bancaria si la trae, o BANCO_PRINCIPAL (comportamiento previo a
    la segunda cuenta; el estado de cuenta reapunta si el banco real fue otro)."""
    if metodo == 'EFECTIVO':
        return get_cuenta('CAJA')
    cuenta_bancaria = getattr(obj, 'cuenta_bancaria', None)
    if cuenta_bancaria is not None and cuenta_bancaria.cuenta_contable_id:
        return cuenta_bancaria.cuenta_contable
    return get_cuenta('BANCO_PRINCIPAL')


def get_unidad_negocio(clave):
    """Obtiene una unidad de negocio por clave."""
    try:
        return UnidadNegocio.objects.get(clave=clave)
    except UnidadNegocio.DoesNotExist:
        # Fallback: primera unidad activa
        return UnidadNegocio.objects.filter(activa=True).first()


from comercial.services import calcular_desglose_proporcional  # noqa: F401 — shared fiscal logic


# ==========================================
# SIGNAL: PAGO DE CLIENTE (comercial.Pago)
# ==========================================
@receiver(post_save, sender='comercial.Pago')
def crear_poliza_pago_cliente(sender, instance, created, **kwargs):
    """
    Genera póliza de ingreso cuando se registra un pago de cliente.

    Asiento con desglose de IVA (ejemplo pago $11,600 de cotización persona física):
        DEBE: Bancos/Caja                  $11,600.00
        HABER: Anticipo clientes           $10,000.00 (subtotal proporcional)
        HABER: IVA trasladado               $1,600.00 (16% proporcional)

    Asiento cliente MORAL (ejemplo pago $11,475 con retención ISR 1.25%):
        DEBE: Bancos/Caja                  $11,475.00
        DEBE: ISR retenido por cliente        $125.00 (impuesto a favor)
        HABER: Anticipo clientes           $10,000.00
        HABER: IVA trasladado               $1,600.00
    """
    if not signals_enabled() or not created:
        return

    pago = instance
    cotizacion = pago.cotizacion
    monto = Decimal(str(pago.monto))

    # Condonación: no entra dinero ni se devenga ingreso ni IVA por ese
    # importe; el ingreso del evento queda en lo efectivamente cobrado. Antes
    # caía en la rama por defecto y cargaba el banco por dinero inexistente.
    if pago.metodo == 'CONDONACION':
        return

    # Si es reembolso, generar póliza inversa de egreso
    if getattr(pago, 'tipo', 'INGRESO') == 'REEMBOLSO':
        crear_poliza_reembolso_cliente(pago)
        return

    # Ingreso EXTRA (propina, comisión, etc.): no es parte del precio de la
    # venta, así que se registra aparte contra "Otros ingresos" en vez de
    # mezclarse con el desglose de IVA/anticipo de la cotización.
    if getattr(pago, 'concepto', 'VENTA') == 'EXTRA':
        crear_poliza_ingreso_extra(pago)
        return

    # ─── Determinar cuenta de cargo según método de pago ────────
    cuenta_cargo = cuenta_banco_de(pago, pago.metodo)

    # ─── Determinar cuenta de abono principal ───────────────────
    # Anticipo si el evento no se ha ejecutado, Ingreso si ya se ejecutó
    if cotizacion.estado in ('EJECUTADA', 'CERRADA'):
        cuenta_abono = get_cuenta('INGRESO_EVENTOS')
    else:
        cuenta_abono = get_cuenta('ANTICIPO_CLIENTES')

    # ─── Obtener cuentas de impuestos ───────────────────────────
    cuenta_iva_trasladado = get_cuenta('IVA_TRASLADADO')
    cuenta_isr_retenido = get_cuenta('ISR_RETENIDO_CLIENTES')

    # Validar que existan las cuentas mínimas
    if not cuenta_cargo or not cuenta_abono:
        logger.warning(
            "Póliza NO generada para Pago #%s: falta configuración contable "
            "(cuenta_cargo=%s, cuenta_abono=%s)", pago.pk, cuenta_cargo, cuenta_abono
        )
        return

    # ─── Obtener unidad de negocio ──────────────────────────────
    unidad = get_unidad_negocio('QUINTA')
    if not unidad:
        logger.warning("Póliza NO generada para Pago #%s: falta UnidadNegocio 'QUINTA'", pago.pk)
        return

    # ─── Calcular desglose proporcional ─────────────────────────
    desglose = calcular_desglose_proporcional(monto, cotizacion)
    subtotal = desglose['subtotal']
    iva = desglose['iva']
    impuesto_hospedaje = desglose.get('impuesto_hospedaje', Decimal('0.00'))
    retencion_isr = desglose['retencion_isr']

    # ─── Crear póliza ───────────────────────────────────────────
    usuario = get_usuario_sistema()
    content_type = ContentType.objects.get_for_model(pago)

    # Sin cuenta para el ISR que retuvo el cliente la póliza no cuadraría: queda en BORRADOR para revisión.
    sin_cuenta_isr = retencion_isr > 0 and not cuenta_isr_retenido
    if sin_cuenta_isr:
        logger.warning("Pago #%s: falta configurar ISR_RETENIDO_CLIENTES; póliza en BORRADOR.", pago.pk)
    poliza = Poliza.objects.create(
        tipo='I',
        folio=Poliza.siguiente_folio('I', pago.fecha_pago),
        fecha=pago.fecha_pago,
        concepto=f"Pago cliente: {cotizacion.cliente.nombre} - {cotizacion.nombre_evento}",
        unidad_negocio=unidad,
        estado='BORRADOR' if sin_cuenta_isr else 'APLICADA',
        origen='PAGO_CLIENTE',
        content_type=content_type,
        object_id=pago.pk,
        created_by=usuario,
    )

    # ─── DEBE: Bancos/Caja (monto neto recibido) ────────────────
    MovimientoContable.objects.create(
        poliza=poliza,
        cuenta=cuenta_cargo,
        debe=monto,
        haber=Decimal('0.00'),
        concepto=f"Pago {pago.get_metodo_display()}",
        referencia=pago.referencia or '',
    )

    # ─── DEBE: ISR retenido por cliente (si aplica) ─────────────
    # Cuando cliente MORAL retiene ISR, es un impuesto a FAVOR de QKT
    if cuenta_isr_retenido and retencion_isr > 0:
        MovimientoContable.objects.create(
            poliza=poliza,
            cuenta=cuenta_isr_retenido,
            debe=retencion_isr,
            haber=Decimal('0.00'),
            concepto="ISR retenido por cliente (1.25%)",
            referencia=f"COT-{cotizacion.pk:03d}",
        )

    # ─── HABER: Anticipo/Ingreso (subtotal sin IVA) ─────────────
    MovimientoContable.objects.create(
        poliza=poliza,
        cuenta=cuenta_abono,
        debe=Decimal('0.00'),
        haber=subtotal,
        concepto=f"COT-{cotizacion.pk:03d} (Subtotal)",
        referencia=pago.referencia or '',
    )

    # ─── HABER: IVA trasladado ──────────────────────────────────
    if cuenta_iva_trasladado and iva > 0:
        MovimientoContable.objects.create(
            poliza=poliza,
            cuenta=cuenta_iva_trasladado,
            debe=Decimal('0.00'),
            haber=iva,
            concepto="IVA trasladado 16%",
            referencia=f"COT-{cotizacion.pk:03d}",
        )
    elif iva > 0:
        # Fallback: si no hay cuenta IVA configurada, incluir en ingreso
        MovimientoContable.objects.create(
            poliza=poliza,
            cuenta=cuenta_abono,
            debe=Decimal('0.00'),
            haber=iva,
            concepto=f"COT-{cotizacion.pk:03d} (IVA incluido)",
            referencia=pago.referencia or '',
        )

    # ─── HABER: ISH cobrado al huésped (hospedaje directo) ──────
    # Pasivo, no ingreso: se le cobra al huésped para enterarlo al estado.
    # Solo existe en cotizaciones de HOSPEDAJE con tasa configurada.
    if impuesto_hospedaje > 0:
        cuenta_ish = get_cuenta('IMPUESTO_HOSPEDAJE')
        if cuenta_ish:
            MovimientoContable.objects.create(
                poliza=poliza,
                cuenta=cuenta_ish,
                debe=Decimal('0.00'),
                haber=impuesto_hospedaje,
                concepto="Impuesto al hospedaje por enterar",
                referencia=f"COT-{cotizacion.pk:03d}",
            )
        else:
            # Sin cuenta configurada el asiento descuadraría por el importe
            # del ISH. Se manda al mismo abono principal para no romper la
            # partida doble, con el descuadre visible en el concepto y en el
            # log para quien concilie.
            logger.warning(
                "Pago #%s: falta la cuenta IMPUESTO_HOSPEDAJE; el ISH de $%s "
                "se abonó a %s en su lugar.", pago.pk, impuesto_hospedaje,
                cuenta_abono,
            )
            MovimientoContable.objects.create(
                poliza=poliza,
                cuenta=cuenta_abono,
                debe=Decimal('0.00'),
                haber=impuesto_hospedaje,
                concepto=f"COT-{cotizacion.pk:03d} (ISH sin cuenta configurada)",
                referencia=pago.referencia or '',
            )

    # ─── Comisión de terminal (TPV), si se capturó ──────────────
    if pago.metodo in ('TARJETA_CREDITO', 'TARJETA_DEBITO') and pago.comision_tpv:
        crear_poliza_comision_tpv(pago)


# ==========================================
# COMISIÓN DE TERMINAL (TPV) — pago con tarjeta física, BBVA/Netpay
# ==========================================
def crear_poliza_comision_tpv(pago):
    """
    Póliza del descuento de una terminal que deposita el neto (Netpay): se
    captura a mano en Pago.comision_tpv y de ahí sale este gasto financiero.
    La terminal BBVA no entra aquí: cobra la tasa de descuento como cargo
    aparte en el estado de cuenta y la asientan las reglas «Comisión de
    terminal» e «IVA de comisión de terminal» (migración contabilidad.0037).

    El monto capturado se asume con IVA incluido (así lo descuenta el banco
    del depósito), igual que en el manual de contabilidad 7.2:
        DEBE: Comisiones bancarias    comisión neta
        DEBE: IVA acreditable         IVA de la comisión
        HABER: Banco principal        comisión total (neto + IVA)

    Idempotente: una sola póliza por Pago aunque el signal se dispare de más.
    """
    if not signals_enabled():
        return None

    comision_total = pago.comision_tpv
    if not comision_total or comision_total <= 0:
        return None

    content_type = ContentType.objects.get_for_model(pago)
    if Poliza.objects.filter(content_type=content_type, object_id=pago.pk, origen='COMISION_TPV').exists():
        return None  # idempotencia

    cuenta_gasto = get_cuenta('GASTO_BANCARIOS')
    cuenta_iva = get_cuenta('IVA_ACREDITABLE')
    cuenta_banco = cuenta_banco_de(pago, pago.metodo)
    if not cuenta_gasto or not cuenta_banco:
        logger.warning(
            "Comisión TPV no registrada para Pago #%s: falta configuración contable "
            "(GASTO_BANCARIOS=%s, BANCO_PRINCIPAL=%s)",
            pago.pk, cuenta_gasto, cuenta_banco,
        )
        return None

    unidad = get_unidad_negocio('QUINTA')
    if not unidad:
        logger.warning("Comisión TPV no registrada para Pago #%s: falta UnidadNegocio 'QUINTA'", pago.pk)
        return None

    comision_total = Decimal(str(comision_total)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    if cuenta_iva:
        comision_neta = impuestos.sin_iva(comision_total)
        iva = comision_total - comision_neta
    else:
        comision_neta = comision_total
        iva = Decimal('0.00')

    poliza = Poliza.objects.create(
        tipo='E',
        folio=Poliza.siguiente_folio('E', pago.fecha_pago),
        fecha=pago.fecha_pago,
        concepto=f"Comisión terminal BBVA — COT-{pago.cotizacion_id:03d} ({pago.cotizacion.cliente.nombre})",
        unidad_negocio=unidad,
        estado='APLICADA',
        origen='COMISION_TPV',
        content_type=content_type,
        object_id=pago.pk,
        created_by=get_usuario_sistema(),
    )

    MovimientoContable.objects.create(
        poliza=poliza,
        cuenta=cuenta_gasto,
        debe=comision_neta,
        haber=Decimal('0.00'),
        concepto="Comisión terminal TPV",
        referencia=f"COT-{pago.cotizacion_id:03d}",
    )
    if cuenta_iva and iva > 0:
        MovimientoContable.objects.create(
            poliza=poliza,
            cuenta=cuenta_iva,
            debe=iva,
            haber=Decimal('0.00'),
            concepto="IVA acreditable comisión TPV",
            referencia=f"COT-{pago.cotizacion_id:03d}",
        )
    elif iva > 0:
        MovimientoContable.objects.create(
            poliza=poliza,
            cuenta=cuenta_gasto,
            debe=iva,
            haber=Decimal('0.00'),
            concepto="IVA comisión TPV (incluido en gasto)",
            referencia=f"COT-{pago.cotizacion_id:03d}",
        )

    MovimientoContable.objects.create(
        poliza=poliza,
        cuenta=cuenta_banco,
        debe=Decimal('0.00'),
        haber=comision_total,
        concepto="Comisión TPV descontada del depósito",
        referencia=f"COT-{pago.cotizacion_id:03d}",
    )

    return poliza


# ==========================================
# INGRESO EXTRA LIGADO A CLIENTE/COTIZACIÓN
# (propina, comisión, etc. — no es parte del precio de la venta)
# ==========================================
def crear_poliza_ingreso_extra(pago):
    """
    Genera póliza de ingreso simple para un Pago con concepto=EXTRA: no se
    desglosa IVA/anticipo (no es parte del precio de la cotización), solo
    se registra el monto completo contra "Otros ingresos", conservando la
    referencia al cliente/cotización para saber de dónde provino.

    Asiento:
        DEBE: Bancos/Caja        (monto completo)
        HABER: Otros ingresos    (monto completo)
    """
    cotizacion = pago.cotizacion
    monto = Decimal(str(pago.monto))

    cuenta_cargo = cuenta_banco_de(pago, pago.metodo)
    cuenta_abono = get_cuenta('OTROS_INGRESOS_CLIENTE')

    if not cuenta_cargo or not cuenta_abono:
        logger.warning(
            "Póliza NO generada para Pago (EXTRA) #%s: falta configuración contable "
            "(cuenta_cargo=%s, cuenta_abono=%s)", pago.pk, cuenta_cargo, cuenta_abono
        )
        return

    unidad = get_unidad_negocio('QUINTA')
    if not unidad:
        logger.warning("Póliza NO generada para Pago (EXTRA) #%s: falta UnidadNegocio 'QUINTA'", pago.pk)
        return

    usuario = get_usuario_sistema()
    content_type = ContentType.objects.get_for_model(pago)

    poliza = Poliza.objects.create(
        tipo='I',
        folio=Poliza.siguiente_folio('I', pago.fecha_pago),
        fecha=pago.fecha_pago,
        concepto=f"Ingreso adicional: {cotizacion.cliente.nombre} - {cotizacion.nombre_evento} (COT-{cotizacion.pk:03d})",
        unidad_negocio=unidad,
        estado='APLICADA',
        origen='PAGO_CLIENTE',
        content_type=content_type,
        object_id=pago.pk,
        created_by=usuario,
    )

    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_cargo,
        debe=monto, haber=Decimal('0.00'),
        concepto=f"Ingreso adicional — {pago.get_metodo_display()}",
        referencia=pago.referencia or '',
    )
    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_abono,
        debe=Decimal('0.00'), haber=monto,
        concepto=f"COT-{cotizacion.pk:03d} — ingreso adicional",
        referencia=pago.referencia or '',
    )


# ==========================================
# COMISIÓN OPENPAY (automática, con el fee que reporta Openpay)
# ==========================================
def crear_poliza_comision_openpay(transaccion, fee):
    """
    Registra la comisión que Openpay descuenta del depósito de un cargo, con
    el importe que reporta en el campo `fee` de la transacción:

        DEBE: Comisiones Openpay por comprobar    fee.amount + fee.tax
        HABER: Banco principal                    fee.amount + fee.tax

    No es gasto todavía: el gasto y el IVA acreditable los registra la
    factura mensual de Openpay (Compra de un proveedor con
    `descuenta_de_depositos`), contra la misma cuenta puente. Si no queda en
    cero al cierre del mes, la diferencia es lo que hay que aclarar con
    Openpay.

    Idempotente: una sola póliza vigente por OpenpayTransaccion aunque el
    webhook llegue repetido. Si faltan cuentas configuradas se omite con
    warning, sin afectar el registro del Pago.
    """
    if not signals_enabled():
        return None

    fee = fee or {}
    try:
        comision = Decimal(str(fee.get('amount') or 0)) + Decimal(str(fee.get('tax') or 0))
    except Exception:
        logger.warning("Comisión Openpay no registrada para %s: fee ilegible %r", transaccion.openpay_id, fee)
        return None

    if comision <= 0:
        return None

    content_type = ContentType.objects.get_for_model(transaccion)
    if Poliza.objects.filter(
        content_type=content_type, object_id=transaccion.pk, origen='COMISION_OPENPAY'
    ).exclude(estado='CANCELADA').exists():
        return None  # ya registrada (idempotencia ante reintentos del webhook)

    cuenta_puente = get_cuenta('COMISIONES_POR_COMPROBAR')
    # La comisión sigue la cuenta de su cobro (así comisiones_por_cobro() la encuentra).
    pago_cobro = transaccion.pago
    cuenta_banco = cuenta_banco_de(pago_cobro, pago_cobro.metodo) if pago_cobro else get_cuenta('BANCO_PRINCIPAL')
    if not cuenta_puente or not cuenta_banco:
        logger.warning(
            "Comisión Openpay no registrada para %s: falta configuración contable "
            "(COMISIONES_POR_COMPROBAR=%s, BANCO_PRINCIPAL=%s)",
            transaccion.openpay_id, cuenta_puente, cuenta_banco,
        )
        return None

    unidad = get_unidad_negocio('QUINTA')
    if not unidad:
        logger.warning("Comisión Openpay no registrada para %s: falta UnidadNegocio 'QUINTA'", transaccion.openpay_id)
        return None

    fecha = transaccion.pago.fecha_pago if transaccion.pago else transaccion.created_at.date()

    poliza = Poliza.objects.create(
        tipo='E',
        folio=Poliza.siguiente_folio('E', fecha),
        fecha=fecha,
        concepto=f"Comisión Openpay {transaccion.metodo or ''} — {transaccion.openpay_id}".strip(),
        unidad_negocio=unidad,
        estado='APLICADA',
        origen='COMISION_OPENPAY',
        content_type=content_type,
        object_id=transaccion.pk,
        created_by=get_usuario_sistema(),
    )
    MovimientoContable.objects.create(
        poliza=poliza,
        cuenta=cuenta_puente,
        debe=comision,
        haber=Decimal('0.00'),
        concepto="Comisión Openpay por comprobar",
        referencia=transaccion.openpay_id,
    )
    MovimientoContable.objects.create(
        poliza=poliza,
        cuenta=cuenta_banco,
        debe=Decimal('0.00'),
        haber=comision,
        concepto="Comisión Openpay descontada del depósito",
        referencia=transaccion.openpay_id,
    )
    return poliza


# ==========================================
# REEMBOLSO A CLIENTE (póliza inversa)
# ==========================================
def crear_poliza_reembolso_cliente(pago):
    """
    Genera póliza de egreso al reembolsar a un cliente.

    Asiento (inverso al pago original):
        DEBE: Anticipo clientes      (subtotal)
        DEBE: IVA trasladado         (iva)
        HABER: ISR retenido clientes (si aplica)
        HABER: Bancos/Caja           (monto neto devuelto)
    """
    cotizacion = pago.cotizacion
    monto = Decimal(str(pago.monto))

    cuenta_banco = cuenta_banco_de(pago, pago.metodo)

    cuenta_anticipo = get_cuenta('ANTICIPO_CLIENTES')
    cuenta_iva = get_cuenta('IVA_TRASLADADO')
    cuenta_isr_ret = get_cuenta('ISR_RETENIDO_CLIENTES')

    if not cuenta_banco or not cuenta_anticipo:
        logger.warning(
            "Póliza NO generada para Reembolso #%s: falta configuración contable", pago.pk
        )
        return

    unidad = get_unidad_negocio('QUINTA')
    if not unidad:
        logger.warning("Póliza NO generada para Reembolso #%s: falta UnidadNegocio", pago.pk)
        return

    desglose = calcular_desglose_proporcional(monto, cotizacion)
    subtotal = desglose['subtotal']
    iva = desglose['iva']
    impuesto_hospedaje = desglose.get('impuesto_hospedaje', Decimal('0.00'))
    retencion_isr = desglose['retencion_isr']

    usuario = get_usuario_sistema()
    content_type = ContentType.objects.get_for_model(pago)

    poliza = Poliza.objects.create(
        tipo='E',
        folio=Poliza.siguiente_folio('E', pago.fecha_pago),
        fecha=pago.fecha_pago,
        concepto=f"Reembolso cliente: {cotizacion.cliente.nombre} - {cotizacion.nombre_evento}",
        unidad_negocio=unidad,
        # Sin cuenta para revertir el ISR retenido no cuadraría: BORRADOR para revisión.
        estado='BORRADOR' if retencion_isr > 0 and not cuenta_isr_ret else 'APLICADA',
        origen='PAGO_CLIENTE',
        content_type=content_type,
        object_id=pago.pk,
        created_by=usuario,
    )

    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_anticipo,
        debe=subtotal, haber=Decimal('0.00'),
        concepto=f"Reembolso COT-{cotizacion.pk:03d} (Subtotal)",
        referencia=pago.referencia or '',
    )
    if cuenta_iva and iva > 0:
        MovimientoContable.objects.create(
            poliza=poliza, cuenta=cuenta_iva,
            debe=iva, haber=Decimal('0.00'),
            concepto="Reverso IVA trasladado 16%",
            referencia=f"COT-{cotizacion.pk:03d}",
        )
    if cuenta_isr_ret and retencion_isr > 0:
        MovimientoContable.objects.create(
            poliza=poliza, cuenta=cuenta_isr_ret,
            debe=Decimal('0.00'), haber=retencion_isr,
            concepto="Reverso ISR retenido por cliente",
            referencia=f"COT-{cotizacion.pk:03d}",
        )
    # El ISH devuelto también se reversa: si el huésped ya no se hospeda, el
    # impuesto que se le cobró deja de deberse al estado. Sin esta línea el
    # asiento de reembolso descuadra justo por ese importe.
    if impuesto_hospedaje > 0:
        cuenta_ish = get_cuenta('IMPUESTO_HOSPEDAJE')
        MovimientoContable.objects.create(
            poliza=poliza,
            cuenta=cuenta_ish or cuenta_anticipo,
            debe=impuesto_hospedaje, haber=Decimal('0.00'),
            concepto="Reverso impuesto al hospedaje",
            referencia=f"COT-{cotizacion.pk:03d}",
        )
    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_banco,
        debe=Decimal('0.00'), haber=monto,
        concepto=f"Devolución {pago.get_metodo_display()}",
        referencia=pago.referencia or '',
    )
    ajustar_anticipo_negativo_tras_cancelacion(cotizacion)


# ==========================================
# RECONOCIMIENTO DEL INGRESO AL EJECUTARSE EL EVENTO
# ==========================================
ESTADOS_INGRESO_DEVENGADO = ('EJECUTADA', 'CERRADA')


def _prefijo_reconocimiento(cotizacion):
    return f"Reconocimiento de ingreso COT-{cotizacion.pk:03d}"


def anticipo_por_reconocer(cotizacion):
    """Lo que sigue en "Anticipo de clientes" para esta cotización.

    Suma el saldo (haber − debe) de la cuenta de anticipos en las pólizas
    APLICADAS ligadas a sus pagos —ingresos, reembolsos y reversiones— y le
    resta lo ya reconocido. Positivo: falta pasarlo a ingreso.
    """
    from comercial.models import Pago

    cuenta_anticipo = get_cuenta('ANTICIPO_CLIENTES')
    if not cuenta_anticipo:
        return Decimal('0.00')
    pago_ct = ContentType.objects.get_for_model(Pago)
    cot_ct = ContentType.objects.get_for_model(cotizacion)
    movs = MovimientoContable.objects.filter(
        cuenta=cuenta_anticipo, poliza__estado='APLICADA',
    )
    de_pagos = movs.filter(
        poliza__content_type=pago_ct,
        poliza__object_id__in=cotizacion.pagos.values_list('pk', flat=True),
    )
    reconocido = movs.filter(poliza__content_type=cot_ct, poliza__object_id=cotizacion.pk)
    saldo = Decimal('0.00')
    for m in list(de_pagos) + list(reconocido):
        saldo += m.haber - m.debe
    return saldo


def _prefijo_penalizacion(cotizacion):
    return f"Penalización por cancelación COT-{cotizacion.pk:03d}"


def _fecha_cancelacion(cotizacion, respaldo):
    from django.utils import timezone

    fc = cotizacion.fecha_cancelacion
    return timezone.localtime(fc).date() if fc else respaldo


def _asentar_anticipo_a_ingreso(cotizacion, importe, a_ingreso, fecha, prefijo, usuario=None):
    """Póliza de diario entre Anticipos e ingreso. `a_ingreso`: DEBE anticipo /
    HABER ingreso; si no, el ajuste inverso. El IVA no se mueve."""
    cuenta_anticipo = get_cuenta('ANTICIPO_CLIENTES')
    cuenta_ingreso = get_cuenta('INGRESO_EVENTOS')
    unidad = get_unidad_negocio('QUINTA')
    if not cuenta_anticipo or not cuenta_ingreso or not unidad:
        logger.warning(
            "Reconocimiento de ingreso NO generado para COT-%s: falta cuenta "
            "INGRESO_EVENTOS o UnidadNegocio QUINTA.", cotizacion.pk,
        )
        return None
    poliza = Poliza.objects.create(
        tipo='D',
        folio=Poliza.siguiente_folio('D', fecha),
        fecha=fecha,
        concepto=f"{prefijo}: {cotizacion.nombre_evento}"[:500],
        unidad_negocio=unidad,
        estado='APLICADA',
        origen='AJUSTE',
        content_type=ContentType.objects.get_for_model(cotizacion),
        object_id=cotizacion.pk,
        created_by=usuario or get_usuario_sistema(),
    )
    cero = Decimal('0.00')
    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_anticipo,
        debe=importe if a_ingreso else cero, haber=cero if a_ingreso else importe,
        concepto=f"COT-{cotizacion.pk:03d} anticipo aplicado",
    )
    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_ingreso,
        debe=cero if a_ingreso else importe, haber=importe if a_ingreso else cero,
        concepto=f"COT-{cotizacion.pk:03d} ingreso devengado",
    )
    return poliza


def crear_poliza_reconocimiento_ingreso(cotizacion, usuario=None, reservar=Decimal('0.00'), cancelacion=False):
    """Pasa a ingreso lo cobrado como anticipo cuando el servicio ya se devengó.

    Los pagos anteriores al evento se abonan a "Anticipo de clientes" (pasivo:
    el servicio aún no se presta). Sin este asiento se quedaban ahí para
    siempre, y el ingreso del evento nunca aparecía en los libros: el cron
    mueve la cotización a EJECUTADA con un `update()` que no dispara nada.

    Póliza de diario, fechada el día del evento (cuando se devenga el
    ingreso). Idempotente: solo asienta la diferencia pendiente, así que
    correrla de nuevo no duplica nada, y si un reembolso posterior dejó el
    anticipo en negativo, emite el ajuste inverso.

    **Cancelación** (`cancelacion=True`, o la cotización ya CANCELADA): lo que el
    banco conserva tras los reembolsos es una pena convencional (art. 18 LIVA:
    forma parte del valor, conserva su IVA trasladado y es ingreso). Solo la
    cuenta de anticipos pasa a ingreso, fechada el día de la cancelación y con
    su propio prefijo. `reservar` es lo que aún se devolverá por transferencia
    (con IVA incluido): su base se queda en Anticipos hasta que el reembolso la
    consuma. Nunca asienta un importe negativo al cancelar.
    """
    if not signals_enabled():
        return None
    cancelando = cancelacion or cotizacion.estado == 'CANCELADA'
    if not cancelando and cotizacion.estado not in ESTADOS_INGRESO_DEVENGADO:
        return None
    pendiente = anticipo_por_reconocer(cotizacion)
    if cancelando:
        reservar = Decimal(str(reservar or 0))
        if reservar > 0:
            pendiente -= calcular_desglose_proporcional(reservar, cotizacion)['subtotal']
        if pendiente <= 0:
            return None
        return _asentar_anticipo_a_ingreso(
            cotizacion, pendiente, True, _fecha_cancelacion(cotizacion, cotizacion.fecha_evento),
            _prefijo_penalizacion(cotizacion), usuario,
        )
    if pendiente == 0:
        return None
    return _asentar_anticipo_a_ingreso(
        cotizacion, abs(pendiente), pendiente > 0, cotizacion.fecha_evento,
        _prefijo_reconocimiento(cotizacion), usuario,
    )


def ajustar_anticipo_negativo_tras_cancelacion(cotizacion, usuario=None):
    """Un reembolso registrado después de cancelar (transferencia) consume un
    anticipo que la cancelación ya pasó a ingreso: lo deja en negativo. Emite
    solo el ajuste inverso por el faltante, nunca uno positivo."""
    if not signals_enabled():
        return None
    from comercial.models import Cotizacion

    actual = Cotizacion.objects.filter(pk=cotizacion.pk, estado='CANCELADA').first()
    if actual is None:
        return None
    pendiente = anticipo_por_reconocer(actual)
    if pendiente >= 0:
        return None
    return _asentar_anticipo_a_ingreso(
        actual, -pendiente, False, _fecha_cancelacion(actual, actual.fecha_evento),
        _prefijo_penalizacion(actual), usuario,
    )


@receiver(post_save, sender='comercial.Cotizacion')
def reconocer_ingreso_al_ejecutar(sender, instance, created, **kwargs):
    """Cubre el cambio manual a EJECUTADA/CERRADA (admin o `cambiar_estado`);
    el cron, que usa `update()`, llama a la función directamente."""
    if created or instance.estado not in ESTADOS_INGRESO_DEVENGADO:
        return
    try:
        crear_poliza_reconocimiento_ingreso(instance)
    except Exception:
        logger.exception("Error reconociendo el ingreso de COT-%s.", instance.pk)


# ==========================================
# DEPÓSITO EN GARANTÍA (comercial.MovimientoDeposito, Issue #318)
# ==========================================
@receiver(post_save, sender='comercial.MovimientoDeposito')
def crear_poliza_movimiento_deposito(sender, instance, created, **kwargs):
    """
    El depósito es un pasivo: dinero del cliente en custodia, nunca ingreso
    ni anticipo. Solo lo retenido se vuelve ingreso, con el criterio que
    decidió el propietario (confirmar con el contador):

        RECEPCION           DEBE Bancos/Caja            HABER Depósitos en garantía
        DEVOLUCION          DEBE Depósitos en garantía  HABER Bancos/Caja
        RETENCION_DANOS     DEBE Depósitos en garantía  HABER Otros ingresos (indemnización, sin IVA)
        RETENCION_SERVICIO  DEBE Depósitos en garantía  HABER Ingreso por eventos + IVA trasladado
    """
    if not signals_enabled() or not created:
        return

    mov = instance
    cotizacion = mov.deposito.cotizacion
    monto = Decimal(str(mov.monto))
    cuenta_deposito = get_cuenta('DEPOSITOS_GARANTIA')
    cuenta_banco = cuenta_banco_de(mov, mov.metodo)
    unidad = get_unidad_negocio('QUINTA')
    if not cuenta_deposito or not unidad or monto <= 0:
        logger.warning(
            "Póliza NO generada para el movimiento de depósito #%s: falta DEPOSITOS_GARANTIA o la unidad QUINTA.",
            mov.pk,
        )
        return

    ref = f"COT-{cotizacion.pk:03d}"
    if mov.tipo == 'RECEPCION':
        tipo_poliza, concepto = 'I', f"Depósito en garantía recibido: {cotizacion.cliente.nombre} ({ref})"
        lineas = [(cuenta_banco, monto, Decimal('0.00')), (cuenta_deposito, Decimal('0.00'), monto)]
    elif mov.tipo == 'DEVOLUCION':
        tipo_poliza, concepto = 'E', f"Devolución de depósito en garantía: {cotizacion.cliente.nombre} ({ref})"
        lineas = [(cuenta_deposito, monto, Decimal('0.00')), (cuenta_banco, Decimal('0.00'), monto)]
    elif mov.tipo == 'RETENCION_DANOS':
        tipo_poliza, concepto = 'D', f"Retención de depósito por daños ({ref})"
        lineas = [(cuenta_deposito, monto, Decimal('0.00')),
                  (get_cuenta('OTROS_INGRESOS_CLIENTE'), Decimal('0.00'), monto)]
    else:  # RETENCION_SERVICIO: el importe retenido ya trae el IVA incluido.
        desglose = impuestos.desglosar(monto)
        tipo_poliza, concepto = 'D', f"Retención de depósito por servicio ({ref})"
        lineas = [(cuenta_deposito, monto, Decimal('0.00')),
                  (get_cuenta('INGRESO_EVENTOS'), Decimal('0.00'), desglose['base']),
                  (get_cuenta('IVA_TRASLADADO'), Decimal('0.00'), desglose['iva'])]

    if any(cuenta is None for cuenta, _, _ in lineas):
        logger.warning("Póliza NO generada para el movimiento de depósito #%s: falta configuración contable.", mov.pk)
        return

    poliza = Poliza.objects.create(
        tipo=tipo_poliza,
        folio=Poliza.siguiente_folio(tipo_poliza, mov.fecha),
        fecha=mov.fecha,
        concepto=concepto,
        unidad_negocio=unidad,
        estado='APLICADA',
        origen='DEPOSITO_GARANTIA',
        content_type=ContentType.objects.get_for_model(mov),
        object_id=mov.pk,
        created_by=mov.created_by or get_usuario_sistema(),
    )
    for cuenta, debe, haber in lineas:
        MovimientoContable.objects.create(
            poliza=poliza, cuenta=cuenta, debe=debe, haber=haber,
            concepto=mov.get_tipo_display(), referencia=mov.referencia or ref,
        )


# ==========================================
# CATEGORÍAS DE GASTO → CUENTAS (`categorias_gasto`)
# ==========================================
def get_cuenta_por_categoria(categoria):
    """
    Cuenta de una categoría de gasto: la de su operación en el catálogo. Sin
    categoría, con una clave que ya no existe o con la operación sin cuenta,
    va a «Gastos por clasificar» (GASTOS_GENERALES): queda a la vista como
    pendiente en vez de asentarse en una cuenta que no le corresponde.
    """
    operacion = OPERACION_POR_CATEGORIA.get(categoria or 'SIN_CLASIFICAR')
    cuenta = get_cuenta(operacion) if operacion else None
    if cuenta is None and operacion != 'GASTOS_GENERALES':
        logger.warning("Categoría de gasto %r sin cuenta (operación %s): va a gastos por clasificar.",
                       categoria, operacion)
    return cuenta or get_cuenta('GASTOS_GENERALES')


def cuenta_no_deducible(categoria):
    """Subcuenta no deducible del grupo de la categoría, o None si su grupo no
    tiene (activo fijo, por clasificar)."""
    operacion = NO_DEDUCIBLE_POR_GRUPO.get(GRUPO_POR_CATEGORIA.get(categoria))
    return get_cuenta(operacion) if operacion else None


def cuenta_gasto_de_compra(compra):
    """
    Cuenta de gasto de una Compra: la cuenta exacta del proveedor si la tiene
    y la compra está en la categoría del proveedor (o sin clasificar); si no,
    la de su categoría. Una compra que alguien clasificó distinto a lo habitual
    del proveedor manda sobre la cuenta del proveedor. Sin CFDI no es
    deducible: va a la subcuenta no deducible del grupo de su categoría.
    """
    categoria = compra.categoria
    proveedor = compra.proveedor if compra.proveedor_id else None
    if proveedor and proveedor.cuenta_gasto_id and proveedor.cuenta_gasto.activa \
            and categoria in ('SIN_CLASIFICAR', proveedor.categoria_gasto):
        cuenta = proveedor.cuenta_gasto
        categoria = proveedor.categoria_gasto or categoria
    else:
        cuenta = get_cuenta_por_categoria(categoria)
    if not compra.es_deducible:
        cuenta = cuenta_no_deducible(categoria) or cuenta
    return cuenta


# ==========================================
# SIGNAL: COMPRA/GASTO (comercial.Compra)
# ==========================================
@receiver(post_save, sender='comercial.Compra')
def crear_poliza_compra(sender, instance, created, **kwargs):
    """
    Genera póliza de egreso al registrar una compra.
    Si la compra no tiene cuenta_pago y/o unidad_negocio asignados, la póliza
    se crea en estado BORRADOR (no aplicada) para que quede visible como
    pendiente de completar, en vez de asumir una cuenta o unidad por defecto.

    Cuando una Compra en BORRADOR se completa después (se le asigna
    cuenta_pago), este signal no hace nada por sí solo — este signal solo
    corre al crear. Completar esa póliza es `contabilidad.services.
    completar_poliza_compra()`, ya existente (acción "Completar con la
    cuenta de pago de la Compra" en PolizaAdmin).
    """
    if not signals_enabled() or not created:
        return
    emitir_poliza_compra(instance)


def contrapartida_de_compra(compra):
    """Cuenta que paga la Compra (el HABER de su póliza) y su concepto, o (None, motivo) si falta el dato.

    Efectivo sale de Caja; lo que pagó el dueño de su bolsa es una aportación; un proveedor que cobra
    descontando de los depósitos (Openpay) va contra la cuenta puente; lo demás, contra su cuenta bancaria.
    """
    if compra.forma_pago == 'EFECTIVO':
        cuenta = get_cuenta('CAJA')
        return cuenta, ("Pago en efectivo" if cuenta else "cuenta CAJA")
    if compra.forma_pago == 'DUENO':
        cuenta = get_cuenta('APORTACIONES_DUENO')
        return cuenta, ("Pagado por el dueño" if cuenta else "cuenta APORTACIONES_DUENO")
    if compra.proveedor_id and compra.proveedor.descuenta_de_depositos:
        cuenta = get_cuenta('COMISIONES_POR_COMPROBAR')
        return cuenta, ("Comisiones descontadas de depósitos" if cuenta else "cuenta COMISIONES_POR_COMPROBAR")
    if compra.cuenta_pago and compra.cuenta_pago.cuenta_contable:
        return compra.cuenta_pago.cuenta_contable, "Pago a proveedor"
    return None, "cuenta_pago"


def lineas_poliza_compra(compra):
    """Renglones (cuenta, debe, haber, concepto, referencia) de la póliza de una Compra y lo que le falta
    para quedar completa. Sin la contrapartida, la póliza queda en BORRADOR con solo los cargos."""
    cuenta_iva = get_cuenta('IVA_ACREDITABLE')
    cuenta_gasto = cuenta_gasto_de_compra(compra)
    referencia = compra.uuid[:20] if compra.uuid else ''
    # Sin IVA acreditable (sin CFDI, o en efectivo arriba del límite) el total completo, incluido lo que
    # hubiera sido IVA, se carga como gasto no deducible.
    con_iva = compra.es_deducible and cuenta_iva and compra.iva > 0
    ret_isr = Decimal(compra.ret_isr or 0)
    ret_iva = Decimal(compra.ret_iva or 0)
    # El gasto se despeja del total del CFDI (Total = SubTotal − Descuento + traslados − retenciones):
    # así la póliza cuadra con descuento, retenciones y otros traslados (IEPS) sin modelarlos uno a uno.
    gasto = compra.total + ret_isr + ret_iva - (compra.iva if con_iva else Decimal('0.00'))
    lineas = [(cuenta_gasto, gasto, Decimal('0.00'),
               compra.proveedor_display[:100] if compra.proveedor_display else "Compra", referencia)]
    if con_iva:
        lineas.append((cuenta_iva, compra.iva, Decimal('0.00'), "IVA acreditable", ''))
    faltantes = []
    # Lo retenido al proveedor no sale del banco: queda por enterar al SAT.
    for operacion, importe, texto in (('ISR_RETENIDO_PROVEEDORES', ret_isr, "ISR retenido al proveedor"),
                                      ('IVA_RETENIDO_PROVEEDORES', ret_iva, "IVA retenido al proveedor")):
        if importe > 0:
            cuenta_ret = get_cuenta(operacion)
            if cuenta_ret:
                lineas.append((cuenta_ret, Decimal('0.00'), importe, texto, referencia))
            else:
                faltantes.append(operacion)
    cuenta_contra, concepto = contrapartida_de_compra(compra)
    if cuenta_contra:
        lineas.append((cuenta_contra, Decimal('0.00'), compra.total, concepto, referencia))
    else:
        faltantes.append(concepto)
    if not compra.unidad_negocio_id:
        faltantes.append("unidad_negocio")
    return lineas, faltantes


def emitir_poliza_compra(compra):
    """
    Póliza de una Compra. La contrapartida sale de `contrapartida_de_compra`: cuenta bancaria, Caja
    (efectivo), aportación del dueño, o la cuenta puente de Openpay (su factura ampara comisiones que ya
    salieron del banco con cada depósito, `crear_poliza_comision_openpay`).
    """
    if compra.total <= 0:
        return None
    # El CFDI mensual de comisiones del banco ampara cargos que ya se asentaron
    # desde el estado de cuenta (reglas «Comisión bancaria» e «IVA de comisión
    # bancaria»): una póliza aquí los duplicaría contra Bancos.
    if compra.proveedor_id and compra.proveedor.cobra_de_la_cuenta:
        logger.info("Compra #%s: comisiones del banco ya asentadas desde el estado de cuenta, sin póliza.", compra.pk)
        return None
    if not cuenta_gasto_de_compra(compra):
        logger.warning("Póliza NO generada para Compra #%s: falta cuenta de gasto", compra.pk)
        return None

    lineas, faltantes = lineas_poliza_compra(compra)
    # Unidad de negocio: SOLO la explícita en la compra. Sin fallback a una
    # unidad "por defecto" — eso fue exactamente el bug que mezcló dos unidades.
    unidad = compra.unidad_negocio
    estado_poliza = 'APLICADA' if not faltantes else 'BORRADOR'
    if faltantes:
        logger.warning("Compra #%s incompleta (%s): póliza creada en BORRADOR.", compra.pk, ', '.join(faltantes))
        # Se necesita una UnidadNegocio para crear la Poliza (campo no-nulo en el modelo).
        # Si falta, se usa temporalmente 'QUINTA' solo para poder guardar el BORRADOR,
        # pero el estado BORRADOR deja claro que debe revisarse y no se cuenta en reportes.
        unidad = unidad or get_unidad_negocio('QUINTA')

    fecha_poliza = compra.fecha_emision or compra.uploaded_at.date()
    poliza = Poliza.objects.create(
        tipo='E',
        folio=Poliza.siguiente_folio('E', fecha_poliza),
        fecha=fecha_poliza,
        concepto=concepto_poliza_compra(compra),
        unidad_negocio=unidad,
        estado=estado_poliza,
        origen='COMPRA',
        content_type=ContentType.objects.get_for_model(compra),
        object_id=compra.pk,
        created_by=get_usuario_sistema(),
    )
    for cuenta, debe, haber, concepto, referencia in lineas:
        MovimientoContable.objects.create(poliza=poliza, cuenta=cuenta, debe=debe, haber=haber,
                                          concepto=concepto, referencia=referencia)
    if compra.forma_pago == 'EFECTIVO' and estado_poliza == 'APLICADA':
        from .services_caja import avisar_si_caja_negativa
        transaction.on_commit(lambda: avisar_si_caja_negativa(fecha_poliza, f"la compra a {compra.proveedor_display}",
                                                              f"compra:{compra.pk}"))
    return poliza


def concepto_poliza_compra(compra):
    categoria = compra.get_categoria_display() if compra.categoria != 'SIN_CLASIFICAR' else None
    concepto = f"Compra: {compra.proveedor_display or 'Proveedor'}" + (f" [{categoria}]" if categoria else "")
    if compra.forma_pago == 'EFECTIVO':
        concepto += " [EFECTIVO]"
    elif compra.forma_pago == 'DUENO':
        concepto += " [PAGADO POR EL DUEÑO]"
    if not compra.es_deducible:
        concepto += " [SIN CFDI - NO DEDUCIBLE]" if not compra.uuid else " [NO DEDUCIBLE]"
    return concepto



# ==========================================
# PAGO DE UN CORTE DE COMISIONES (ventas.CorteComision, Issue #505)
# ==========================================
def _cuenta_de_pago_de_corte(corte):
    """Caja si se pagó en efectivo; si no, la cuenta bancaria elegida o la pagadora de la Quinta."""
    from .models import CuentaBancaria

    if corte.metodo == 'EFECTIVO':
        return get_cuenta('CAJA')
    cuenta_bancaria = corte.cuenta_bancaria
    if cuenta_bancaria is None:
        unidad = get_unidad_negocio('QUINTA')
        cuenta_bancaria = CuentaBancaria.pagadora(unidad.pk) if unidad else None
    if cuenta_bancaria is not None and cuenta_bancaria.cuenta_contable_id:
        return cuenta_bancaria.cuenta_contable
    return None


def poliza_de_corte(corte, estado='APLICADA'):
    return Poliza.objects.filter(
        content_type=ContentType.objects.get_for_model(corte), object_id=corte.pk,
        origen='COMISION_VENTAS', estado=estado).first()


@receiver(post_save, sender='ventas.CorteComision')
def sincronizar_poliza_corte_comision(sender, instance, **kwargs):
    """Al quedar PAGADO: egreso fechado ese día, DEBE `COMISIONES_VENTA` (gasto no deducible) /
    HABER Caja o banco. Idempotente por corte; $0.00 no genera póliza. Si el pago se cancela
    (el corte deja de estar PAGADO) la póliza se cancela, nunca se borra."""
    if not signals_enabled():
        return
    corte = instance
    existente = poliza_de_corte(corte)
    if corte.estado != 'PAGADO':
        if existente is not None:
            existente.cancelar(get_usuario_sistema(), f'Se canceló el pago del corte #{corte.pk}')
        return
    monto = Decimal(str(corte.total))
    if monto <= 0 or existente is not None:
        return
    cuenta_gasto = get_cuenta('COMISIONES_VENTA')
    cuenta_pago = _cuenta_de_pago_de_corte(corte)
    unidad = get_unidad_negocio('QUINTA')
    if not (cuenta_gasto and cuenta_pago and unidad):
        logger.warning("Póliza NO generada para el corte de comisiones #%s: falta configuración contable.",
                       corte.pk)
        return
    fecha = timezone.localtime(corte.pagado_en).date() if corte.pagado_en else timezone.localdate()
    referencia = corte.referencia or f'CORTE-{corte.pk}'
    poliza = Poliza.objects.create(
        tipo='E', folio=Poliza.siguiente_folio('E', fecha), fecha=fecha,
        concepto=(f'Comisiones y pagos a ventas: {corte.vendedor.nombre} '
                  f'({corte.get_tipo_display()} {corte.desde:%d/%m/%Y}–{corte.hasta:%d/%m/%Y})'),
        unidad_negocio=unidad, estado='APLICADA', origen='COMISION_VENTAS',
        content_type=ContentType.objects.get_for_model(corte), object_id=corte.pk,
        created_by=corte.pagado_por or get_usuario_sistema())
    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_gasto, debe=monto, haber=Decimal('0.00'),
        concepto=f'{corte.get_tipo_display()} {corte.vendedor.nombre}', referencia=referencia)
    MovimientoContable.objects.create(
        poliza=poliza, cuenta=cuenta_pago, debe=Decimal('0.00'), haber=monto,
        concepto=f'Pago {corte.get_metodo_display().lower() or "de corte"}', referencia=referencia)


# ==========================================
# PERSONAL EVENTUAL (nomina.DispersionEventual y nomina.CuotaEventual)
# ==========================================
def poliza_de_nomina(obj, estado='APLICADA'):
    return Poliza.objects.filter(content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
                                 origen='NOMINA', estado=estado).first()


def _sincronizar_poliza_nomina(obj, usuario, concepto, armar_renglones):
    """Póliza de egreso mientras `obj` esté PAGADA; si deja de estarlo se cancela, nunca se borra.
    `armar_renglones()` da [(cuenta, debe, haber, concepto)]. Sin cuentas o sin cuadre no asienta nada:
    quien registra el pago lo comprueba y lo revierte (nunca dinero sin rastro)."""
    existente = poliza_de_nomina(obj)
    if obj.estado != 'PAGADA':
        if existente is not None:
            existente.cancelar(get_usuario_sistema(), f'Se canceló el pago: {obj}')
        return
    if existente is not None:
        return
    unidad = get_unidad_negocio('QUINTA')
    renglones = [r for r in armar_renglones() if r[1] or r[2]]
    if (not unidad or not renglones or any(cuenta is None for cuenta, *_ in renglones)
            or sum(r[1] for r in renglones) != sum(r[2] for r in renglones)):
        logger.warning('Póliza NO generada para %s: falta configuración contable o no cuadra.', obj)
        return
    poliza = Poliza.objects.create(
        tipo='E', folio=Poliza.siguiente_folio('E', obj.fecha_pago), fecha=obj.fecha_pago, concepto=concepto[:500],
        unidad_negocio=unidad, estado='APLICADA', origen='NOMINA',
        content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
        created_by=usuario or get_usuario_sistema())
    referencia = getattr(obj, 'referencia', '') or f'{obj._meta.model_name.upper()}-{obj.pk}'
    for cuenta, debe, haber, texto in renglones:
        MovimientoContable.objects.create(poliza=poliza, cuenta=cuenta, debe=debe, haber=haber,
                                          concepto=texto[:300], referencia=referencia[:100])


@receiver(post_save, sender='nomina.DispersionEventual')
def sincronizar_poliza_dispersion_eventual(sender, instance, **kwargs):
    """DEBE costo de personal (lo ganado, por persona) / HABER ISR retenido por enterar y banco. El banco lleva
    tantos renglones como cargos hizo BBVA, para que cada uno empareje solo con el estado de cuenta."""
    if not signals_enabled():
        return
    cero = Decimal('0.00')

    def renglones():
        turnos = list(instance.turnos.select_related('empleado', 'cotizacion'))
        gasto = get_cuenta('COSTO_PERSONAL_EVENTOS')
        banco = instance.cuenta_bancaria.cuenta_contable
        filas = [(gasto, t.bruto, cero, str(t)) for t in turnos]
        isr = sum((t.isr for t in turnos), cero)
        if isr:
            filas.append((get_cuenta('ISR_RETENIDO_PROVEEDORES'), cero, isr, 'ISR retenido a personal eventual'))
        if instance.cargos == 'POR_PERSONA':
            filas += [(banco, cero, t.neto, f'Transferencia a {t.empleado.nombre}') for t in turnos]
        else:
            filas.append((banco, cero, sum((t.neto for t in turnos), cero), f'Nómina BBVA {instance.folio}'))
        return filas

    _sincronizar_poliza_nomina(instance, instance.pagada_por, f'Personal eventual de eventos {instance.folio}',
                               renglones)


@receiver(post_save, sender='nomina.CuotaEventual')
def sincronizar_poliza_cuota_eventual(sender, instance, **kwargs):
    """DEBE cuotas e impuestos del personal eventual / HABER banco, por lo que de verdad se pagó."""
    if not signals_enabled():
        return
    cero = Decimal('0.00')
    concepto = f'{instance} de personal eventual'
    _sincronizar_poliza_nomina(instance, instance.updated_by, concepto, lambda: [
        (get_cuenta('COSTO_CUOTAS_EVENTOS'), instance.importe, cero, concepto),
        (instance.cuenta_bancaria.cuenta_contable, cero, instance.importe, concepto)])
