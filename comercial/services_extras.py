"""Productos adicionales que un cliente puede agregar a su evento o pasadía.

Los comparten el cotizador web (`api_productos_cotizador`) y Kooxi: qué se ofrece sale de
`extras_disponibles` y qué se puede combinar, de `revisar_extras`. Los importes no viven aquí:
los calcula `views_cotizador.estimar_total` con las mismas líneas de la cotización real.
"""
from .models import Producto

FILTRO_SERVICIO = {'EVENTO': 'cotizador_evento', 'PASADIA': 'cotizador_pasadia'}


def _id(valor):
    return int(valor) if str(valor or '').strip().isdecimal() else None


def extras_disponibles(servicio, paquete_id=None):
    """Productos visibles que se agregan aparte: sin paquetes, sin líneas base (se cobrarían dos
    veces) y sin lo que el paquete elegido ya trae."""
    filtro = {'visible_cotizador': True, 'rol_cotizador': ''}
    if servicio in FILTRO_SERVICIO:
        filtro[FILTRO_SERVICIO[servicio]] = True
    productos = Producto.objects.filter(**filtro).exclude(es_paquete=True)
    paquete_id = _id(paquete_id)
    if paquete_id:
        productos = productos.exclude(incluido_en_paquetes__producto_padre_id=paquete_id)
    return productos.order_by('grupo_cotizador', 'orden_cotizador', 'nombre')


def requiere_refrescos(producto):
    return producto.componente_barra in Producto.LICORES_BASE or producto.requiere_licor


def revisar_extras(servicio, extras_ids, paquete_id=None):
    """`(ids, error)` de una selección: sin repetidos, y `error` vacío si se puede contratar junta."""
    if not isinstance(extras_ids, (list, tuple)):
        extras_ids = [extras_ids] if extras_ids else []
    ids = list(dict.fromkeys(_id(x) for x in extras_ids))
    if not ids:
        return [], ''

    disponibles = {p.id: p for p in extras_disponibles(servicio, paquete_id)}
    paquete_id = _id(paquete_id)
    incluidos = {}
    if paquete_id:
        incluidos = {p.id: p for p in Producto.objects.filter(incluido_en_paquetes__producto_padre_id=paquete_id)}
    for i in ids:
        if i in incluidos:
            return [], f'{incluidos[i].nombre} ya viene incluido en ese paquete: no se agrega ni se cobra aparte.'
        if i not in disponibles or disponibles[i].sugerencia_precio() <= 0:
            return [], 'Uno de los productos adicionales no está disponible para ese servicio.'

    elegidos = [disponibles[i] for i in ids]
    por_grupo = {}
    for p in elegidos:
        otro = por_grupo.setdefault(p.grupo_exclusion, p) if p.grupo_exclusion else p
        if otro is not p:
            return [], f'{otro.nombre} y {p.nombre} no se combinan: hay que elegir uno.'

    barra = {p.componente_barra for p in [*elegidos, *incluidos.values()]}
    for p in elegidos:
        if p.requiere_licor and not barra & set(Producto.LICORES_BASE):
            return [], f'{p.nombre} necesita que se agreguen también licores nacionales o premium.'
    if 'REFRESCOS' not in barra and any(d.componente_barra == 'REFRESCOS' for d in disponibles.values()):
        for p in elegidos:
            if requiere_refrescos(p):
                return [], f'{p.nombre} necesita que se agreguen también refrescos y mezcladores.'
    return ids, ''
