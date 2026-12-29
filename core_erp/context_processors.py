"""Context processors propios del proyecto."""
from django.conf import settings
from django.contrib import admin
from django.utils.functional import SimpleLazyObject


def session_idle(request):
    """
    Expone el timeout de inactividad (en minutos) a las plantillas para que el
    auto-logout del navegador use exactamente el mismo valor que el backend
    (ERP_SESION_INACTIVIDAD_SEGUNDOS), evitando desincronización.
    """
    timeout = getattr(settings, 'ERP_SESION_INACTIVIDAD_SEGUNDOS', 1800)
    return {'session_idle_minutes': max(1, int(timeout) // 60)}


def version_estaticos(request):
    """Sufijo `?v=<commit>` para los estáticos propios del admin (ver
    STATIC_VERSION en settings): cada deploy los descarga de nuevo."""
    version = getattr(settings, 'STATIC_VERSION', '')
    return {'static_v': f'?v={version}' if version else ''}


def salud_programador(request):
    """Aviso solo para superusuarios en el admin cuando el programador único
    lleva más de 30 min sin registrar una corrida (Issue #423)."""
    # La ruta va primero: leer `request.user` abre la sesión y deja
    # `Vary: Cookie` en páginas públicas que deben poder cachearse (Issue #543).
    if not request.path.startswith('/admin/'):
        return {}
    usuario = getattr(request, 'user', None)
    if not (usuario and usuario.is_superuser):
        return {}
    from operaciones.services_programador import salud_programador as salud
    ultima = salud()
    return {'programador_ultima_vuelta': ultima} if ultima else {}


def menu_lateral(request):
    """`available_apps` para las pantallas propias del admin: sin él, el menú lateral sale vacío. Si la vista
    ya pasa `admin.site.each_context`, gana el suyo. Perezoso: solo se calcula cuando la plantilla lo pinta."""
    if not request.path.startswith('/admin/'):   # La ruta va primero (Issue #543, ver salud_programador)
        return {}
    usuario = getattr(request, 'user', None)
    if not (usuario and usuario.is_active and usuario.is_staff):
        return {}
    return {'available_apps': SimpleLazyObject(lambda: admin.site.get_app_list(request))}
