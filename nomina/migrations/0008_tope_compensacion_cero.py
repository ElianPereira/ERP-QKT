from decimal import Decimal

from django.db import migrations, models


def tope_en_cero(apps, schema_editor):
    """Decisión de Dirección (11/12/2026): nunca se compensan cancelaciones contra comisiones futuras.
    Solo baja el tope (favorece a la vendedora); no toca ningún otro dato de las Condiciones."""
    CondicionesPago = apps.get_model('nomina', 'CondicionesPago')
    CondicionesPago.objects.filter(tope_compensacion__gt=0).update(tope_compensacion=Decimal('0.0000'))


class Migration(migrations.Migration):

    dependencies = [
        ('nomina', '0007_expediente_condiciones'),
    ]

    operations = [
        migrations.AlterField(
            model_name='condicionespago',
            name='tope_compensacion',
            field=models.DecimalField(
                decimal_places=4, default=Decimal('0.0000'), max_digits=5,
                help_text='Fracción máxima de cada pago de comisiones con la que se compensa un saldo en contra. '
                          '0 = nunca se compensa: la Quinta absorbe como costo lo revertido por cancelaciones.',
                verbose_name='Tope de compensación'),
        ),
        migrations.RunPython(tope_en_cero, migrations.RunPython.noop),
    ]
