"""Datos de la fase 1 del repaso costo-precio-venta (2026-12-23). No toca precios.

- Marca qué parte de la barra surte cada bebida ya capturada, por su nombre.
- Dice en el catálogo qué incluye la barra (solo donde no había descripción corta).
- «Mobilairio» → «Mobiliario» y el mesero, de Otros a Servicios.
"""
from django.db import migrations

from comercial.roles_cotizador import normalizar

EXACTOS = {
    'refrescos y mezcladores': 'REFRESCOS',
    'cerveza nacional': 'CERVEZA',
    'licores nacionales': 'LICOR_NACIONAL',
    'licores premium': 'LICOR_PREMIUM',
}
PREFIJOS = (('cocteler', 'COCTELERIA'), ('mixolog', 'MIXOLOGIA'))
DESCRIPCIONES = {
    'CERVEZA': 'Incluye barman, hielo y vasos.',
    'LICOR_NACIONAL': 'Incluye barman, hielo y vasos. Se acompaña con Refrescos y Mezcladores.',
    'LICOR_PREMIUM': 'Incluye barman, hielo y vasos. Se acompaña con Refrescos y Mezcladores.',
    'REFRESCOS': 'Incluye hielo y vasos.',
}


def componente(nombre):
    n = normalizar(nombre)
    return EXACTOS.get(n) or next((clave for prefijo, clave in PREFIJOS if n.startswith(prefijo)), '')


def aplicar(apps, schema_editor):
    Producto = apps.get_model('comercial', 'Producto')
    for p in Producto.objects.all():
        cambios = {}
        if not p.componente_barra and not p.es_paquete and componente(p.nombre):
            cambios['componente_barra'] = componente(p.nombre)
            if not p.descripcion_corta and cambios['componente_barra'] in DESCRIPCIONES:
                cambios['descripcion_corta'] = DESCRIPCIONES[cambios['componente_barra']]
        if 'Mobilairio' in p.nombre:
            cambios['nombre'] = p.nombre.replace('Mobilairio', 'Mobiliario')
        if p.grupo_cotizador == 'OTRO' and normalizar(p.nombre).startswith('servicio de mesero'):
            cambios['grupo_cotizador'] = 'SERVICIOS'
        if cambios:
            Producto.objects.filter(pk=p.pk).update(**cambios)
            print(f'  [barra] {p.nombre}: {cambios}')


class Migration(migrations.Migration):

    dependencies = [('comercial', '0142_componente_barra')]

    operations = [migrations.RunPython(aplicar, migrations.RunPython.noop)]
