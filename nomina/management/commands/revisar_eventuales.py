"""
Aviso diario del personal eventual: deja en Pendientes lo que ya toca (datos, alta, pago, baja, CFDI y cuotas).

Lo agenda el programador (`core_erp/programador.py`). Repetirlo no duplica avisos.

Uso:
    python manage.py revisar_eventuales
"""
from django.core.management.base import BaseCommand

from nomina.services_eventuales import revisar


class Command(BaseCommand):
    help = 'Deja los pendientes del personal eventual que ya tocan.'

    def handle(self, *args, **options):
        self.stdout.write(f"Pasos por atender: {revisar()['avisados']}")
