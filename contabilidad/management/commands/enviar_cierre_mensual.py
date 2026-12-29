"""Diario: manda al contador el cierre del mes anterior en cuanto están sus estados de cuenta."""
from django.core.management.base import BaseCommand

from contabilidad.services_cierre import procesar


class Command(BaseCommand):
    help = "Arma y envía al contador el cierre del mes anterior, una sola vez, cuando ya están los estados de cuenta."

    def handle(self, *args, **options):
        cierre = procesar()
        self.stdout.write(f"{cierre} enviado a {cierre.enviado_a}." if cierre else "Sin cierre que enviar.")
