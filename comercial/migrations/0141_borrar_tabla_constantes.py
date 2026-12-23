"""Retiro de «Constantes», paso 2 de 2: borra la tabla y sus permisos.

Lo que seguía en uso ya vive en `CostosBarra` (copiado por `0139`) y en
`Cotizacion.PORCENTAJE_PRIMER_PAGO`. SQL directo porque el modelo salió del
estado de Django en `0139`. No es reversible.
"""
from django.db import migrations


def borrar(apps, schema_editor):
    schema_editor.execute('DROP TABLE IF EXISTS comercial_constantesistema')

    # Django no limpia solo los permisos de un modelo retirado.
    tipos = apps.get_model('contenttypes', 'ContentType').objects.filter(
        app_label='comercial', model='constantesistema',
    )
    apps.get_model('auth', 'Permission').objects.filter(content_type__in=tipos).delete()
    tipos.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0140_borrar_tablas_espacios_personal'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('admin', '0003_logentry_add_action_flag_choices'),
    ]

    operations = [
        migrations.RunPython(borrar, migrations.RunPython.noop),
    ]
