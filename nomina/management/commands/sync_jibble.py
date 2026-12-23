"""
Recibos de la semana cerrada desde la asistencia de Jibble.

Lo agenda el programador (`core_erp/programador.py`) cada mañana. Repetirlo no
duplica recibos: si Jibble falló o faltaba dar de alta a alguien, se completa al
día siguiente.

Uso:
    python manage.py sync_jibble                          # semana anterior (lunes a domingo)
    python manage.py sync_jibble --semana 2026-12-14      # la semana que contiene esa fecha
    python manage.py sync_jibble --simular                # calcula sin guardar ni avisar
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from nomina.services_aprobacion import semana_de
from nomina.services_jibble import JibbleAPIError
from nomina.services_recibos import generar_semana, semana_cerrada


class Command(BaseCommand):
    help = 'Genera los recibos de nómina de la semana cerrada desde Jibble.'

    def add_arguments(self, parser):
        parser.add_argument('--semana', type=date.fromisoformat, help='Cualquier día de la semana (AAAA-MM-DD).')
        parser.add_argument('--simular', action='store_true', help='Calcula sin guardar ni avisar.')

    def handle(self, *args, **options):
        inicio, fin = semana_de(options['semana']) if options['semana'] else semana_cerrada()
        if fin >= timezone.localdate():
            raise CommandError('Esa semana aún no termina.')
        try:
            r = generar_semana(inicio, fin, simular=options['simular'])
        except JibbleAPIError as e:
            raise CommandError(f'Nómina {inicio} a {fin}: {e} No se generó ningún recibo.') from e
        self.stdout.write(self.style.SUCCESS(
            f"{'Simulación. ' if options['simular'] else ''}Nómina {inicio} a {fin}: {r['personas']} personas con "
            f"asistencia, {r['generados']} recibos, {r['ya_estaban']} ya estaban, {len(r['revisar'])} por revisar."))
