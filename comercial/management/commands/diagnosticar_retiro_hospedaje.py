"""Retiro de Hospedaje (Issue #567): qué queda vivo y qué decide el propietario.

Solo lectura. Imprime folios, fechas e importes; nunca nombres ni teléfonos,
porque la salida puede acabar en un log. Se retira cuando no quede ninguna
reservación de Hospedaje por atender.
"""
import re

from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone

from comercial.models import Cotizacion, DepositoGarantia, Descuento, PreguntaFrecuente, Producto

# Lo que un cliente leería como que se puede dormir en la Quinta.
RE_HOSPEDAJE = re.compile(r"hosped|pernoct|dormir|check-?(in|out)|por noche|noches", re.IGNORECASE)
RE_ACLARA = re.compile(r"no (incluye|contamos con|ofrecemos)[^.]*(hosped|pernoct|dormir)", re.IGNORECASE)


def ofrece_hospedaje(texto):
    """True si el texto habla de hospedaje fuera de la frase que lo niega."""
    return bool(RE_HOSPEDAJE.search(RE_ACLARA.sub('', texto or '')))


class Command(BaseCommand):
    help = 'Lista lo que queda por atender del servicio de Hospedaje (solo lectura).'

    def handle(self, *args, **options):
        hoy = timezone.localdate()
        todas = Cotizacion.objects.filter(tipo_servicio='HOSPEDAJE')

        self.stdout.write('== Hospedaje: cotizaciones por estado ==')
        for fila in todas.values('estado').annotate(n=Count('pk')).order_by('estado'):
            self.stdout.write(f"{fila['estado']}: {fila['n']}")

        abiertas = todas.filter(estado__in=Cotizacion.ESTADOS_SIN_APARTAR).order_by('fecha_evento', 'pk')
        con_pago = [c for c in abiertas if c.total_pagado() > 0]
        self._lista('Confirmadas por atender (decide el propietario)',
                    todas.filter(estado='CONFIRMADA', fecha_salida__gte=hoy).order_by('fecha_evento', 'pk'))
        self._lista('Confirmadas con salida ya pasada (falta cerrarlas)',
                    todas.filter(estado='CONFIRMADA').exclude(fecha_salida__gte=hoy).order_by('fecha_evento', 'pk'))
        self._lista('Sin apartar CON pago (decide el propietario)', con_pago)
        self._lista('Sin apartar y sin pago (ya no se pueden pagar)',
                    [c for c in abiertas if c not in con_pago])

        depositos = [d for d in DepositoGarantia.objects.filter(cotizacion__tipo_servicio='HOSPEDAJE')
                     .select_related('cotizacion') if d.en_custodia > 0]
        self._titulo('Depósitos en garantía en custodia', len(depositos))
        for d in depositos:
            self.stdout.write(f'COT-{d.cotizacion_id:03d}: ${d.en_custodia:,.2f}')

        self._titulo('Textos que todavía ofrecen hospedaje', None)
        for p in PreguntaFrecuente.objects.filter(activo=True):
            if ofrece_hospedaje(f'{p.pregunta} {p.respuesta}') and p.pregunta != '¿Nos podemos quedar a dormir?':
                self.stdout.write(f'Pregunta frecuente #{p.pk}: {p.pregunta}')
        for p in Producto.objects.filter(visible_cotizador=True):
            if ofrece_hospedaje(f'{p.nombre} {p.descripcion_corta} {p.descripcion}'):
                self.stdout.write(f'Producto #{p.pk}: {p.nombre}')
        for d in Descuento.objects.filter(activo=True):
            if 'HOSPEDAJE' in (d.tipos_servicio or []):
                self.stdout.write(f'Descuento #{d.pk}: {d.nombre}')

    def _titulo(self, titulo, n):
        self.stdout.write(f'== {titulo}' + (f': {n}' if n is not None else '') + ' ==')

    def _lista(self, titulo, cotizaciones):
        cotizaciones = list(cotizaciones)
        self._titulo(titulo, len(cotizaciones))
        for c in cotizaciones:
            self.stdout.write(
                f'COT-{c.pk:03d} · {c.estado} · {c.fecha_evento} a {c.fecha_salida} · '
                f'total ${c.precio_final:,.2f} · pagado ${c.total_pagado():,.2f}')
