"""Retiro de Hospedaje de la venta (Issue #567). No borra ningún registro.

Oculta del cotizador las habitaciones y la persona extra (las reservaciones ya
hechas las siguen usando) y quita Hospedaje de las preguntas frecuentes. Cada
pregunta se corrige por fragmento: si el propietario la reescribió en el admin,
no se toca y `diagnosticar_retiro_hospedaje` la lista para revisarla a mano.
"""
from django.db import migrations, models

ROLES = ['HABITACION_HOSPEDAJE', 'PERSONA_EXTRA_HOSPEDAJE']
PREGUNTA_HORARIO = '¿A qué hora es la entrada y salida del hospedaje?'
PREGUNTA_NUEVA = '¿Nos podemos quedar a dormir?'
RESPUESTA_NUEVA = (
    'No contamos con hospedaje: la Quinta se entrega completa al terminar tu horario y nadie se '
    'queda a dormir. Las habitaciones se usan solo durante tu evento o pasadía, cuando están '
    'incluidas en lo que contrataste.'
)
FRAGMENTOS = [
    (' En hospedaje no se suben a camas ni sillones, y el depósito en garantía sube $500 por mascota.', ''),
    (' En hospedaje hay horario de silencio de 10:00 p.m. a 8:00 a.m.', ''),
    (' Hospedaje: 4 personas por habitación con comodidad, y hasta 6 más con costo extra (máximo 10).', ''),
    ("La pasadía no incluye quedarse a dormir; para eso tenemos hospedaje en nuestras habitaciones Ka'an y Otoch.",
     'La pasadía no incluye quedarse a dormir.'),
    (' Hospedaje: $500 por habitación, más $500 si llevas mascota.', ''),
    (' En hospedaje: más de 15 días antes del check-in, 100%; de 7 a 15 días, 50%; menos de 7 días, '
     'sin reembolso.', ''),
    ('los de las habitaciones: en Hospedaje y en la Pasadía Premium', 'los de las habitaciones: en la Pasadía Premium'),
]


def retirar(apps, schema_editor):
    Producto = apps.get_model('comercial', 'Producto')
    PreguntaFrecuente = apps.get_model('comercial', 'PreguntaFrecuente')

    Producto.objects.filter(rol_cotizador__in=ROLES).update(visible_cotizador=False)
    PreguntaFrecuente.objects.filter(pregunta=PREGUNTA_HORARIO).update(activo=False)
    for p in PreguntaFrecuente.objects.all():
        texto = p.respuesta
        for viejo, nuevo in FRAGMENTOS:
            texto = texto.replace(viejo, nuevo)
        if texto != p.respuesta:
            PreguntaFrecuente.objects.filter(pk=p.pk).update(respuesta=texto)
    ultimo = PreguntaFrecuente.objects.aggregate(m=models.Max('orden'))['m'] or 0
    PreguntaFrecuente.objects.get_or_create(
        pregunta=PREGUNTA_NUEVA,
        defaults={'respuesta': RESPUESTA_NUEVA, 'activo': True, 'orden': ultimo + 1})


class Migration(migrations.Migration):

    dependencies = [
        ('comercial', '0134_precios_exactos_con_iva'),
    ]

    operations = [
        migrations.RunPython(retirar, migrations.RunPython.noop),
        migrations.DeleteModel(name='ProductoHospedaje'),
        migrations.AlterField(
            model_name="imagenlanding",
            name="seccion",
            field=models.CharField(
                choices=[
                    ("HERO", "Banner principal"),
                    ("NOSOTROS", "Quiénes Somos"),
                    ("EVENTO", "Servicio — Eventos"),
                    ("PASADIA", "Servicio — Pasadía"),
                    ("HOSPEDAJE", "Servicio — Hospedaje (retirado, ya no se muestra)"),
                    ("GALERIA", "Galería de fotos"),
                    ("ZONAS_RESTRINGIDAS", "Mapa de zonas restringidas (cotizador)"),
                ],
                max_length=20,
                verbose_name="Sección",
            ),
        ),
    ]
