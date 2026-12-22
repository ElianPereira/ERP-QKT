"""
Recupera el precio con IVA que se capturó en cada producto de precio fijo.

La base sin IVA se guardaba con 2 decimales (y después con 4), así que
$2,400.00 quedaba en 2068.97 y se exhibía como $2,400.01. Aquí se vuelve a
calcular la base con 6 decimales a partir del precio con IVA:

- Base a centavos: si al centavo de lo exhibido hay un precio en pesos
  cerrados que produce justo esa base, ese es el que se tecleó
  (2068.97 -> $2,400.00). Hay a lo más uno.
- En cualquier otro caso se conserva el precio que ya mostraba el admin;
  solo gana decimales.

Idempotente: una base ya corregida regresa al mismo precio y a la misma base.
No toca cotizaciones: sus conceptos guardan su propio precio.
"""
from decimal import Decimal

from django.db import migrations

from core_erp.impuestos import centavos, con_iva, sin_iva, sin_iva_preciso

CENTAVO = Decimal('0.01')


def precio_capturado(base):
    exhibido = con_iva(base)
    if base == centavos(base):
        for candidato in (exhibido, exhibido - CENTAVO, exhibido + CENTAVO):
            if candidato == candidato.to_integral_value() and sin_iva(candidato) == base:
                return candidato
    return exhibido


def corregir(apps, schema_editor):
    Producto = apps.get_model('comercial', 'Producto')
    for pk, nombre, base in (Producto.objects.filter(precio_venta_fijo__gt=0)
                             .order_by('pk').values_list('pk', 'nombre', 'precio_venta_fijo')):
        precio = precio_capturado(base)
        nueva = sin_iva_preciso(precio)
        if nueva == base:
            continue
        Producto.objects.filter(pk=pk).update(precio_venta_fijo=nueva)
        antes = con_iva(centavos(base))
        if antes != precio:
            print(f'  {nombre}: ${antes:,.2f} -> ${precio:,.2f} con IVA')


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0133_precio_seis_decimales'),
    ]

    operations = [
        migrations.RunPython(corregir, migrations.RunPython.noop),
    ]
