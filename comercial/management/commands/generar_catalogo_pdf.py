"""Genera y publica el PDF del catálogo de cada servicio si cambió algo (Issue #563, Fase 3).

Corre en el programador cada 15 min; sin cambios no hace nada.
"""
from django.core.management.base import BaseCommand

from comercial.services_catalogo import SERVICIOS
from comercial.services_catalogo_pdf import publicar


class Command(BaseCommand):
    help = 'Genera el PDF del catálogo de Eventos y Pasadía si cambiaron sus datos.'

    def add_arguments(self, parser):
        parser.add_argument('--forzar', action='store_true', help='Generar aunque no haya cambios.')

    def handle(self, *args, **opciones):
        for servicio in SERVICIOS.values():
            r = publicar(servicio, forzar=opciones['forzar'])
            if r['estado'] == 'generado':
                self.stdout.write(f"{servicio}: generado {r['archivo']} ({r['tamano']:,} bytes)")
            else:
                self.stdout.write(f'{servicio}: sin cambios')
