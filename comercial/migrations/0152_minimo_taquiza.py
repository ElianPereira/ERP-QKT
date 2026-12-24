"""La taquiza se cobra como mínimo por 50 personas, como ya decía su descripción. No toca cotizaciones."""
from django.db import migrations


def taquiza(apps, schema_editor):
    apps.get_model('comercial', 'Producto').objects.filter(
        nombre__iexact='Servicio de Taquiza y Botanas', cantidad_por_persona=True, minimo_personas__isnull=True,
    ).update(minimo_personas=50)


class Migration(migrations.Migration):

    dependencies = [('comercial', '0151_minimo_personas')]

    operations = [migrations.RunPython(taquiza, migrations.RunPython.noop)]
