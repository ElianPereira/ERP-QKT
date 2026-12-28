"""Diario: abre el cierre del mes anterior cuando ya están sus estados de cuenta y avisa a Dirección."""
from django.core.management.base import BaseCommand

from contabilidad.services_cierre import preparar


class Command(BaseCommand):
    help = "Prepara el cierre mensual para el contador (no lo envía: eso lo decide Dirección)."

    def handle(self, *args, **options):
        cierre = preparar()
        self.stdout.write(f"{cierre} listo para revisar." if cierre else "Sin cierre nuevo que preparar.")
