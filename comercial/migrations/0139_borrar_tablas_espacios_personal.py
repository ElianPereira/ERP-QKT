"""
Retiro de Espacios, Ocupación y Personal, paso 2 de 2: borra las tablas.

El conteo del paso 1 en producción (23/12/2026) dio 0 asignaciones y un solo
espacio del catálogo; el propietario aprobó borrarlo. Si hoy hubiera algo más,
la migración falla sin borrar nada. SQL directo porque los modelos ya no están
en el estado de Django desde `0138`.
"""
from django.db import migrations

# Primero las que apuntan a Espacio. (tabla, registros que se aprobó borrar)
TABLAS = (
    ('comercial_asignacionespacio', 0),
    ('comercial_asignacionpersonal', 0),
    ('comercial_espacio', 1),
)


def borrar(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        for tabla, maximo in TABLAS:
            cursor.execute(f'SELECT COUNT(*) FROM {tabla}')  # noqa: S608 — nombres fijos de esta migración
            total = cursor.fetchone()[0]
            if total > maximo:
                raise RuntimeError(f'{tabla} tiene {total} registros (se esperaban {maximo} o menos): no se borró nada.')
    for tabla, _ in TABLAS:
        schema_editor.execute(f'DROP TABLE {tabla}')

    # Django no limpia solo los permisos de un modelo retirado.
    tipos = apps.get_model('contenttypes', 'ContentType').objects.filter(
        app_label='comercial', model__in=[t.removeprefix('comercial_') for t, _ in TABLAS],
    )
    apps.get_model('auth', 'Permission').objects.filter(content_type__in=tipos).delete()
    tipos.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0138_retiro_espacios_personal'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('admin', '0003_logentry_add_action_flag_choices'),
    ]

    operations = [
        migrations.RunPython(borrar, migrations.RunPython.noop),
    ]
