"""Genera las versiones WebP ligeras de las imágenes públicas que no las tengan (Issue #563).

Las imágenes nuevas las generan solas al subirse; este comando cubre las anteriores y cualquier
generación que haya fallado. Lo corre el programador cada hora; sin pendientes no hace nada.
"""
from django.core.management.base import BaseCommand

from comercial.services_imagenes import generar_pendientes


class Command(BaseCommand):
    help = 'Genera las versiones ligeras (WebP) de las imágenes públicas que falten.'

    def add_arguments(self, parser):
        parser.add_argument('--limite', type=int, default=50)

    def handle(self, *args, **opciones):
        hechas, fallidas = generar_pendientes(opciones['limite'])
        self.stdout.write(f'Imágenes con versiones nuevas: {hechas}. Con error: {fallidas}.')
