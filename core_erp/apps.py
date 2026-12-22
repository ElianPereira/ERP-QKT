from django.contrib.auth.apps import AuthConfig


class QktAuthConfig(AuthConfig):
    """Renombra el grupo 'Authentication and Authorization' del admin."""
    verbose_name = "Usuarios"

    def ready(self):
        super().ready()
        from django.contrib.auth.signals import user_logged_in, user_login_failed

        from core_erp import (
            checks,  # noqa: F401  (registra los system checks)
            ratelimit,
        )
        from core_erp.formatos import enteros_sin_separador

        enteros_sin_separador()

        def _fallo(sender, credentials=None, request=None, **kwargs):
            ratelimit.registrar_login_fallido(request, (credentials or {}).get('username'))

        def _exito(sender, request=None, user=None, **kwargs):
            ratelimit.limpiar_intentos_login(request, getattr(user, 'username', None))

        user_login_failed.connect(_fallo, dispatch_uid='qkt_login_fallido', weak=False)
        user_logged_in.connect(_exito, dispatch_uid='qkt_login_exitoso', weak=False)
