"""Nombres de los grupos iguales al puesto: Ventas → Encargado, Vendedor → Ventas y Nómina → Staff.

Cambia el nombre del mismo renglón, así cada usuario conserva su grupo. El orden importa: «Ventas»
queda libre antes de dárselo a la vendedora. Si un nombre nuevo ya está ocupado, falla sin cambiar nada:
juntar dos grupos le daría a alguien permisos que nadie aprobó.
"""
from django.db import migrations

CAMBIOS = (('Ventas', 'Encargado'), ('Vendedor', 'Ventas'), ('Nómina', 'Staff'))


def _renombrar(apps, cambios):
    Group = apps.get_model('auth', 'Group')
    for viejo, nuevo in cambios:
        grupo = Group.objects.filter(name=viejo).first()
        if grupo is None:
            continue
        if Group.objects.filter(name=nuevo).exists():
            raise RuntimeError(f'Ya existe un grupo «{nuevo}»: renómbralo o bórralo antes de actualizar.')
        grupo.name = nuevo
        grupo.save(update_fields=['name'])


def adelante(apps, schema_editor):
    _renombrar(apps, CAMBIOS)


def atras(apps, schema_editor):
    _renombrar(apps, [(nuevo, viejo) for viejo, nuevo in reversed(CAMBIOS)])


class Migration(migrations.Migration):
    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('comercial', '0152_minimo_taquiza'),
    ]

    operations = [migrations.RunPython(adelante, atras)]
