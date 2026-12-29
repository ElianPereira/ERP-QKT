"""Cron cada 15 minutos: mensajes de Kooxi a proveedores (Issue #587, fase 5).

Uso: python manage.py coordinar_proveedores
"""
from django.core.management.base import BaseCommand

from comercial.services_proveedores_wa import ejecutar


class Command(BaseCommand):
    help = 'Manda a los proveedores lo que toca y pasa a Dirección lo que nadie contestó.'

    def handle(self, *args, **options):
        r = ejecutar()
        self.stdout.write(self.style.SUCCESS(f"Enviados: {r['enviadas']}. Sin respuesta: {r['sin_respuesta']}."))
