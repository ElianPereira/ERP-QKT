"""Cierre del retiro de Hospedaje (Issue #567). No borra ningún registro.

Desactiva las tres preguntas frecuentes que aún lo daban por vigente (las
listó el diagnóstico en producción; se buscan por su texto exacto) y actualiza
dos textos de ayuda.
"""
from django.core.cache import cache
from django.db import migrations, models, transaction

PREGUNTAS = [
    '¿El hospedaje incluye uso de la alberca y en qué horario?',
    '¿Las habitaciones de hospedaje tienen aire acondicionado?',
    "¿Dónde puedo ver fotos y videos de las habitaciones de hospedaje Ka'an y Otoch?",
]


def desactivar(apps, schema_editor):
    PreguntaFrecuente = apps.get_model('comercial', 'PreguntaFrecuente')
    PreguntaFrecuente.objects.filter(pregunta__in=PREGUNTAS).update(activo=False)
    # `update()` no dispara la señal que renueva la landing (services_landing.CLAVE).
    transaction.on_commit(lambda: cache.delete('landing:contexto:v1'))


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0135_retiro_hospedaje'),
    ]

    operations = [
        migrations.RunPython(desactivar, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='cotizacion',
            name='impuesto_hospedaje',
            field=models.DecimalField(
                decimal_places=2, default=0.0, max_digits=10, verbose_name='Impuesto al hospedaje (ISH)',
                help_text='Impuesto estatal al hospedaje. Solo en reservaciones de Hospedaje anteriores al '
                          'retiro del servicio.'),
        ),
        migrations.AlterField(
            model_name='cotizacion',
            name='tasa_ish_aplicada',
            field=models.DecimalField(
                decimal_places=4, default=0, max_digits=6, verbose_name='Tasa de ISH aplicada',
                help_text='Tasa de ISH con la que se cotizó una reservación de Hospedaje. Dato histórico: '
                          'ninguna cotización nueva la lleva.'),
        ),
    ]
