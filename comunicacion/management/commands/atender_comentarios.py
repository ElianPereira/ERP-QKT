from django.core.management.base import BaseCommand

from comunicacion.services_comentarios import APAGADO, modo, repasar


class Command(BaseCommand):
    help = 'Busca comentarios sin contestar en los anuncios y publicaciones de Facebook e Instagram y los contesta.'

    def handle(self, *args, **opciones):
        if modo() == APAGADO:
            self.stdout.write('Kooxi en comentarios está apagado.')
            return
        r = repasar()
        self.stdout.write(f"{r['publicaciones']} publicaciones revisadas, {r['nuevos']} comentarios nuevos, "
                          f"{r['atendidos']} atendidos, {r['fallas']} fallas de Meta.")
