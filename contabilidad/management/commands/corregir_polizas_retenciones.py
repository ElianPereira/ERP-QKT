"""
Cuadra las pólizas que quedaron descuadradas por las retenciones antes de la migración 0048:

- Pago o reembolso de un cliente persona moral: sin `ISR_RETENIDO_CLIENTES` configurada, el signal omitía
  el renglón del ISR que retuvo el cliente. Se agrega ese renglón (113.02) por la diferencia exacta.
- Compra con retenciones o descuento en el CFDI: el gasto se cargaba por el subtotal y la contrapartida por
  el total, sin los pasivos de lo retenido. Se corrige el cargo al gasto y se agregan las retenciones por
  enterar (208.02/208.03).

Edita en sitio (mismo folio) y nunca toca la línea de bancos, así que lo ya conciliado sigue ligado. Se
salta lo que cae en un periodo cerrado (`SaldoApertura` aplicado) y lo que no se puede explicar con la
retención. Simula por defecto; `--aplicar` escribe. `--desde` acota por fecha de la póliza.

Uso:  python manage.py corregir_polizas_retenciones [--desde 2026-07-01] [--aplicar]
"""
from datetime import date
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum

from comercial.models import Compra, Pago
from contabilidad.models import MovimientoContable, Poliza, SaldoApertura
from contabilidad.signals import get_cuenta, lineas_poliza_compra

CERO = Decimal('0.00')


def _diferencia(poliza):
    s = poliza.movimientos.aggregate(d=Sum('debe'), h=Sum('haber'))
    return (s['d'] or CERO) - (s['h'] or CERO)


def _cerrado(poliza):
    return SaldoApertura.objects.filter(aplicado=True, fecha_corte__gte=poliza.fecha).exists()


class Command(BaseCommand):
    help = 'Cuadra pólizas descuadradas por retenciones (simula por defecto)'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Escribe los cambios.')
        parser.add_argument('--desde', help='Solo pólizas con fecha >= AAAA-MM-DD.')

    def handle(self, *args, **options):
        polizas = Poliza.objects.exclude(estado='CANCELADA').order_by('fecha', 'pk')
        if options['desde']:
            try:
                polizas = polizas.filter(fecha__gte=date.fromisoformat(options['desde']))
            except ValueError as e:
                raise CommandError('--desde debe tener formato AAAA-MM-DD.') from e
        aplicar = options['aplicar']
        if not aplicar:
            self.stdout.write(self.style.WARNING('SIMULACIÓN — no se escribe nada\n'))

        corregidas, omitidas = 0, 0
        for poliza, propuesta in self._propuestas(polizas):
            if isinstance(propuesta, str):
                omitidas += 1
                self.stdout.write(f"  OMITIDA {poliza.folio} ({poliza.fecha}): {propuesta}")
                continue
            corregidas += 1
            self.stdout.write(f"  {poliza.folio} ({poliza.fecha}): " + '; '.join(d for d, _ in propuesta))
            if aplicar:
                with transaction.atomic():
                    for _, cambio in propuesta:
                        cambio()
                    if _diferencia(poliza) != CERO:
                        raise CommandError(f"{poliza.folio} seguiría descuadrada: se revirtió.")
        verbo = 'Corregidas' if aplicar else 'Por corregir'
        self.stdout.write(self.style.SUCCESS(f"\n{verbo}: {corregidas} · omitidas: {omitidas}"))

    def _propuestas(self, polizas):
        ct_pago, ct_compra = (ContentType.objects.get_for_model(m) for m in (Pago, Compra))
        for poliza in polizas.filter(content_type__in=(ct_pago, ct_compra)):
            diferencia = _diferencia(poliza)
            if diferencia == CERO:
                continue
            if _cerrado(poliza):
                yield poliza, "periodo cerrado"
            elif poliza.content_type_id == ct_pago.pk:
                yield poliza, self._pago(poliza, diferencia)
            else:
                yield poliza, self._compra(poliza, diferencia)

    def _pago(self, poliza, diferencia):
        pago = Pago.objects.filter(pk=poliza.object_id).select_related('cotizacion').first()
        cuenta = get_cuenta('ISR_RETENIDO_CLIENTES')
        if pago is None or cuenta is None:
            return "sin pago o sin ISR_RETENIDO_CLIENTES configurada"
        retencion = pago.cotizacion.retencion_isr or CERO
        if retencion <= 0 or abs(diferencia) > retencion or poliza.movimientos.filter(cuenta=cuenta).exists():
            return f"descuadre de {diferencia} que no se explica por el ISR retenido"
        # Pago: faltó el cargo (debe < haber). Reembolso: faltó el abono (debe > haber).
        debe, haber = (-diferencia, CERO) if diferencia < 0 else (CERO, diferencia)
        texto = "ISR retenido por cliente (1.25%)" if debe else "Reverso ISR retenido por cliente"
        return [(f"agrega {cuenta.codigo_sat} {'debe' if debe else 'haber'} {abs(diferencia)}",
                 lambda: MovimientoContable.objects.create(
                     poliza=poliza, cuenta=cuenta, debe=debe, haber=haber, concepto=texto,
                     referencia=f"COT-{pago.cotizacion_id:03d}"))]

    def _compra(self, poliza, diferencia):
        compra = Compra.objects.filter(pk=poliza.object_id).first()
        if compra is None:
            return "sin compra"
        lineas, faltantes = lineas_poliza_compra(compra)
        if faltantes:
            return f"faltan {', '.join(faltantes)}"
        gasto = lineas[0]
        actual = poliza.movimientos.filter(cuenta=gasto[0], debe__gt=0).first()
        contra = poliza.movimientos.filter(haber=compra.total).first()
        cuentas_ret = {get_cuenta('ISR_RETENIDO_PROVEEDORES'), get_cuenta('IVA_RETENIDO_PROVEEDORES')} - {None}
        retenciones = [linea for linea in lineas if linea[0] in cuentas_ret]
        if actual is None or contra is None:
            return f"descuadre de {diferencia} con renglones que no reconozco"

        def corregir():
            MovimientoContable.objects.filter(pk=actual.pk).update(debe=gasto[1])
            for cuenta, debe, haber, concepto, referencia in retenciones:
                if not poliza.movimientos.filter(cuenta=cuenta, haber=haber).exists():
                    MovimientoContable.objects.create(poliza=poliza, cuenta=cuenta, debe=debe, haber=haber,
                                                      concepto=concepto, referencia=referencia)

        detalle = f"gasto {actual.debe} → {gasto[1]}" + ''.join(
            f", agrega {c.codigo_sat} haber {h}" for c, _, h, _, _ in retenciones)
        return [(detalle, corregir)]
