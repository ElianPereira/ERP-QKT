"""El mobiliario se pide listo 2 horas antes del evento; lo demás queda en 1 hora. Se ajusta en Costos."""
from django.db import migrations


def mobiliario(apps, schema_editor):
    apps.get_model('comercial', 'Producto').objects.filter(grupo_cotizador='MOBILIARIO').update(minutos_antes=120)


class Migration(migrations.Migration):

    dependencies = [('comercial', '0148_hora_limite_proveedor')]

    operations = [migrations.RunPython(mobiliario, migrations.RunPython.noop)]
