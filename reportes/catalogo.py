"""
Catálogo del Generador de reportes: qué reportes hay, en qué grupo van, qué
permiso piden y qué datos necesitan. La pantalla se arma sola a partir de aquí;
un reporte nuevo es un renglón más en `GRUPOS`.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from django.urls import reverse

from comercial.models import Cotizacion

SUPERUSUARIO = 'superusuario'


@dataclass(frozen=True)
class Reporte:
    clave: str                  # nombre de la URL en `reportes`
    titulo: str
    icono: str
    permiso: str                # el mismo que exige su vista
    detalle: str = ''           # qué muestra; se ve cuando no pide más datos
    desde: str = 'fecha_inicio'  # parámetro que recibe el inicio del periodo; '' = no lo usa
    hasta: str = 'fecha_fin'    # parámetro que recibe el fin del periodo; '' = no lo usa
    opcion: str = ''            # dato propio: nivel, cuenta, cuenta_padre, estado, estado_venta o mes
    unidad: bool = False        # se puede filtrar por unidad de negocio
    excel: bool = True
    enlace: str = ''            # pantalla que se abre en lugar de generar un archivo

    @property
    def url(self):
        return reverse(self.enlace or f'reportes:{self.clave}')

    @property
    def solo_texto(self):
        """El renglón no pide nada propio: en celular se omite su explicación."""
        return not self.opcion and not self.solo_corte

    @property
    def solo_corte(self):
        return bool(self.hasta and not self.desde)


_CONTABLE = 'contabilidad.view_movimientocontable'
_COTIZACION = 'comercial.view_cotizacion'
_PAGO = 'comercial.view_pago'

# (columna, título, ícono, reportes)
GRUPOS = (
    (1, 'Contabilidad', 'fa-calculator', (
        Reporte('balanza', 'Balanza de comprobación', 'fa-balance-scale', _CONTABLE,
                opcion='nivel', unidad=True, excel=False),
        Reporte('estado_resultados', 'Estado de resultados', 'fa-arrow-trend-up', _CONTABLE,
                'Ingresos y utilidad', unidad=True, excel=False),
        Reporte('balance_general', 'Balance general', 'fa-layer-group', _CONTABLE,
                desde='', unidad=True, excel=False),
        Reporte('libro_mayor', 'Libro mayor', 'fa-th-list', _CONTABLE, opcion='cuenta', unidad=True, excel=False),
        Reporte('auxiliar', 'Auxiliar de cuentas', 'fa-sitemap', _CONTABLE,
                opcion='cuenta_padre', unidad=True, excel=False),
        Reporte('impuestos', 'Impuestos del mes', 'fa-percentage', _CONTABLE, desde='', hasta='', opcion='mes'),
        Reporte('cierre', 'Cierre mensual', 'fa-envelope-circle-check', 'contabilidad.view_cierremensual',
                desde='', hasta='', opcion='mes', excel=False),
        Reporte('flujo', 'Flujo de efectivo', 'fa-water', _CONTABLE, 'Entradas y salidas'),
        Reporte('conciliacion', 'Conciliación bancaria', 'fa-check-double',
                'contabilidad.view_conciliacionbancaria', 'Banco contra libros'),
        Reporte('facturas', 'Facturas emitidas', 'fa-file-signature', 'facturacion.view_solicitudfactura',
                'Estado y folio fiscal', excel=False),
    )),
    (1, 'Gastos y personal', 'fa-wallet', (
        Reporte('gastos', 'Gastos por categoría', 'fa-shopping-cart', 'comercial.view_compra',
                'A dónde se fue el dinero'),
        Reporte('nomina', 'Nómina por periodo', 'fa-money-check-alt', 'nomina.view_recibonomina',
                'Recibos y costo'),
        Reporte('comisiones', 'Comisiones por periodo', 'fa-hand-holding-usd', 'ventas.view_cortecomision',
                'Ganado y pagado'),
    )),
    (2, 'Ventas', 'fa-store', (
        Reporte('cxc', 'Cartera por cobrar', 'fa-user-clock', _PAGO, desde='', hasta='fecha_corte', excel=False),
        Reporte('cotizaciones', 'Cotizaciones', 'fa-file-invoice-dollar', _COTIZACION, opcion='estado', excel=False),
        Reporte('rentabilidad', 'Rentabilidad por evento', 'fa-chart-area', _COTIZACION, opcion='estado_venta'),
        Reporte('pagos', 'Pagos recibidos', 'fa-money-bill-wave', _PAGO, 'Cobros y reembolsos'),
        Reporte('ocupacion', 'Ocupación', 'fa-chair', _COTIZACION, 'Días vendidos y libres'),
        Reporte('depositos', 'Depósitos en garantía', 'fa-lock', 'comercial.view_depositogarantia',
                'Custodia y devoluciones'),
        Reporte('cortesias', 'Cortesías y descuentos', 'fa-tags', 'comercial.view_descuentoaplicado',
                'Lo que se dejó de cobrar'),
    )),
    (2, 'Dirección', 'fa-chart-line', (
        Reporte('indicadores', 'Indicadores', 'fa-tachometer-alt', SUPERUSUARIO,
                'Meta y equilibrio', desde='', hasta='', enlace='indicadores:tablero'),
        Reporte('kooxi', 'Agente Kooxi', 'fa-robot', 'comunicacion.view_conversacionwhatsapp',
                'Uso, costo y conversión'),
        Reporte('cumplimiento_costo', 'Costo de cumplimiento', 'fa-certificate', 'cumplimiento.view_vigencia',
                'Trámites y renovaciones'),
    )),
)


def columnas_para(usuario):
    """Columnas de la pantalla con los grupos y reportes que el usuario puede generar."""
    columnas = {1: [], 2: []}
    for columna, titulo, icono, reportes in GRUPOS:
        permitidos = [r for r in reportes if (
            usuario.is_superuser if r.permiso == SUPERUSUARIO else usuario.has_perm(r.permiso))]
        if permitidos:
            columnas[columna].append({'titulo': titulo, 'icono': icono, 'reportes': permitidos})
    return [grupos for grupos in columnas.values() if grupos]


def periodos(hoy):
    """Periodos de un clic. El primero es con el que abre la pantalla."""
    inicio_mes = hoy.replace(day=1)
    fin_mes_anterior = inicio_mes - timedelta(days=1)
    return [
        ('Este mes', inicio_mes, hoy),
        ('Mes anterior', fin_mes_anterior.replace(day=1), fin_mes_anterior),
        ('Trimestre', date(hoy.year, 3 * ((hoy.month - 1) // 3) + 1, 1), hoy),
        ('Este año', date(hoy.year, 1, 1), hoy),
        ('Año anterior', date(hoy.year - 1, 1, 1), date(hoy.year - 1, 12, 31)),
    ]


def opciones_estado(solo_ventas=False):
    """(valor, etiqueta) de los estados por los que se puede filtrar."""
    from comercial.views import ESTADOS_VENTA_REAL
    return [(clave, etiqueta) for clave, etiqueta in Cotizacion.ESTADOS
            if not solo_ventas or clave in ESTADOS_VENTA_REAL]
