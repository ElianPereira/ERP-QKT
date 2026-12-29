"""
Tareas del equipo (Issue #257): la corre el programador cada 15 minutos
(`core_erp/programador.py`). En cada corrida:

1. Genera las tareas de mantenimiento que tocan hoy y las de preparación de los
   servicios confirmados que vienen (idempotente).
2. Manda lo que ya esté en su horario: checklist, recordatorio antes de la hora
   límite y pendiente al encargado si nadie contestó «listo».
3. Reintenta cualquier envío que haya quedado FALLIDO — sin cadencia de
   espera, igual que `enviar_recordatorios_contador` con las solicitudes
   PENDIENTE: mientras algo de hoy en adelante siga sin mandarse, se reintenta.

Uso:
    python manage.py procesar_tareas_operativas
    python manage.py procesar_tareas_operativas --dry-run
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from operaciones.services import generar_tareas_mantenimiento, procesar_pendientes, sincronizar_preparacion


class Command(BaseCommand):
    help = "Genera mantenimiento recurrente y envía/reintenta los mensajes de operaciones vencidos."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Solo genera las tareas; no envía ni reintenta nada.',
        )

    def handle(self, *args, **options):
        hoy = timezone.localdate()
        creadas = generar_tareas_mantenimiento(hoy)
        preparacion = sincronizar_preparacion(hoy)

        if options['dry_run']:
            self.stdout.write(f"[DRY RUN] Mantenimiento de hoy: {creadas} — Preparación: {preparacion}")
            return

        contadores = procesar_pendientes()
        self.stdout.write(self.style.SUCCESS(
            f"Mantenimiento generado: {creadas} — "
            f"Preparación generada: {preparacion} — "
            f"Avisos de horario enviados: {contadores['aviso_horario']} — "
            f"Checklists operativos enviados: {contadores['operativo']} — "
            f"Recordatorios: {contadores['recordatorio']} — "
            f"Pendientes por tarea sin «listo»: {contadores['sin_listo']}"
        ))
