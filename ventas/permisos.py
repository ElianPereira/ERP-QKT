"""Grupo `Ventas`, el de la vendedora (Issue #505): quién es y qué no puede ver ni hacer."""
GRUPO_VENTAS = 'Ventas'   # el encargado es el grupo «Encargado»


def es_vendedor(usuario) -> bool:
    """Usuario del grupo Ventas que no es Dirección. Un superusuario nunca queda limitado."""
    if not getattr(usuario, 'is_authenticated', False) or usuario.is_superuser:
        return False
    return usuario.groups.filter(name=GRUPO_VENTAS).exists()


def no_para_vendedor(vista):
    """Decorador: la vista financiera no se abre al grupo Ventas aunque tenga el permiso de modelo
    (los reportes de ventas comparten `view_cotizacion`/`view_pago` con el trabajo diario)."""
    from functools import wraps

    from django.core.exceptions import PermissionDenied

    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if es_vendedor(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return envuelta
