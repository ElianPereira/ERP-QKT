"""Datos de la fase 2 del repaso costo-precio-venta (Issue #587). No toca precios ni inventa costos.

- «Quién lo pone» de cada producto, según lo dicho por el propietario.
- La taquiza queda con su proveedor, Trompo Sur (se da de alta si no existe).
- Refrescos y Mezcladores también incluye barman.
"""
from django.db import migrations

from comercial.roles_cotizador import normalizar

NUESTROS = ('brincolin', 'boli', 'mampara', 'estimulacion temprana', 'habitacion')
DE_PROVEEDOR = ('taquiza', 'botana', 'mesero')
ROLES_NUESTROS = ('BASE_EVENTO', 'HORA_EXTRA')


def origen(p):
    n = normalizar(p.nombre)
    if p.es_paquete:
        return ''   # se deduce de lo que incluye
    if p.rol_cotizador:
        return 'PROPIO' if p.rol_cotizador in ROLES_NUESTROS else ''
    if p.componente_barra:
        return 'COMPRADO'
    if any(t in n for t in NUESTROS):
        return 'PROPIO'
    if p.grupo_cotizador == 'MOBILIARIO' or any(t in n for t in DE_PROVEEDOR):
        return 'SUBCONTRATADO'
    return ''


def aplicar(apps, schema_editor):
    Producto = apps.get_model('comercial', 'Producto')
    Proveedor = apps.get_model('comercial', 'Proveedor')
    for p in Producto.objects.all():
        cambios = {}
        if not p.origen and origen(p):
            cambios['origen'] = origen(p)
        if not p.proveedor_id and not p.es_paquete and 'taquiza' in normalizar(p.nombre):
            proveedor = Proveedor.objects.filter(nombre__icontains='trompo').order_by('pk').first() \
                or Proveedor.objects.create(nombre='Trompo Sur')
            cambios['proveedor_id'] = proveedor.pk
        if p.componente_barra == 'REFRESCOS' and p.descripcion_corta == 'Incluye hielo y vasos.':
            cambios['descripcion_corta'] = 'Incluye barman, hielo y vasos.'
        if cambios:
            Producto.objects.filter(pk=p.pk).update(**cambios)
            print(f'  [costos] {p.nombre}: {cambios}')


class Migration(migrations.Migration):

    dependencies = [('comercial', '0144_costo_producto')]

    operations = [migrations.RunPython(aplicar, migrations.RunPython.noop)]
