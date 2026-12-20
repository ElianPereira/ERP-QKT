"""Horarios de visita acordados con la persona de Ventas.

Bloques de su propuesta (docs/ventas/propuesta_referencia.html y
docs/guia_ventas.md): 10:00–13:00 y 16:00–20:00, citas de 60 minutos, todos
los días. Los días con Evento, Pasadía o bloqueo ya los excluye
`horarios_disponibles`. Los horarios anteriores se desactivan, no se borran.
"""
from datetime import time

from django.db import migrations

BLOQUES = [(time(10, 0), time(13, 0)), (time(16, 0), time(20, 0))]
DURACION = 60


def aplicar(apps, schema_editor):
    HorarioVisita = apps.get_model('comunicacion', 'HorarioVisita')
    deseados = {(dia, ini, fin) for dia in range(7) for ini, fin in BLOQUES}
    for h in HorarioVisita.objects.filter(activo=True):
        clave = (h.dia_semana, h.hora_inicio, h.hora_fin)
        if clave in deseados and h.duracion_minutos == DURACION:
            deseados.discard(clave)
        else:
            h.activo = False
            h.save(update_fields=['activo', 'updated_at'])
    for dia, ini, fin in sorted(deseados):
        HorarioVisita.objects.create(dia_semana=dia, hora_inicio=ini, hora_fin=fin,
                                     duracion_minutos=DURACION, activo=True)


class Migration(migrations.Migration):
    dependencies = [('comunicacion', '0022_equipo_de_apoyo')]
    operations = [migrations.RunPython(aplicar, migrations.RunPython.noop)]
