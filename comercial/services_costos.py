"""Costo, precio y ganancia por producto (fase 2 del repaso costo-precio-venta, Issue #587).

Todo por **una unidad de cobro** y sin IVA. Solo lo consulta Dirección. El costo
sale de `Producto.costo_real()`; el precio, de `Producto.sugerencia_precio()`.
"""
from decimal import ROUND_HALF_UP, Decimal

from core_erp import impuestos

from .models import Producto
from .reglas_eventos import ROLES_RETIRADOS

# Lo que recorre `Producto.costo_real()` en un producto sin costo escrito: se trae junto en las listas.
RECETA = 'componentes__subproducto__receta__insumo'


def resumen_costo(producto):
    """`ganancia` y `porcentaje` son `None` si falta el costo o el precio."""
    neto = impuestos.centavos(producto.sugerencia_precio())
    costo = producto.costo_real()
    ganancia = porcentaje = None
    if costo is not None and neto > 0:
        ganancia = neto - costo
        porcentaje = (ganancia * 100 / neto).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    return {'precio': impuestos.con_iva(producto.sugerencia_precio()),
            'precio_neto': neto, 'costo': costo, 'ganancia': ganancia, 'porcentaje': porcentaje}


def productos_en_venta(todos=False):
    """Lo publicado y lo que el sistema cobra solo; con `todos`, también lo que no se publica."""
    productos = Producto.objects.exclude(rol_cotizador__in=ROLES_RETIRADOS)
    if not todos:
        productos = productos.exclude(visible_cotizador=False, rol_cotizador='')
    return productos.prefetch_related(RECETA).order_by('grupo_cotizador', 'orden_cotizador', 'nombre')
