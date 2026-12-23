"""Control administrativo de los recibos por horas (sin contabilidad)."""

from django.core.exceptions import ValidationError
from django.db import transaction


def marcar_recibo_como_pagado(recibo, fecha_pago, usuario=None):
    """
    Marca un recibo de nómina como pagado en efectivo. Puramente administrativo:
    no genera ningún movimiento ni póliza contable. Los recibos por horas están
    excluidos de la contabilidad por decisión de negocio confirmada con el contador.
    """
    if recibo.estado != 'CALCULADO':
        raise ValidationError(f"El recibo #{recibo.pk} no está en estado CALCULADO (estado actual: {recibo.estado}).")

    with transaction.atomic():
        recibo.estado = 'PAGADO'
        recibo.fecha_pago = fecha_pago
        recibo.pagado_por = usuario
        recibo.full_clean()
        recibo.save()

    return recibo
