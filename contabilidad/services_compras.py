"""
Clasificación de Compras por proveedor.

La categoría de una Compra define la cuenta de gasto de su póliza. Se asigna
sola desde la configuración del proveedor (`Proveedor.categoria_gasto` /
`cuenta_gasto`), y el proveedor la aprende la primera vez que alguien
clasifica una de sus compras. Reclasificar solo reapunta la línea de gasto:
importes, IVA, banco y folio no cambian, así que la póliza sigue cuadrada.
"""
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from .models import CuentaContable, MovimientoContable, Poliza, SaldoApertura
from .signals import cuenta_gasto_de_compra, get_cuenta


def _polizas_de_compra(compra):
    return Poliza.objects.filter(
        content_type=ContentType.objects.get_for_model(compra), object_id=compra.pk, origen='COMPRA',
    ).exclude(estado='CANCELADA')


def _lineas_de_gasto(compra):
    """Cargos de las pólizas de la Compra que no son IVA ni su cuenta de pago."""
    fijas = {c.pk for c in (get_cuenta('IVA_ACREDITABLE'),) if c}
    if compra.cuenta_pago_id and compra.cuenta_pago.cuenta_contable_id:
        fijas.add(compra.cuenta_pago.cuenta_contable_id)
    return MovimientoContable.objects.filter(poliza__in=_polizas_de_compra(compra), debe__gt=0) \
        .exclude(cuenta_id__in=fijas)


def reclasificar_compra(compra, cuenta=None):
    """
    Reapunta la línea de gasto de la póliza de la Compra a `cuenta` (por
    defecto, la que le toca por proveedor/categoría) y pasa sus líneas sin
    clasificar a la categoría de la Compra. Devuelve cuántas líneas contables
    cambiaron.
    """
    cuenta = cuenta or cuenta_gasto_de_compra(compra)
    if cuenta is None:
        return 0
    with transaction.atomic():
        if compra.categoria != 'SIN_CLASIFICAR':
            compra.gastos.filter(categoria='SIN_CLASIFICAR').update(categoria=compra.categoria)
        return _lineas_de_gasto(compra).exclude(cuenta=cuenta).update(cuenta=cuenta)


def recordar_en_proveedor(compra):
    """
    El proveedor aprende la categoría de la Compra si aún no tiene una, y la
    aplica a sus otras compras sin clasificar. Devuelve cuántas compras más
    quedaron clasificadas.
    """
    proveedor = compra.proveedor if compra.proveedor_id else None
    if not proveedor or proveedor.categoria_gasto or compra.categoria == 'SIN_CLASIFICAR':
        return 0
    proveedor.categoria_gasto = compra.categoria
    proveedor.save(update_fields=['categoria_gasto'])
    return aplicar_clasificacion_proveedor(proveedor)


def aplicar_clasificacion_proveedor(proveedor):
    """
    Aplica la configuración del proveedor a sus compras: las sin clasificar
    toman su categoría, y las de su categoría se reapuntan a su cuenta. Las
    que alguien clasificó distinto no se tocan. Devuelve cuántas compras
    cambiaron.
    """
    categorias = ['SIN_CLASIFICAR'] + ([proveedor.categoria_gasto] if proveedor.categoria_gasto else [])
    cambiadas = 0
    for compra in proveedor.compras.filter(categoria__in=categorias).select_related('cuenta_pago', 'proveedor'):
        cambio = False
        if compra.categoria == 'SIN_CLASIFICAR' and proveedor.categoria_gasto:
            compra.categoria = proveedor.categoria_gasto
            compra.save(update_fields=['categoria'])
            cambio = True
        if reclasificar_compra(compra) or cambio:
            cambiadas += 1
    return cambiadas


# Cuentas que dejaron de recibir movimientos con el catálogo de categorías
# (Issue #390): lo asentado ahí fuera de una Compra pasa a su cuenta nueva.
CUENTAS_RETIRADAS = {
    '601.03.04': '602.03',     # Comisiones bancarias → gasto financiero
    '601.05': '601.05.02',     # No deducibles (sin grupo) → administración
}


def reclasificar_historico(desde=None, aplicar=False):
    """
    Reapunta lo ya asentado al catálogo de categorías: la línea de gasto de
    cada Compra a la cuenta que hoy le toca (categoría + deducibilidad) y los
    asientos de otras pólizas en `CUENTAS_RETIRADAS` a su cuenta nueva. Solo
    cambia la cuenta: importes, folios y cuadre no se tocan. Sin `aplicar`
    solo devuelve lo que cambiaría.

    Devuelve {'compras': [(compra, [(cuenta_actual, cuenta_nueva, importe)])],
              'asientos': [(movimiento, cuenta_nueva)]}.
    """
    from comercial.models import Compra

    resultado = {'compras': [], 'asientos': []}
    compras = Compra.objects.exclude(proveedor__cobra_de_la_cuenta=True) \
        .select_related('proveedor', 'proveedor__cuenta_gasto', 'cuenta_pago')
    if desde:
        compras = compras.filter(fecha_emision__gte=desde)
    for compra in compras.order_by('fecha_emision', 'pk'):
        nueva = cuenta_gasto_de_compra(compra)
        if nueva is None:
            continue
        cambios = [(mov.cuenta, nueva, mov.debe)
                   for mov in _lineas_de_gasto(compra).exclude(cuenta=nueva).select_related('cuenta')]
        if cambios:
            resultado['compras'].append((compra, cambios))
            if aplicar:
                reclasificar_compra(compra, cuenta=nueva)

    destinos = {c.codigo_sat: c for c in CuentaContable.objects.filter(codigo_sat__in=CUENTAS_RETIRADAS.values())}
    asientos = MovimientoContable.objects.filter(cuenta__codigo_sat__in=CUENTAS_RETIRADAS) \
        .exclude(poliza__estado='CANCELADA').exclude(poliza__origen='COMPRA') \
        .select_related('cuenta', 'poliza').order_by('poliza__fecha', 'pk')
    if desde:
        asientos = asientos.filter(poliza__fecha__gte=desde)
    with transaction.atomic():
        for mov in asientos:
            nueva = destinos.get(CUENTAS_RETIRADAS[mov.cuenta.codigo_sat])
            if nueva is None:
                continue
            resultado['asientos'].append((mov, nueva))
            if aplicar:
                MovimientoContable.objects.filter(pk=mov.pk).update(cuenta=nueva)
    return resultado


class ReapunteRechazado(Exception):
    """El cambio de cuenta bancaria de una Compra no es seguro (línea conciliada o periodo cerrado)."""


def reapuntar_banco_de_compra(compra, nueva_cuenta, *, desde_conciliacion=False):
    """
    Cambia la cuenta bancaria desde la que se pagó una Compra: reapunta la línea de bancos de su póliza
    APLICADA a la cuenta contable de `nueva_cuenta` y actualiza `compra.cuenta_pago`. No cancela ni toca
    importes, IVA, folio o gasto. Rechaza (ReapunteRechazado) si la línea ya está emparejada con un renglón
    de estado de cuenta (`desde_conciliacion` solo se usa cuando el propio emparejamiento va a ligarla) o si
    la póliza cae en un periodo cerrado con `cerrar_historico_contable`. Devuelve True si hubo cambio.
    """
    if not nueva_cuenta or not nueva_cuenta.cuenta_contable_id:
        raise ReapunteRechazado("La cuenta destino no tiene cuenta contable de bancos.")
    with transaction.atomic():
        if compra.cuenta_pago_id == nueva_cuenta.pk:
            return False
        actual = compra.cuenta_pago
        if actual is None or not actual.cuenta_contable_id:
            raise ReapunteRechazado("La compra no tiene una cuenta de pago ligada a bancos.")
        polizas = list(_polizas_de_compra(compra).filter(estado='APLICADA').select_for_update())
        lineas = list(MovimientoContable.objects.filter(
            poliza__in=polizas, cuenta_id=actual.cuenta_contable_id, haber__gt=0))
        for poliza in polizas:
            corte = SaldoApertura.objects.filter(
                cuenta_bancaria__in=[actual, nueva_cuenta], aplicado=True,
                fecha_corte__gte=poliza.fecha).exists()
            if corte:
                raise ReapunteRechazado(f"La póliza {poliza.folio} es de un periodo ya cerrado.")
        for linea in lineas:
            if not desde_conciliacion and linea.movimientos_banco_emparejados.exists():
                raise ReapunteRechazado("La línea de bancos ya está ligada a un renglón del estado de cuenta: "
                                        "desliga primero en el estado de cuenta.")
        for linea in lineas:
            linea.cuenta_id = nueva_cuenta.cuenta_contable_id
            linea.save(update_fields=['cuenta'])
        compra.cuenta_pago = nueva_cuenta
        compra.save(update_fields=['cuenta_pago'])
        return True


def cambiar_forma_pago(compra, forma, usuario, cuenta_bancaria=None):
    """
    Cambia cómo se pagó una Compra ya registrada (cuenta bancaria, efectivo de Caja o pagado por el dueño)
    y reescribe en sitio los renglones de su póliza: mismo folio, nueva contrapartida y, si cambia lo
    acreditable (efectivo arriba del límite), también el IVA. Rechaza (ReapunteRechazado) si una línea ya
    está ligada a un renglón del estado de cuenta, si la póliza cae en un periodo cerrado o si ya hay un
    arqueo de caja aplicado sobre esa fecha. Devuelve True si hubo cambio.
    """
    from comercial.models import Compra
    from core_erp import impuestos

    from .models import ArqueoCaja, CuentaBancaria
    from .signals import concepto_poliza_compra, emitir_poliza_compra, lineas_poliza_compra

    if forma not in dict(Compra.FORMAS_PAGO):
        raise ReapunteRechazado("Forma de pago no válida.")
    if forma == 'CUENTA':
        cuenta_bancaria = cuenta_bancaria or CuentaBancaria.pagadora(compra.unidad_negocio_id)
        if cuenta_bancaria is None or not cuenta_bancaria.activa or not cuenta_bancaria.cuenta_contable_id:
            raise ReapunteRechazado("Elige una cuenta bancaria activa con cuenta contable.")
    else:
        cuenta_bancaria = None
    if compra.proveedor_id and compra.proveedor.no_se_paga_desde_banco:
        raise ReapunteRechazado("Este proveedor cobra directo del banco o de los depósitos: su forma de pago no cambia.")

    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra.pk)
        if compra.forma_pago == forma and compra.cuenta_pago_id == getattr(cuenta_bancaria, 'pk', None):
            return False
        polizas = list(_polizas_de_compra(compra).select_for_update())
        cuentas = [c for c in (compra.cuenta_pago, cuenta_bancaria) if c is not None]
        toca_caja = 'EFECTIVO' in (forma, compra.forma_pago)
        for poliza in polizas:
            if MovimientoContable.objects.filter(poliza=poliza, movimientos_banco_emparejados__isnull=False).exists():
                raise ReapunteRechazado("La póliza ya está ligada a un renglón del estado de cuenta: desliga primero allí.")
            if SaldoApertura.objects.filter(cuenta_bancaria__in=cuentas, aplicado=True,
                                            fecha_corte__gte=poliza.fecha).exists():
                raise ReapunteRechazado(f"La póliza {poliza.folio} es de un periodo ya cerrado.")
            if toca_caja and ArqueoCaja.objects.filter(estado='APLICADO', fecha__gte=poliza.fecha).exists():
                raise ReapunteRechazado("Ya hay un arqueo de caja aplicado en esa fecha o después: "
                                        "cancélalo antes de mover efectivo de esa fecha.")

        compra.forma_pago = forma
        compra.cuenta_pago = cuenta_bancaria
        compra.es_deducible = bool(compra.uuid) and (forma != 'EFECTIVO' or impuestos.efectivo_acreditable(compra.total))
        compra.save(update_fields=['forma_pago', 'cuenta_pago', 'es_deducible'])

        if not polizas:
            emitir_poliza_compra(compra)
        elif cuenta_gasto_de_compra(compra) is None:
            raise ReapunteRechazado("La compra no tiene cuenta de gasto configurada.")
        lineas, faltantes = lineas_poliza_compra(compra)
        for poliza in polizas:
            poliza.movimientos.all().delete()
            for cuenta, debe, haber, concepto, referencia in lineas:
                MovimientoContable.objects.create(poliza=poliza, cuenta=cuenta, debe=debe, haber=haber,
                                                  concepto=concepto, referencia=referencia)
            poliza.concepto = concepto_poliza_compra(compra)
            poliza.save(update_fields=['concepto'])
            if poliza.estado == 'BORRADOR' and not faltantes:
                poliza.aplicar(usuario)
        if forma == 'EFECTIVO' and polizas:
            from .services_caja import avisar_si_caja_negativa
            fecha = polizas[0].fecha
            transaction.on_commit(lambda: avisar_si_caja_negativa(fecha, f"la compra a {compra.proveedor_display}",
                                                                  f"compra:{compra.pk}"))
    return True
