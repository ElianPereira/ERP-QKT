"""Diario: reproceso de correos con acuses pendientes, recordatorios del pago de impuestos, aviso de recargos y líneas de captura vencidas."""
from django.core.management.base import BaseCommand

from contabilidad.services_impuestos import revisar_vencimientos
from contabilidad.services_impuestos_correo import reprocesar_pendientes


class Command(BaseCommand):
    help = "Recuerda a Dirección el pago de impuestos y pide al contador una línea nueva si se venció."

    def handle(self, *args, **options):
        correos = reprocesar_pendientes()
        conteo = revisar_vencimientos()
        self.stdout.write(f"Correos de impuestos reprocesados con éxito: {correos}")
        self.stdout.write(
            f"Recordatorios: {conteo['recordatorios']} · avisos de recargos: {conteo['recargos']} · "
            f"líneas vencidas: {conteo['vencidas']}")
