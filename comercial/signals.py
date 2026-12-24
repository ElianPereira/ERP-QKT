import logging

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from .services_landing import MODELOS as MODELOS_LANDING
from .services_landing import invalidar as invalidar_landing

logger = logging.getLogger(__name__)


@receiver(post_save, sender='comercial.Cotizacion')
def atribuir_vendedor_al_crear(sender, instance, created, **kwargs):
    """Una cotización de la web o de Kooxi (sin usuario del ERP) se atribuye al personal de
    ventas si el cliente vino de una visita suya o de una cotización suya reciente (Issue #505).
    Va dentro de la misma transacción del alta para que las alertas ya la vean atribuida."""
    if not created or instance.usuario_id or instance.es_historica:
        return
    from ventas.services_atribucion import atribuir_por_creacion

    atribuir_por_creacion(instance)


@receiver(post_save, sender='comercial.Cotizacion')
def emitir_contrato_al_confirmar(sender, instance, **kwargs):
    """
    En cuanto una cotización queda CONFIRMADA se emite su contrato y se le
    avisa al cliente que ya puede firmarlo en el portal. Antes alguien tenía
    que entrar al admin a darle «Generar contrato»: el cliente pagaba y se
    quedaba sin nada que firmar.

    `ERP_CONTRATO_AUTOMATICO_ACTIVO=False` en Railway lo apaga sin desplegar.
    """
    from .services import ContratoService

    if not getattr(settings, 'ERP_CONTRATO_AUTOMATICO_ACTIVO', True):
        return
    cot = instance
    if cot.estado != 'CONFIRMADA' or cot.tipo_servicio not in ContratoService.TIPOS:
        return
    # Una reservación vieja que se vuelve a guardar no debe recibir de pronto
    # un contrato que ya resolvió por fuera.
    if not cot.fecha_evento or cot.fecha_evento < timezone.localdate():
        return
    if cot.contratos.exists():
        return
    transaction.on_commit(lambda: _emitir_contrato_automatico(cot.pk))


def _emitir_contrato_automatico(cotizacion_pk):
    from comunicacion.services_notificaciones import (
        alertar_equipo_contrato_fallido,
        notificar_contrato_listo,
    )

    from .models import Cotizacion
    from .services import emitir_contrato

    try:
        with transaction.atomic():
            # El candado evita dos contratos si dos guardados de la misma
            # cotización disparan el signal a la vez.
            cot = Cotizacion.objects.select_for_update().get(pk=cotizacion_pk)
            if cot.estado != 'CONFIRMADA' or cot.contratos.exists():
                return
            contrato, _ = emitir_contrato(cot)
    except Exception:
        logger.exception("No se pudo emitir el contrato automático de COT-%s.", cotizacion_pk)
        cot = Cotizacion.objects.filter(pk=cotizacion_pk).first()
        if cot:
            alertar_equipo_contrato_fallido(cot)
        return
    notificar_contrato_listo(contrato)


@receiver(post_save, sender='comercial.Cotizacion')
def pedidos_al_guardar_la_venta(sender, instance, created, **kwargs):
    """Una venta confirmada pide a sus proveedores; si se cancela, avisa a los que ya tenían pedido."""
    from .services_pedidos import programar

    if instance.estado == 'CONFIRMADA' or (not created and instance.pedidos_proveedor.exists()):
        programar(instance.pk)


@receiver([post_save, post_delete], sender='comercial.ItemCotizacion')
def pedidos_al_cambiar_conceptos(sender, instance, **kwargs):
    from .models import Cotizacion
    from .services_pedidos import programar

    if Cotizacion.objects.filter(pk=instance.cotizacion_id, estado='CONFIRMADA').exists():
        programar(instance.cotizacion_id)


# Al guardar o borrar algo que muestra la landing se borra su caché (Issue #543).
for _modelo in MODELOS_LANDING:
    post_save.connect(invalidar_landing, sender=_modelo, dispatch_uid=f'landing_save_{_modelo.__name__}')
    post_delete.connect(invalidar_landing, sender=_modelo, dispatch_uid=f'landing_delete_{_modelo.__name__}')
