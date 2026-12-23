"""
Retiro de Espacios, Ocupación y Personal, paso 1 de 2.

Los modelos salen solo del estado de Django: **las tablas y sus datos se
quedan**, porque la versión anterior sigue atendiendo mientras corre el deploy.
El paso 2 las borra (y limpia sus permisos) después de revisar el conteo que
esta migración deja en el log.
"""
from django.db import migrations

MODELOS = ('Espacio', 'AsignacionEspacio', 'AsignacionPersonal')


def contar(apps, schema_editor):
    totales = ', '.join(f"{m}={apps.get_model('comercial', m).objects.count()}" for m in MODELOS)
    print(f'\n  [retiro espacios/personal] registros guardados: {totales}')


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0137_faq_habitaciones'),
    ]

    operations = [
        migrations.RunPython(contar, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(name='AsignacionEspacio'),
                migrations.DeleteModel(name='AsignacionPersonal'),
                migrations.DeleteModel(name='Espacio'),
            ],
        ),
    ]
