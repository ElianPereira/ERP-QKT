from django.core.management.base import BaseCommand

from core_erp.contadores import purgar


class Command(BaseCommand):
    help = 'Borra los contadores del rate limit y los candados ya vencidos (qkt_contador).'

    def handle(self, *args, **options):
        self.stdout.write(f'Contadores vencidos borrados: {purgar()}')
