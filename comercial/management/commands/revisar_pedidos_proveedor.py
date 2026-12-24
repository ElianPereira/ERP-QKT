"""Cron diario: pedidos a proveedor de las ventas por venir, facturas por ligar y avisos (Issue #587).

Uso: python manage.py revisar_pedidos_proveedor
"""
from django.core.management.base import BaseCommand

from comercial.services_pedidos import revisar


class Command(BaseCommand):
    help = 'Pone al día los pedidos a proveedor y liga las facturas que corresponden a una sola venta.'

    def handle(self, *args, **options):
        r = revisar()
        self.stdout.write(self.style.SUCCESS(
            f"Ventas revisadas: {r['ventas']}. Facturas ligadas: {r['facturas']}. Sin factura: {r['sin_factura']}."))
