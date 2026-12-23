"""Desactiva la pregunta que compara camas y vista de Ka'an y Otoch (Issue #567).

Se lee como oferta de hospedaje. No borra el registro.
"""
from django.core.cache import cache
from django.db import migrations, transaction

PREGUNTA = "¿Qué diferencia hay entre las habitaciones Ka'an y Otoch (camas, tamaño, decoración, vista)?"


def desactivar(apps, schema_editor):
    apps.get_model('comercial', 'PreguntaFrecuente').objects.filter(pregunta=PREGUNTA).update(activo=False)
    # `update()` no dispara la señal que renueva la landing (services_landing.CLAVE).
    transaction.on_commit(lambda: cache.delete('landing:contexto:v1'))


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0136_hospedaje_cierre'),
    ]

    operations = [
        migrations.RunPython(desactivar, migrations.RunPython.noop),
    ]
