"""«Constantes» sale del ERP: sus costos de barra pasan a `CostosBarra`.

La tabla `comercial_constantesistema` NO se borra aquí: la versión anterior la sigue
leyendo mientras este deploy corre. La quita la migración siguiente, en otro deploy.
"""
import django.core.validators
import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


CLAVE_A_CAMPO = {
    'PRECIO_HIELO_20KG': 'hielo',
    'PRECIO_REFRESCO_2L': 'refresco',
    'PRECIO_AGUA_GAL': 'agua',
    'PRECIO_ALC_NAC': 'alcohol_nacional',
    'PRECIO_ALC_PREM': 'alcohol_premium',
    'COSTO_BARMAN': 'barman',
    'COSTO_AUXILIAR': 'auxiliar',
    'COSTO_EXTRA_BARRA': 'extra',
}


def copiar_costos(apps, schema_editor):
    """Una fila con lo capturado en Constantes; lo demás queda en su costo por defecto."""
    CostosBarra = apps.get_model('comercial', 'CostosBarra')
    if CostosBarra.objects.exists():
        return
    valores = apps.get_model('comercial', 'ConstanteSistema').objects.filter(
        clave__in=CLAVE_A_CAMPO).values_list('clave', 'valor')
    CostosBarra.objects.create(**{CLAVE_A_CAMPO[clave]: valor for clave, valor in valores})


class Migration(migrations.Migration):

    dependencies = [
        ("comercial", "0138_retiro_espacios_personal"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CostosBarra",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "hielo",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("90.00"),
                        help_text="Por bolsa de 20 kg.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Hielo (bolsa de 20 kg)",
                    ),
                ),
                (
                    "refresco",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("22.00"),
                        help_text="Por LITRO, no por botella.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Refresco y mezcladores (litro)",
                    ),
                ),
                (
                    "agua",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("10.00"),
                        help_text="Por LITRO, no por garrafón.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Agua (litro)",
                    ),
                ),
                (
                    "cerveza",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("42.00"),
                        help_text="Por caguama.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Cerveza (caguama)",
                    ),
                ),
                (
                    "alcohol_nacional",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("380.00"),
                        help_text="Por botella.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Licor nacional (botella)",
                    ),
                ),
                (
                    "alcohol_premium",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("1150.00"),
                        help_text="Por botella.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Licor premium (botella)",
                    ),
                ),
                (
                    "ginebra",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("550.00"),
                        help_text="Por botella; se usa en Mixología.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Ginebra (botella)",
                    ),
                ),
                (
                    "insumos_cocteleria",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("15.00"),
                        help_text="Fruta, jarabes, etc. Por trago.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Coctelería básica (insumos por trago)",
                    ),
                ),
                (
                    "insumos_mixologia",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("28.00"),
                        help_text="Fruta, jarabes, etc. Por trago.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Mixología (insumos por trago)",
                    ),
                ),
                (
                    "barman",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("1200.00"),
                        help_text="Por persona, por evento.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Bartender (por evento)",
                    ),
                ),
                (
                    "auxiliar",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("800.00"),
                        help_text="Por persona, por evento.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Auxiliar (por evento)",
                    ),
                ),
                (
                    "extra",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("0.00"),
                        help_text="Cargo fijo por evento que se suma a toda barra.",
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0"))
                        ],
                        verbose_name="Costo extra (por evento)",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="Creado"),
                ),
                (
                    "updated_at",
                    models.DateTimeField(auto_now=True, verbose_name="Actualizado"),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Actualizado por",
                    ),
                ),
            ],
            options={
                "verbose_name": "Costos de la barra",
                "verbose_name_plural": "Costos",
            },
        ),
        migrations.RunPython(copiar_costos, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.DeleteModel(name="ConstanteSistema")],
        ),
    ]
