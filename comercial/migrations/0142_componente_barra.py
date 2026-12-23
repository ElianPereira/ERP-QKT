"""Qué parte de la barra surte cada producto (lista de compras y Hoja de operación)."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("comercial", "0141_borrar_tabla_constantes"),
    ]

    operations = [
        migrations.AddField(
            model_name="producto",
            name="componente_barra",
            field=models.CharField(
                blank=True,
                choices=[
                    ("REFRESCOS", "Refrescos y mezcladores"),
                    ("CERVEZA", "Cerveza"),
                    ("LICOR_NACIONAL", "Licores nacionales"),
                    ("LICOR_PREMIUM", "Licores premium"),
                    ("COCTELERIA", "Coctelería clásica"),
                    ("MIXOLOGIA", "Mixología / coctelería de autor"),
                ],
                help_text="Solo para bebidas: qué surte este producto. Con esto el sistema arma la lista de compras y la Hoja de operación. Vacío en lo que no es barra.",
                max_length=15,
                verbose_name="Parte de la barra",
            ),
        ),
    ]
