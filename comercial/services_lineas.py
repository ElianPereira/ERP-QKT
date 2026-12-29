"""Conceptos automáticos de una cotización capturada en el admin.

Las cantidades y las líneas base salen de las mismas reglas que el cotizador
web (`Producto.cantidad_para` y `_lineas_cotizador`), para que la vendedora, la
página y Kooxi cobren igual. Solo actúa mientras el precio está abierto
(BORRADOR/COTIZADA): en una venta confirmada nada se mueve solo, se avisa.
"""
from decimal import Decimal

from .models import ItemCotizacion
from .views_cotizador import HORAS_BASE_EVENTO, HORAS_PASADIA, _lineas_cotizador

PERSONAS_INCLUIDAS_PASADIA = 20
ROLES_BASE = ('BASE_EVENTO', 'BASE_PASADIA', 'BASE_PASADIA_BASICO', 'BASE_PASADIA_PREMIUM')


def cantidad_automatica(producto, personas, horas):
    """Unidades que cobraría el cotizador web de ese producto. 0 = no aplica con esos datos."""
    if producto.rol_cotizador == 'HORA_EXTRA':
        return max(0, int(horas or 0) - HORAS_BASE_EVENTO)
    if producto.rol_cotizador == 'PERSONA_EXTRA_PASADIA':
        return max(0, int(personas or 0) - PERSONAS_INCLUIDAS_PASADIA)
    return producto.cantidad_para(personas)


def horas_de(cotizacion):
    """Horas de servicio según el horario capturado; None si falta la hora de inicio o de fin."""
    if cotizacion.tipo_servicio == 'PASADIA':
        return HORAS_PASADIA
    if cotizacion.tipo_servicio != 'EVENTO' or not (cotizacion.hora_inicio and cotizacion.hora_fin):
        return None
    minutos = ((cotizacion.hora_fin.hour * 60 + cotizacion.hora_fin.minute)
               - (cotizacion.hora_inicio.hour * 60 + cotizacion.hora_inicio.minute)) % 1440
    return max(HORAS_BASE_EVENTO, minutos // 60)


def tiene_base(cotizacion):
    return any(i.producto_id and (i.producto.rol_cotizador in ROLES_BASE or i.producto.es_paquete)
               for i in cotizacion.items.select_related('producto'))


def ajustar_cantidades(cotizacion, personas_antes, horas_antes):
    """Tras cambiar personas u horas, actualiza las líneas que conservaban su cantidad automática.
    Una cantidad puesta a mano se respeta. Devuelve los avisos para quien captura."""
    avisos = []
    for item in cotizacion.items.select_related('producto').filter(producto__isnull=False):
        antes = cantidad_automatica(item.producto, personas_antes, horas_antes)
        ahora = cantidad_automatica(item.producto, cotizacion.num_personas, cotizacion.horas_servicio)
        if item.cantidad != antes:
            continue
        era_automatica = item.descripcion == item.producto.descripcion_para(personas_antes)
        nueva = item.producto.descripcion_para(cotizacion.num_personas)
        if antes == ahora:
            # Mismo cobro con otro número de personas: solo se corrige el texto.
            if era_automatica and item.descripcion != nueva:
                item.descripcion = nueva
                item.save()
            continue
        if ahora == 0:
            item.delete()
            avisos.append(f'Se quitó «{item.producto.nombre}»: ya no aplica.')
            continue
        item.cantidad = Decimal(ahora)
        if era_automatica:
            item.descripcion = nueva
        else:
            item.descripcion = item.descripcion.replace(f'({personas_antes} Pax', f'({cotizacion.num_personas} Pax')
        item.save()
        avisos.append(f'«{item.producto.nombre}» pasó de {antes} a {ahora}.')
    return avisos


def completar_lineas(cotizacion, *, con_base):
    """Agrega lo que el cotizador web cobra solo y aquí falta: la renta o el nivel de Pasadía
    (`con_base`), las horas adicionales y las personas extra. Devuelve los avisos."""
    if cotizacion.tipo_servicio not in ('EVENTO', 'PASADIA'):
        return []
    items = [i for i in cotizacion.items.select_related('producto') if i.producto_id]
    roles = {i.producto.rol_cotizador for i in items if i.producto.rol_cotizador}
    con_base = con_base and not tiene_base(cotizacion)
    lineas = _lineas_cotizador(
        servicio=cotizacion.tipo_servicio, paquete_id=None, extras_ids=[],
        num_personas=cotizacion.num_personas, horas_evento=cotizacion.horas_servicio,
        tipo_ev=cotizacion.tipo_evento.nombre if cotizacion.tipo_evento_id else 'Evento General',
        nivel_pasadia='PREMIUM' if 'BASE_PASADIA_PREMIUM' in roles else 'BASICO')
    avisos = []
    for producto, cantidad, descripcion in lineas:
        rol = producto.rol_cotizador
        # Sin rol, el producto salió de una búsqueda por nombre: no se cobra algo sin confirmar.
        if not rol or rol in roles or (rol in ROLES_BASE and not con_base):
            continue
        ItemCotizacion.objects.create(
            cotizacion=cotizacion, producto=producto, cantidad=Decimal(cantidad),
            descripcion=(descripcion or producto.nombre)[:255], precio_unitario=producto.sugerencia_precio())
        avisos.append(f'Se agregó «{producto.nombre}» ({cantidad}).')
    return avisos


def cantidades_por_debajo(cotizacion):
    """Conceptos que cobran menos unidades de las que piden las personas o las horas capturadas."""
    faltan = []
    for item in cotizacion.items.select_related('producto').filter(producto__isnull=False):
        debe = cantidad_automatica(item.producto, cotizacion.num_personas, cotizacion.horas_servicio)
        if item.cantidad < debe:
            faltan.append(f'{item.producto.nombre} (tiene {item.cantidad.normalize():f}, serían {debe})')
    return faltan
