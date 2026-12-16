"""
Cron diario: recordatorios de cobro de las ventas confirmadas (email + WhatsApp).

Uso:
    python manage.py enviar_recordatorios
    python manage.py enviar_recordatorios --dry-run

El calendario (qué toca recordar hoy a cada venta) vive en
`comercial.services_cobranza`; aquí solo se recorre y se envía. Con saldo
vencido, además, se deja un pendiente al encargado y a Dirección.
`comercial.enviar_recordatorios_pagos` quedó como shim deprecado que delega aquí.
"""
import logging

from django.core.management.base import BaseCommand
from django.utils import timezone

from comercial.services_cobranza import VENCIDO, cotizaciones_por_cobrar, recordatorio_del_dia
from comunicacion.services_notificaciones import avisar_cobranza_vencida, notificar_recordatorio

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Envía los recordatorios de cobro de las ventas confirmadas (email + WhatsApp)."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Muestra a quién se enviaría sin llamar a Brevo/Meta ni registrar nada.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        # localdate() y no now().date(): el segundo devuelve la fecha UTC, así que
        # entre las 18:00 y la medianoche de Mérida el cron comparaba contra el
        # día siguiente y mandaba los recordatorios corridos un día.
        hoy = timezone.localdate()

        enviadas = 0
        for cot in cotizaciones_por_cobrar(hoy):
            try:
                recordatorio = recordatorio_del_dia(cot, hoy)
                if recordatorio is None:
                    continue
                cliente = cot.cliente
                contactable = bool(cliente and (cliente.email or cliente.telefono))
                if dry_run:
                    if contactable:
                        enviadas += 1
                        self.stdout.write(
                            f"[DRY RUN] COT-{cot.id:03d} {recordatorio.tipo} ${recordatorio.monto:,.2f} "
                            f"límite {recordatorio.fecha_limite} → {cliente.nombre}"
                        )
                    continue
                if contactable:
                    notificar_recordatorio(cot, recordatorio, hoy=hoy)
                    enviadas += 1
                # Sin correo ni teléfono, con más razón lo cobra una persona.
                if recordatorio.tipo == VENCIDO:
                    avisar_cobranza_vencida(cot, recordatorio)
            except Exception:
                # Una venta con un dato roto no detiene los recordatorios de las demás.
                logger.exception('No se pudo procesar el recordatorio de COT-%s', cot.pk)

        etiqueta = '[DRY RUN] ' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(f"{etiqueta}Recordatorios procesados: {enviadas}"))
