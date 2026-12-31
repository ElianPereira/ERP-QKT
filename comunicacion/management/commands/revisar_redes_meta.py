from django.core.management.base import BaseCommand, CommandError

from comunicacion.services_meta_social import MetaError, PaginaMeta

NECESARIOS = ('pages_read_engagement', 'pages_read_user_content', 'pages_manage_engagement', 'pages_manage_metadata',
              'pages_show_list', 'pages_messaging')
INSTAGRAM = ('instagram_basic', 'instagram_manage_comments', 'instagram_manage_messages')


class Command(BaseCommand):
    help = 'Comprueba el acceso de Kooxi a los comentarios y mensajes de la página; --suscribir activa los avisos de Meta.'

    def add_arguments(self, parser):
        parser.add_argument('--suscribir', action='store_true', help='Pide a Meta avisar de cada comentario y mensaje nuevo.')

    def handle(self, *args, **opciones):
        if not PaginaMeta.configurada():
            raise CommandError('Faltan META_PAGINA_ID o META_PAGINA_TOKEN.')
        pagina = PaginaMeta()
        try:
            if opciones['suscribir']:
                pagina.suscribir()
            d = pagina.diagnostico()
        except MetaError as exc:
            raise CommandError(str(exc)) from exc
        requeridos = NECESARIOS + (INSTAGRAM if d['instagram'] else ())
        faltan = [p for p in requeridos if p not in d['permisos']]
        self.stdout.write(f"Página: {d['pagina']}")
        self.stdout.write(f"Instagram ligado: {d['instagram'] or 'ninguno'}")
        self.stdout.write(f"Permisos que faltan: {', '.join(faltan) or 'ninguno'}")
        self.stdout.write(f"Avisos activos: {', '.join(d['avisos']) or 'ninguno (usa --suscribir)'}")
