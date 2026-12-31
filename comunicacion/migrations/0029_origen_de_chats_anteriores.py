from django.db import migrations
from django.db.models import Q


def llenar(apps, schema_editor):
    """Los chats anteriores al dato toman su anuncio si lo tienen; los demás llegaron por su cuenta."""
    chats = apps.get_model('comunicacion', 'ConversacionWhatsApp').objects.filter(origen='')
    chats.filter(~Q(anuncio_id='') | ~Q(anuncio_url='')).update(origen='ANUNCIO')
    chats.filter(origen='').update(origen='DIRECTO')


class Migration(migrations.Migration):

    dependencies = [('comunicacion', '0028_redes_mensajes')]

    operations = [migrations.RunPython(llenar, migrations.RunPython.noop)]
