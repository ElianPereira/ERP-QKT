from django.core.management.base import BaseCommand

from operaciones.services_programador import RETENCION_EJECUCIONES, purgar_ejecuciones


class Command(BaseCommand):
    help = f'Borra las ejecuciones del programador de más de {RETENCION_EJECUCIONES.days} días.'

    def handle(self, *args, **options):
        self.stdout.write(f'Ejecuciones borradas: {purgar_ejecuciones()}')
