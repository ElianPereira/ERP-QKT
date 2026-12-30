import logging
import secrets
from copy import copy
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.core.exceptions import PermissionDenied
from django.db import models as db_models
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html, format_html_join, mark_safe

from core_erp import admin_ui as ui
from core_erp import impuestos
from core_erp.admin_filtros import con_titulo, filtro_periodo
from core_erp.admin_utils import confirmar_accion_destructiva
from core_erp.descargas import url_descarga
from core_erp.imagenes import posicion
from operaciones.services_hoja import (
    ESTADOS_OPERABLES,
    MAX_HOJAS,
    SERVICIOS_OPERABLES,
    cotizaciones_operables,
)
from operaciones.views import hoja_operacion, hojas_operacion
from ventas.permisos import es_vendedor

from . import services_lineas
from .admin_filtros import (
    CfdiCompraFilter,
    ConComisionTPVFilter,
    EstadoCotizacionDelPagoFilter,
    FacturacionPagoFilter,
    FechaEventoFilter,
    IdentificacionFilter,
    PagoCotizacionFilter,
    PaqueteBarraFilter,
    PolizaCompraFilter,
    PrivacidadFilter,
    ServicioProductoFilter,
    VendedorFilter,
    columna_privacidad,
)
from .choices import PosicionLanding
from .models import (
    AccionWhatsApp,
    BloqueoFecha,
    Cliente,
    ComponenteProducto,
    Compra,
    Contracargo,
    CostosBarra,
    Cotizacion,
    Descuento,
    DescuentoAplicado,
    EspacioLanding,
    Gasto,
    GuiaTipoServicio,
    ImagenLanding,
    Insumo,
    ItemCotizacion,
    MovimientoInventario,
    OpenpayTransaccion,
    Pago,
    ParcialidadPago,
    PlanPago,
    PlantillaBarra,
    PortalCliente,
    PreguntaFrecuente,
    Producto,
    ProductoComponente,
    Proveedor,
    RecetaSubProducto,
    RecordatorioPago,
    SolicitudCancelacion,
    SubProducto,
    Temporada,
    TestimonioLanding,
    TipoEvento,
)
from .reglas_eventos import ROLES_RETIRADOS
from .services import CalculadoraBarraService
from .services_catalogo import unidad_de_cobro
from .services_consentimiento import clientes_con_aceptacion_vigente, tiene_aceptacion_vigente
from .services_costos import resumen_costo
from .widgets import TimeSlotWidget

logger = logging.getLogger(__name__)

MEDIA_CONFIG = {
    'css': { 'all': ('css/admin_fix.css',) },
    'js': ('js/tabs_fix.js',)
}

class SinCostosMixin:
    """Los costos solo los ve Dirección: los demás no reciben esas columnas ni esos campos."""
    solo_direccion = ()

    def _sin_costos(self, request, campos):
        return campos if request.user.is_superuser else [c for c in campos if c not in self.solo_direccion]

    def get_list_display(self, request):
        return self._sin_costos(request, super().get_list_display(request))

    def _para(self, request):
        """Copia con `list_editable` ya filtrado: Django lo lee del atributo, sin pasar por la petición."""
        copia = copy(self)
        copia.list_editable = self._sin_costos(request, self.list_editable)
        return super(SinCostosMixin, copia)

    def get_changelist_instance(self, request):
        return self._para(request).get_changelist_instance(request)

    def get_changelist_formset(self, request, **kwargs):
        return self._para(request).get_changelist_formset(request, **kwargs)

    def get_fieldsets(self, request, obj=None):
        return [(titulo, {**opc, 'fields': tuple(self._sin_costos(request, opc['fields']))})
                for titulo, opc in super().get_fieldsets(request, obj)]


@admin.register(CostosBarra)
class CostosBarraAdmin(admin.ModelAdmin):
    """Una sola fila, oculta del menú: se abre con el botón «Costos» de la lista «Barra». Solo Dirección."""
    fieldsets = (
        ('Costos de la barra', {
            'description': 'Con esto se calcula el precio de la barra cuando la cotización no tiene elegido un insumo. '
                           'Un cambio aplica a cotizaciones nuevas y a las que sigan en Borrador o Cotizada al '
                           'volver a guardarlas; las confirmadas conservan su precio.',
            'fields': ('hielo', 'refresco', 'agua', 'cerveza', 'alcohol_nacional', 'alcohol_premium', 'ginebra',
                       'insumos_cocteleria', 'insumos_mixologia', 'barman', 'auxiliar', 'extra')}),
        ('Auditoría', {'fields': ('updated_by', 'updated_at')}),
    )
    readonly_fields = ('updated_by', 'updated_at')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        fila = CostosBarra.objects.order_by('pk').first()
        if fila and self.has_view_permission(request):
            return redirect('admin:comercial_costosbarra_change', fila.pk)
        return super().changelist_view(request, extra_context)

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


# ==========================================
# PROVEEDORES
# ==========================================
@admin.register(Proveedor)
class ProveedorAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'rfc', 'categoria_gasto', 'cuenta_gasto', 'contacto', 'telefono', 'total_insumos', 'activo')
    list_filter = ('activo', 'kooxi_coordina', 'categoria_gasto')
    list_editable = ('categoria_gasto', 'activo')
    search_fields = ('nombre', 'rfc', 'contacto', 'telefono', 'email')
    autocomplete_fields = ['cuenta_gasto']
    list_per_page = 25
    fieldsets = (
        (None, {'fields': ('nombre', 'rfc', 'contacto', 'telefono', 'kooxi_coordina', 'cuando_se_paga', 'email')}),
        ('Clasificación de sus compras', {
            'fields': ('categoria_gasto', 'cuenta_gasto', 'descuenta_de_depositos', 'cobra_de_la_cuenta'),
            'description': 'Sus facturas entran ya clasificadas. Al guardar un cambio aquí se '
                           'reclasifican sus compras sin clasificar o de esta categoría.',
        }),
        ('Información Adicional', {'fields': ('notas', 'activo')}),
    )

    def get_readonly_fields(self, request, obj=None):
        """A quién le escribe Kooxi, y a qué número, solo lo decide Dirección: desde ahí se aceptan costos."""
        if request.user.is_superuser:
            return ()
        return ('kooxi_coordina', 'cuando_se_paga', *(('telefono',) if obj and obj.kooxi_coordina else ()))

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change and {'categoria_gasto', 'cuenta_gasto'} & set(form.changed_data):
            from contabilidad.services_compras import aplicar_clasificacion_proveedor
            n = aplicar_clasificacion_proveedor(obj)
            if n:
                messages.info(request, f"{obj}: {n} compra(s) reclasificada(s) con la nueva configuración.")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_n_insumos=Count('insumo'))

    @admin.display(description='Insumos vinculados', ordering='_n_insumos')
    def total_insumos(self, obj):
        count = getattr(obj, '_n_insumos', None)
        if count is None:
            count = obj.insumo_set.count()
        if count > 0:
            return ui.badge(f'{count} insumos', ui.INFO, categoria=True)
        return ui.vacio()

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']


# ==========================================
# INSUMOS
# ==========================================
@admin.register(Insumo)
class InsumoAdmin(SinCostosMixin, admin.ModelAdmin):
    solo_direccion = ('costo_unitario',)
    list_display = ('nombre', 'presentacion', 'categoria', 'proveedor', 'costo_unitario', 'factor_rendimiento', 'cantidad_stock', 'badge_stock')
    list_editable = ('costo_unitario', 'factor_rendimiento', 'categoria')
    list_filter = ('categoria', 'proveedor')
    search_fields = ('nombre', 'proveedor__nombre', 'presentacion')
    autocomplete_fields = ['proveedor']
    list_per_page = 20
    fieldsets = (
        (None, {'fields': ('nombre', 'presentacion', 'categoria', 'unidad_medida')}),
        ('Rendimiento y stock', {'fields': ('costo_unitario', 'factor_rendimiento', 'cantidad_stock', 'stock_minimo')}),
        ('Proveedor', {'fields': ('proveedor',)}),
        ('Opciones', {'fields': ('crear_como_subproducto',), 'classes': ('collapse',)}),
    )

    def get_fieldsets(self, request, obj=None):
        # El alta exige el costo: quien da de alta el insumo lo captura.
        return self.fieldsets if obj is None else super().get_fieldsets(request, obj)

    @admin.display(description='Estado')
    def badge_stock(self, obj):
        if obj.stock_minimo > 0 and obj.cantidad_stock < obj.stock_minimo:
            return ui.badge('Bajo', ui.ERROR)
        if obj.cantidad_stock > 0:
            return ui.badge('OK', ui.EXITO)
        return ui.badge('Sin stock', ui.NEUTRO)

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']


# ==========================================
# INVENTARIOS (antes MovimientoInventario)
# ==========================================
@admin.register(MovimientoInventario)
class MovimientoInventarioAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'insumo', 'tipo_badge', 'cantidad', 'stock_anterior', 'stock_posterior', 'nota_corta', 'created_by')
    list_filter = (('tipo', con_titulo('Tipo')), filtro_periodo('created_at', 'Fecha'), 'insumo')
    search_fields = ('insumo__nombre', 'nota')
    raw_id_fields = ['insumo', 'compra', 'cotizacion']
    readonly_fields = ('stock_anterior', 'stock_posterior', 'created_at', 'created_by')
    list_per_page = 30
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Movimiento', {'fields': ('insumo', 'tipo', 'cantidad')}),
        ('Referencias', {'fields': ('compra', 'cotizacion', 'nota'), 'classes': ('collapse',)}),
        ('Auditoría', {'fields': ('stock_anterior', 'stock_posterior', 'created_by', 'created_at')}),
    )

    TONOS_TIPO = {'ENTRADA': ui.EXITO, 'SALIDA': ui.ERROR, 'AJUSTE_POS': ui.INFO,
                  'AJUSTE_NEG': ui.ALERTA, 'DEVOLUCION': ui.NEUTRO}

    @admin.display(description='Tipo', ordering='tipo')
    def tipo_badge(self, obj):
        signo = '+' if obj.tipo in ('ENTRADA', 'AJUSTE_POS') else '−'
        return ui.badge_por_valor(obj.tipo, self.TONOS_TIPO, f'{signo} {obj.get_tipo_display()}')

    def nota_corta(self, obj):
        return (obj.nota[:50] + '...') if obj.nota and len(obj.nota) > 50 else (obj.nota or '-')
    nota_corta.short_description = "Nota"

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.full_clean()
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False if obj else super().has_change_permission(request, obj)

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']


# ==========================================
# PLANTILLA DE BARRA
# ==========================================
@admin.register(PlantillaBarra)
class PlantillaBarraAdmin(SinCostosMixin, admin.ModelAdmin):
    solo_direccion = ('costo_insumo',)
    list_display = ('categoria_display', 'grupo_display', 'insumo_nombre', 'insumo_presentacion', 'proveedor_insumo', 'costo_insumo', 'proporcion', 'activo')
    list_editable = ('proporcion', 'activo')
    list_filter = (('grupo', con_titulo('Grupo')), 'activo')
    search_fields = ('insumo__nombre', 'insumo__proveedor__nombre')
    raw_id_fields = ['insumo']
    list_per_page = 30
    ordering = ['grupo', 'orden', 'categoria']
    fieldsets = (('Configuración', {'fields': ('categoria', 'grupo', 'insumo', 'proporcion', 'orden', 'activo')}),)

    def categoria_display(self, obj): return obj.get_categoria_display()
    categoria_display.short_description = "Concepto"
    categoria_display.admin_order_field = 'categoria'

    @admin.display(description='Grupo', ordering='grupo')
    def grupo_display(self, obj):
        return ui.badge(obj.get_grupo_display(), ui.NEUTRO, categoria=True)

    def insumo_nombre(self, obj): return obj.insumo.nombre
    insumo_nombre.short_description = "Insumo"
    insumo_nombre.admin_order_field = 'insumo__nombre'
    def insumo_presentacion(self, obj): return obj.insumo.presentacion or "-"
    insumo_presentacion.short_description = "Presentación"
    def proveedor_insumo(self, obj): return obj.insumo.proveedor.nombre if obj.insumo.proveedor else "Sin proveedor"
    proveedor_insumo.short_description = "Proveedor"
    @admin.display(description='Costo')
    def costo_insumo(self, obj):
        return ui.monto(obj.insumo.costo_unitario)

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']


class RecetaInline(admin.TabularInline):
    model = RecetaSubProducto
    extra = 1
    raw_id_fields = ['insumo']
    verbose_name = "Ingrediente"

@admin.register(SubProducto)
class SubProductoAdmin(SinCostosMixin, admin.ModelAdmin):
    solo_direccion = ('costo_display',)
    list_display = ('nombre', 'costo_display')
    inlines = [RecetaInline]
    search_fields = ('nombre',)

    @admin.display(description='Costo insumos')
    def costo_display(self, obj):
        return ui.monto(obj.costo_insumos())

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

class ComponenteInline(admin.TabularInline):
    model = ComponenteProducto
    extra = 1
    raw_id_fields = ['subproducto']
    verbose_name = "SubProducto"


class ProductoPaqueteInline(admin.TabularInline):
    model = ProductoComponente
    fk_name = 'producto_padre'
    raw_id_fields = ['producto_hijo']
    verbose_name = 'Producto Incluido'
    verbose_name_plural = 'Paquete'
    extra = 1
    fields = ('producto_hijo', 'cantidad', 'fijo_por_evento')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('producto_hijo')


class ProductoAdminForm(forms.ModelForm):
    """Captura "Precio de venta fijo" con IVA incluido, guarda sin IVA.

    `Producto.precio_venta_fijo` (el campo del modelo) sigue siendo la base
    sin IVA que ya consumen `sugerencia_precio()`, `ItemCotizacion.
    precio_unitario` y `Cotizacion.calcular_totales()` — nada de eso cambia.
    Lo único que cambia es qué número escribe quien captura: antes tenía que
    calcular a mano el sin-IVA (fuente de errores, ver Memoria 2026-09-04),
    ahora escribe el precio final que va a cobrar y este form hace la
    conversión con `impuestos.sin_iva_preciso()` antes de guardar — 6
    decimales, no 2, para que el redondeo de vuelta a con-IVA reproduzca
    exacto lo capturado. Esa misma precisión llega al concepto de la
    cotización: lo exhibido y lo cobrado es el precio que se tecleó.
    """

    precio_venta_fijo = forms.DecimalField(
        required=False, max_digits=10, decimal_places=2, min_value=Decimal('0.01'),
        label="Precio al cliente (con IVA)",
        help_text=(
            "Lo que paga el cliente por una unidad, con IVA. El sistema separa el "
            "IVA solo. Vacío: se calcula con el costo más la ganancia."
        ),
    )

    class Meta:
        model = Producto
        fields = '__all__'
        labels = {
            'visible_cotizador': 'Publicar en la web, el catálogo y Kooxi',
            'cotizador_evento': 'En Eventos',
            'cotizador_pasadia': 'En Pasadía',
            'grupo_cotizador': 'Sección del catálogo',
            'orden_cotizador': 'Posición',
            'cantidad_por_persona': 'Se cobra según las personas',
            'factor_personas': 'Una unidad por cada… personas',
            'minimo_personas': 'Se cobra mínimo por… personas',
            'grupo_exclusion': 'No se combina con',
            'rol_cotizador': 'Se cobra solo',
            'margen_ganancia': 'Ganancia sobre el costo',
            'es_paquete': 'Es un paquete de varios productos',
            'requiere_licor': 'Necesita licor en la misma cotización',
        }
        help_texts = {
            'nombre': 'Así lo lee el cliente en la web, la cotización y el contrato.',
            'descripcion': 'Qué incluye, con detalle. El cliente lo abre en la web con «Qué incluye» y Kooxi lo usa para responder.',
            'descripcion_corta': 'Una línea debajo del nombre en el catálogo. Di qué incluye y qué no. '
                                 'Ejemplo: «Incluye barman, hielo y vasos».',
            'visible_cotizador': 'Sin marcar, el cliente no lo ve en ningún lado, pero tú sí puedes cotizarlo.',
            'cotizador_evento': 'El cliente puede agregarlo a un evento.',
            'cotizador_pasadia': 'El cliente puede agregarlo a una pasadía.',
            'grupo_cotizador': 'Título bajo el que aparece: Mobiliario, Alimentos, Bebidas, Servicios o Extras.',
            'orden_cotizador': 'Los números más bajos salen primero dentro de su sección.',
            'cantidad_por_persona': 'Marcado: se multiplica por las personas del evento. '
                                    'Sin marcar: se cobra una sola vez.',
            'factor_personas': 'Para cuántas personas alcanza una unidad. Con 10, un evento de 80 personas paga 8; '
                               'uno de 85, paga 9. Solo cuenta si se cobra según las personas.',
            'minimo_personas': 'Con 50, un evento de 20 personas paga lo mismo que uno de 50. El cliente lo ve junto al '
                               'precio. Vacío: sin mínimo.',
            'grupo_exclusion': 'Escribe la misma palabra en dos productos y el cliente solo podrá elegir uno. '
                               'Ejemplo: DJ.',
            'rol_cotizador': 'Solo para lo que el sistema agrega por su cuenta: la renta, la hora adicional, los '
                             'niveles de Pasadía y la persona extra. Déjalo vacío en todo lo demás.',
            'margen_ganancia': 'Solo se usa si no hay precio fijo. 0.30 = costo más 30 %.',
            'es_paquete': 'Se arma con otros productos en la pestaña Paquete.',
            'requiere_licor': 'La cotización debe llevar también Licores Nacionales o Premium.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = kwargs.get('instance')
        if instance and instance.pk and instance.precio_venta_fijo:
            self.initial['precio_venta_fijo'] = impuestos.con_iva(instance.precio_venta_fijo)

    def clean_precio_venta_fijo(self):
        valor_con_iva = self.cleaned_data.get('precio_venta_fijo')
        if valor_con_iva is None:
            return None
        return impuestos.sin_iva_preciso(valor_con_iva)


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    form = ProductoAdminForm
    inlines = [ComponenteInline, ProductoPaqueteInline]
    list_display = ('miniatura', 'nombre', 'badge_grupo', 'costo_display',
                    'precio_iva_display', 'ganancia_display', 'cobro_display', 'badge_cotizador', 'badge_paquete')
    list_filter = (('grupo_cotizador', con_titulo('Grupo')), ('visible_cotizador', con_titulo('Visible en cotizador')),
                   ServicioProductoFilter, ('es_paquete', con_titulo('Tipo')),
                   ('rol_cotizador', con_titulo('Rol en el cotizador')), ('requiere_licor', con_titulo('Requiere licor')))
    search_fields = ('nombre',)
    search_help_text = 'Nombre del producto'
    ordering = ('grupo_cotizador', 'orden_cotizador', 'nombre')
    readonly_fields = ('precio_con_iva_form', 'ejemplo_cobro', 'ganancia_form')
    list_select_related = ('proveedor',)
    fieldsets = (
        (None, {
            'fields': ('nombre', 'descripcion_corta', 'descripcion', 'imagen_promocional'),
        }),
        ('Cómo se cobra', {
            'fields': ('precio_venta_fijo', 'cantidad_por_persona', 'factor_personas', 'minimo_personas',
                       'ejemplo_cobro',
                       'margen_ganancia', 'precio_con_iva_form'),
            'description': 'Cuánto paga el cliente y por qué se multiplica.',
        }),
        ('Cuánto te cuesta', {
            'fields': ('origen', 'proveedor', 'costo_unidad', 'costo_con_factura', 'minutos_antes', 'ganancia_form'),
            'description': 'Solo lo ve la Dirección. Para llenar varios productos a la vez usa Eventos → Costos.',
        }),
        ('Dónde se ofrece', {
            'fields': ('visible_cotizador', 'cotizador_evento', 'cotizador_pasadia', 'grupo_cotizador',
                       'orden_cotizador'),
            'description': 'Para publicarlo: márcalo como publicado y elige al menos un servicio.',
        }),
        ('Reglas especiales', {
            'fields': ('componente_barra', 'requiere_licor', 'grupo_exclusion', 'rol_cotizador', 'es_paquete'),
            'description': 'La mayoría de los productos no necesita nada de aquí, salvo las bebidas.',
        }),
    )

    def get_search_results(self, request, queryset, search_term):
        queryset, repetidos = super().get_search_results(request, queryset, search_term)
        if request.path.endswith('/autocomplete/'):
            # Al cotizar no se ofrece lo que ya no se vende (Issue #567).
            queryset = queryset.exclude(rol_cotizador__in=ROLES_RETIRADOS)
        return queryset, repetidos

    def get_list_display(self, request):
        columnas = super().get_list_display(request)
        if request.user.is_superuser:
            return columnas
        return [c for c in columnas if c not in ('costo_display', 'ganancia_display')]

    def get_fieldsets(self, request, obj=None):
        conjuntos = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return conjuntos
        conjuntos = [c for c in conjuntos if 'costo_unidad' not in c[1]['fields']]
        return [(titulo, {**opc, 'fields': tuple(c for c in opc['fields'] if c != 'margen_ganancia')})
                for titulo, opc in conjuntos]

    def get_inlines(self, request, obj):
        # Los componentes y paquetes exponen la receta (costos); el personal de ventas no los ve.
        return [] if es_vendedor(request.user) else super().get_inlines(request, obj)

    @admin.display(description='')
    def miniatura(self, obj):
        if obj.imagen_promocional:
            return format_html('<img src="{}" class="qkt-thumb" alt="">', obj.imagen_promocional.url)
        return mark_safe('<span class="qkt-thumb" aria-hidden="true"></span>')

    @admin.display(description='Grupo', ordering='grupo_cotizador')
    def badge_grupo(self, obj):
        if not obj.grupo_cotizador:
            return ui.vacio()
        return ui.badge(obj.get_grupo_cotizador_display(), ui.NEUTRO, categoria=True)

    @admin.display(description='Costo (sin IVA)')
    def costo_display(self, obj):
        costo = obj.costo_real()
        return ui.badge('Falta', ui.ALERTA) if costo is None else ui.monto(costo)

    @admin.display(description='Te queda')
    def ganancia_display(self, obj):
        r = resumen_costo(obj)
        if r['ganancia'] is None:
            return ui.vacio()
        return format_html('{}<div class="qkt-sub">{} %</div>',
                           ui.monto(r['ganancia'], tono=ui.ERROR if r['ganancia'] < 0 else None), r['porcentaje'])

    @admin.display(description='Te queda')
    def ganancia_form(self, obj):
        if not obj or not obj.pk:
            return 'Guarda el producto para ver cuánto te queda.'
        r = resumen_costo(obj)
        if r['ganancia'] is None:
            return 'Falta el costo.' if r['costo'] is None else 'Falta el precio.'
        return format_html(
            '<strong>${} por unidad ({} % de lo que cobras)</strong><br>Cobras ${} sin IVA y te cuesta ${}.',
            f"{r['ganancia']:,.2f}", r['porcentaje'], f"{r['precio_neto']:,.2f}", f"{r['costo']:,.2f}")

    def precio_iva_display(self, obj):
        fijo = obj.precio_venta_fijo is not None and obj.precio_venta_fijo > 0
        return format_html('{} {}', ui.monto(impuestos.con_iva(obj.sugerencia_precio())),
                           ui.badge('Fijo' if fijo else 'Calc.', ui.INFO if fijo else ui.NEUTRO, categoria=True))
    precio_iva_display.short_description = "Precio con IVA"

    @admin.display(description='Se cobra')
    def cobro_display(self, obj):
        return unidad_de_cobro(obj)

    @admin.display(description='Así se cobra')
    def ejemplo_cobro(self, obj):
        """El mismo texto que ve el cliente y un ejemplo con números, para revisar la captura."""
        if not obj or not obj.pk:
            return 'Guarda el producto para ver un ejemplo.'
        base = obj.sugerencia_precio()
        texto = f'${impuestos.con_iva(base):,.2f} {unidad_de_cobro(obj)}'
        if obj.cantidad_por_persona:
            for personas in ((20, 80) if (obj.minimo_personas or 0) > 20 else (80,)):
                n = obj.cantidad_para(personas)
                texto += f'. Para {personas} personas: {n} × = ${impuestos.con_iva(base * n):,.2f}'
        return format_html('<strong>{}</strong>', texto)

    def precio_con_iva_form(self, obj):
        if not obj or not obj.pk:
            return "Se calcula al guardar, a partir del costo × margen o del precio fijo capturado arriba."
        precio = obj.sugerencia_precio()
        return format_html(
            '<strong style="font-size:1.15em;color:#2E7D32;">${} MXN</strong> '
            '<span style="color:#8a8780;">— esto es lo que usan las cotizaciones y '
            'contabilidad (precio de arriba ÷ 1.16). Confírmalo tras '
            'guardar si capturaste un precio fijo nuevo.</span>',
            f'{impuestos.centavos(precio):,.2f}',
        )
    precio_con_iva_form.short_description = "Precio sin IVA (contabilidad)"

    @admin.display(description='Cotizador', ordering='visible_cotizador')
    def badge_cotizador(self, obj):
        if not obj.visible_cotizador:
            return ui.badge('Oculto', ui.NEUTRO)
        # Servicios donde se ofrece como extra: E(vento), P(asadía), H(ospedaje), A(rrendamiento)
        servicios = [letra for letra, activo in (('E', obj.cotizador_evento), ('P', obj.cotizador_pasadia),
                                                 ('H', obj.cotizador_hospedaje), ('A', obj.cotizador_arrendamiento))
                     if activo]
        return ui.badge(f"Visible · {'/'.join(servicios)}" if servicios else 'Visible', ui.EXITO)

    @admin.display(description='Tipo', ordering='es_paquete')
    def badge_paquete(self, obj):
        return ui.badge('Paquete' if obj.es_paquete else 'Simple', ui.INFO if obj.es_paquete else ui.NEUTRO,
                        categoria=True)

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'tipo_persona', 'alerta_tipo_persona', 'es_cliente_fiscal',
                    'rfc', 'email', 'telefono')
    list_filter = (('tipo_persona', con_titulo('Tipo de persona')), ('es_cliente_fiscal', con_titulo('Datos fiscales')), 'origen',
                   PrivacidadFilter)
    search_fields = ('nombre', 'rfc', 'razon_social')
    fieldsets = (
        ('Datos Generales', {'fields': ('nombre', 'email', 'telefono', 'origen', 'fecha_registro')}),
        ('Datos Fiscales', {'fields': ('es_cliente_fiscal', 'tipo_persona', 'rfc', 'razon_social', 'codigo_postal_fiscal', 'regimen_fiscal', 'uso_cfdi')}),
    )
    readonly_fields = ('fecha_registro',)

    def get_list_display(self, request):
        return (*self.list_display, columna_privacidad(clientes_con_aceptacion_vigente(), lambda c: c))

    def alerta_tipo_persona(self, obj):
        """
        No bloquea el guardado (un dato ya capturado no debe impedir editar
        otra cosa del cliente): solo avisa cuando la longitud del RFC —regla
        del SAT, no interpretación— no coincide con el tipo de persona
        marcado, para que quien concilia fiscalmente lo note sin tener que
        auditar RFC por RFC.
        """
        esperado = impuestos.tipo_persona_por_rfc(obj.rfc)
        if esperado and esperado != obj.tipo_persona:
            return format_html(
                '<span title="RFC de {} caracteres, típico de persona {}">{}</span>',
                len((obj.rfc or '').strip()), esperado.lower(), ui.badge('Revisar', ui.ALERTA),
            )
        return ''
    alerta_tipo_persona.short_description = 'Tipo vs. RFC'

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']


# ==========================================
# PLAN DE PAGOS
# ==========================================
class ParcialidadInline(admin.TabularInline):
    model = ParcialidadPago
    extra = 0
    fields = ('numero', 'concepto', 'porcentaje', 'monto', 'fecha_limite', 'pagada', 'fecha_pago_real', 'pago_vinculado')
    readonly_fields = ('numero', 'concepto', 'porcentaje', 'monto', 'fecha_limite')
    can_delete = False
    def has_add_permission(self, request, obj=None): return False


@admin.register(PlanPago)
class PlanPagoAdmin(admin.ModelAdmin):
    list_display = ('cotizacion_folio', 'cliente', 'monto_total', 'num_parcialidades', 'progreso_badge', 'siguiente_pago_info', 'activo')
    list_filter = ('activo',)
    search_fields = ('cotizacion__cliente__nombre', 'cotizacion__nombre_evento')
    readonly_fields = ('cotizacion', 'generado_por', 'fecha_generacion')
    inlines = [ParcialidadInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion__cliente')

    @admin.display(description='Folio', ordering='cotizacion_id')
    def cotizacion_folio(self, obj):
        return f"COT-{obj.cotizacion.id:03d}"

    @admin.display(description='Cliente', ordering='cotizacion__cliente__nombre')
    def cliente(self, obj):
        return obj.cotizacion.cliente.nombre

    @admin.display(description='Total')
    def monto_total(self, obj):
        return ui.monto(obj.cotizacion.precio_final)

    def num_parcialidades(self, obj):
        return f"{obj.parcialidades_pagadas()}/{obj.parcialidades.count()}"
    num_parcialidades.short_description = "Pagadas"

    @admin.display(description='Progreso')
    def progreso_badge(self, obj):
        total = obj.parcialidades.count()
        if total == 0:
            return ui.vacio()
        return ui.avance(obj.parcialidades_pagadas() / total * 100)

    @admin.display(description='Próximo pago')
    def siguiente_pago_info(self, obj):
        sig = obj.siguiente_pago()
        if not sig:
            return ui.badge('Liquidado', ui.EXITO)
        dias = sig.dias_restantes
        if dias < 0:
            nota, tono = f'vencido hace {abs(dias)} días', ui.ERROR
        elif dias <= 7:
            nota, tono = f'en {dias} días', ui.ALERTA
        else:
            nota, tono = date_format(sig.fecha_limite, 'd M Y'), None
        return format_html('{}<div class="qkt-sub">{}</div>', ui.monto(sig.monto, tono=tono), nota)

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

@admin.register(PortalCliente)
class PortalClienteAdmin(admin.ModelAdmin):
    list_display = (
        'cotizacion_folio', 'cliente', 'activo', 'expira_en', 'visitas',
        'ultima_visita', 'link_portal',
    )
    list_filter = (('activo', con_titulo('Activo')),)
    readonly_fields = (
        'token', 'expira_en', 'visitas', 'ultima_visita', 'created_at', 'created_by',
    )
    raw_id_fields = ('cotizacion',)
    actions = ['regenerar_token']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion__cliente')

    @admin.display(description='Folio', ordering='cotizacion_id')
    def cotizacion_folio(self, obj):
        return f"COT-{obj.cotizacion.id:03d}"

    @admin.display(description='Cliente', ordering='cotizacion__cliente__nombre')
    def cliente(self, obj):
        return obj.cotizacion.cliente.nombre

    @admin.display(description='')
    def link_portal(self, obj):
        return ui.acciones(ui.boton_icono(obj.get_full_url(), 'arrow-up-right-from-square', 'Abrir portal',
                                          nueva_pestana=True))

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description='Regenerar token y extender acceso 90 días')
    @confirmar_accion_destructiva(
        "¿Regenerar el token del portal? El enlace anterior deja de servir de "
        "inmediato — cualquiera que lo tenga guardado (correo, WhatsApp) pierde "
        "acceso."
    )
    def regenerar_token(self, request, queryset):
        """Invalida la URL anterior y da 90 días de acceso desde hoy.

        Es la vía para volver a compartir el portal sin editar la BD a mano:
        el token viejo deja de servir en cuanto se guarda el nuevo.
        """
        ahora = timezone.now()
        actualizados = 0
        for portal in queryset:
            portal.token = secrets.token_urlsafe(32)
            portal.activo = True
            portal.expira_en = ahora + timedelta(days=90)
            portal.save(update_fields=['token', 'activo', 'expira_en'])
            actualizados += 1
        self.message_user(
            request,
            f"{actualizados} portal(es) regenerado(s): token nuevo y acceso "
            "extendido 90 días.",
        )

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

class PlanPagoResumenInline(admin.StackedInline):
    model = PlanPago
    extra = 0
    max_num = 1
    can_delete = False
    readonly_fields = ('generado_por', 'fecha_generacion')
    fields = ('activo', 'notas', 'generado_por', 'fecha_generacion')
    verbose_name = "Plan de Pagos"
    verbose_name_plural = "Plan de Pagos"


# ==========================================
# COTIZACIONES
# ==========================================
class ItemCotizacionForm(forms.ModelForm):
    """Muestra 1,500.00 y no 1,500.000000 cuando el precio no usa los 6 decimales.

    La cantidad vacía se calcula al guardar con las personas de la cotización
    (`CotizacionAdmin.save_formset`), igual que en el cotizador web. Una persona
    de ventas elige producto y cantidad, nunca el precio."""
    vendedor = False

    class Meta:
        model = ItemCotizacion
        fields = '__all__'
        help_texts = {
            'producto': 'Escribe parte del nombre para buscarlo. El precio se llena solo.',
            'descripcion': 'Lo que lee el cliente. Vacía: se usa el nombre del producto.',
            'cantidad': 'Déjala vacía y el sistema la calcula con el número de personas. '
                        'Ejemplo: algo que se cobra por cada 10 personas, para 80, son 8.',
            'precio_unitario': 'Precio sin IVA de una unidad. Vacío o en 0: se toma el del producto.',
            'insumo': 'Material del inventario. Se cobra a su costo, sin ganancia: para vender usa Producto.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cantidad'].required = False
        self.fields['cantidad'].widget.attrs.update(placeholder='Automática', min='0')
        if not self.instance.pk:
            self.initial['cantidad'] = None
        if self.vendedor:
            self.fields['producto'].required = True
        if 'precio_unitario' in self.fields:
            self.fields['precio_unitario'].required = False
            if not self.instance.pk:
                self.initial['precio_unitario'] = None
        precio = self.initial.get('precio_unitario')
        if isinstance(precio, Decimal) and precio == impuestos.centavos(precio):
            self.initial['precio_unitario'] = impuestos.centavos(precio)

    def clean(self):
        datos = super().clean()
        cantidad = datos.get('cantidad')
        if cantidad is None and 'cantidad' not in self.errors:
            self.instance.cantidad_pendiente = True
            datos['cantidad'] = Decimal('1')
        elif self.vendedor and cantidad is not None and cantidad <= 0:
            self.add_error('cantidad', 'La cantidad debe ser mayor a cero. Los descuentos los aplica Dirección.')
        if 'precio_unitario' in self.fields and datos.get('precio_unitario') is None:
            datos['precio_unitario'] = Decimal('0')
        if self.instance.pk and 'producto' in self.changed_data:
            # Otro producto: el precio y el texto del anterior ya no valen.
            if 'precio_unitario' not in self.changed_data:
                datos['precio_unitario'] = self.instance.precio_unitario = Decimal('0')
            if 'descripcion' not in self.changed_data:
                datos['descripcion'] = ''
        return datos


class ItemCotizacionInline(admin.TabularInline):
    model = ItemCotizacion
    form = ItemCotizacionForm
    extra = 1
    autocomplete_fields = ['producto']
    raw_id_fields = ['insumo']
    fields = ('producto', 'insumo', 'descripcion', 'cantidad', 'precio_unitario', 'importe')
    readonly_fields = ('importe', 'precio_con_iva')
    verbose_name = 'concepto'
    verbose_name_plural = 'Conceptos'

    @admin.display(description='Importe con IVA')
    def importe(self, obj):
        return ui.monto(impuestos.con_iva(obj.subtotal())) if obj.pk else ui.vacio()

    @admin.display(description='Precio con IVA')
    def precio_con_iva(self, obj):
        return ui.monto(impuestos.con_iva(obj.precio_unitario)) if obj.pk else 'Automático'

    def get_formset(self, request, obj=None, **kwargs):
        kwargs['form'] = type('ItemCotizacionForm', (self.form,), {'vendedor': es_vendedor(request.user)})
        formset = super().get_formset(request, obj, **kwargs)
        # Aquí solo se elige: el bote de basura del catálogo borraba el producto, no el renglón.
        producto = formset.form.base_fields['producto'].widget
        producto.can_add_related = producto.can_change_related = producto.can_delete_related = False
        return formset

    def get_fields(self, request, obj=None):
        # Ventas cotiza con productos y a su precio: ni insumos (son costo) ni precio editable.
        if es_vendedor(request.user):
            return ['producto', 'descripcion', 'cantidad', 'precio_con_iva', 'importe']
        return super().get_fields(request, obj)

    # Una venta del sistema anterior no se recalcula: editar sus conceptos
    # dejaría el total desalineado sin aviso.
    def has_add_permission(self, request, obj=None):
        return not (obj and obj.es_historica) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.es_historica) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not (obj and obj.es_historica) and super().has_delete_permission(request, obj)

def candado_vendedor_en_pagos(form_base, request):
    """El grupo Ventas no registra reembolsos ni condonaciones (Issue #505): se valida en el
    formulario, no solo se oculta."""
    class FormConCandado(form_base):
        def clean(self):
            datos = super().clean()
            if es_vendedor(request.user):
                tipo = datos.get('tipo') or getattr(self.instance, 'tipo', None)
                if tipo == 'REEMBOLSO':
                    raise forms.ValidationError('Los reembolsos los registra Dirección.')
                if datos.get('metodo') == 'CONDONACION':
                    raise forms.ValidationError('Las condonaciones y cortesías las autoriza Dirección.')
            return datos
    return FormConCandado


class PagoInline(admin.TabularInline):
    model = Pago
    extra = 0
    fields = ('fecha_pago', 'monto', 'concepto', 'metodo', 'referencia', 'notas', 'usuario', 'created_at')
    readonly_fields = ('usuario', 'created_at')

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        formset.form = candado_vendedor_en_pagos(formset.form, request)
        return formset

def autocompletar_cotizacion_nueva(obj):
    """Rellena horario y nombre_evento al crear una Cotizacion desde el admin.

    Horario: Pasadía tiene horario fijo y conocido de antemano
    (a diferencia de Evento/Arrendamiento, que varían por cotización), así
    que si se deja en blanco no debe quedar "Por definir" en el PDF/portal.

    Nombre del evento: concatenación de tipo de servicio + tipo de evento
    (solo aplica a EVENTO) + primer nombre del cliente, en vez del "Evento
    General" genérico que trae el campo por default.
    """
    from .views_cotizador import (
        HORA_FIN_PASADIA,
        HORA_INICIO_PASADIA,
    )
    if obj.tipo_servicio == 'PASADIA':
        if not obj.hora_inicio:
            obj.hora_inicio = HORA_INICIO_PASADIA
        if not obj.hora_fin:
            obj.hora_fin = HORA_FIN_PASADIA

    primer_nombre = ''
    if obj.cliente_id and obj.cliente.nombre:
        primer_nombre = obj.cliente.nombre.split()[0]
    partes = [obj.get_tipo_servicio_display()]
    if obj.tipo_evento_id:
        partes.append(obj.tipo_evento.nombre)
    if primer_nombre:
        partes.append(primer_nombre)
    obj.nombre_evento = ' - '.join(partes)[:200]


class CotizacionAdminForm(forms.ModelForm):
    """Ayudas del formulario en lenguaje llano; van aquí y no en el modelo porque solo son texto."""

    class Meta:
        model = Cotizacion
        fields = '__all__'
        help_texts = {
            'cliente': 'Búscalo con la lupa. Si es nuevo, dalo de alta con el botón +.',
            'tipo_servicio': 'Evento: fiesta con la renta de la Quinta. Pasadía: día de alberca, de 11 a.m. a 7 p.m., '
                             'hasta 30 personas.',
            'nombre_evento': 'En una cotización nueva se llena solo con el servicio y el nombre del cliente.',
            'hora_inicio': 'Con la hora de inicio y de fin el sistema calcula las horas adicionales.',
            'hora_fin': 'Un evento incluye 6 horas. Lo que pase de ahí se cobra como hora adicional.',
            'num_personas': 'Decide cuánto se cobra de lo que va por persona (mobiliario, comida, bebidas). Si lo '
                            'cambias antes de confirmar, las cantidades se actualizan solas.',
            'estado': 'Borrador y Cotizada: el precio puede cambiar. Confirmada: ya apartó la fecha y el precio '
                      'queda fijo. Se confirma sola con el primer pago.',
            'horas_servicio': 'Se calcula con la hora de inicio y de fin.',
            'clima': 'Con calor se compra más hielo y bebida. Cambia la lista de compras.',
            'descuento': 'En pesos y sin IVA. Para aplicar una promoción usa Descuentos, en el menú de la lista.',
            'precio_final': 'Lo que paga el cliente, con IVA incluido.',
        }


@admin.register(Cotizacion)
class CotizacionAdmin(admin.ModelAdmin):
    form = CotizacionAdminForm
    inlines = [ItemCotizacionInline, PagoInline, PlanPagoResumenInline]
    list_display = ('folio_cotizacion', 'evento_display', 'fecha_display', 'servicio_badge', 'estado_badge',
                    'pago_badge', 'identificacion_badge', 'total_display', 'saldo_display',
                    'acciones_display')
    list_filter = (FechaEventoFilter, ('tipo_servicio', con_titulo('Servicio')), 'estado', PagoCotizacionFilter,
                   IdentificacionFilter, PaqueteBarraFilter, VendedorFilter)
    search_fields = ('id', 'cliente__nombre', 'cliente__rfc', 'nombre_evento')
    search_help_text = 'Folio, cliente, RFC o nombre del evento'
    columnas_texto = ('evento_display',)
    raw_id_fields = ['cliente', 'insumo_hielo', 'insumo_refresco', 'insumo_agua', 'insumo_alcohol_basico', 'insumo_alcohol_premium', 'insumo_barman', 'insumo_auxiliar']
    ordering = ['-fecha_evento', '-id']
    formfield_overrides = {
        db_models.TimeField: {'widget': TimeSlotWidget},
    }

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

    fieldsets = (
        ('Información del Evento', {
            'fields': ('cliente', 'tipo_servicio', 'tipo_evento', 'nombre_evento', 'notas_cliente', 'como_nos_encontro', 'fecha_evento', 'fecha_salida', 'hora_inicio', 'hora_fin', 'num_personas', 'estado', 'atendido_por'),
            'description': '"Fecha de salida" solo aplica a Hospedaje (checkout, varias noches); en el resto de los servicios déjala vacía.',
        }),
        ('Evento durante la estancia', {
            'fields': ('fecha_actividad', 'hora_actividad_inicio', 'hora_actividad_fin'),
            'description': 'Solo Hospedaje: captúralo si la estancia incluye un evento (ej. recalentado).',
        }),
        ('Barra por casillas', {
            'fields': ('incluye_refrescos', 'incluye_cerveza', 'incluye_licor_nacional', 'incluye_licor_premium', 'incluye_cocteleria_basica', 'incluye_cocteleria_premium', 'clima', 'horas_servicio', 'factor_utilidad_barra', 'resumen_barra_html'),
            'description': 'Déjala vacía: <strong>la barra se vende como producto en Conceptos</strong> (Cerveza, '
                           'Licores, Refrescos) y con eso salen la lista de compras y la hoja de operación. '
                           'Marcar una casilla suma <strong>otro cargo</strong>, calculado por costo.',
        }),
        ('Insumos Base (Costos)', {
            'fields': ('insumo_hielo', 'insumo_refresco', 'insumo_agua', 'insumo_barman', 'insumo_auxiliar', 'insumo_alcohol_basico', 'insumo_alcohol_premium'),
            'classes': ('collapse',),
        }),
        ('Finanzas', {
            'fields': ('subtotal', 'descuento', 'iva', 'retencion_isr', 'retencion_iva', 'precio_final'),
            'description': 'Subtotal y descuento son BASE, sin IVA. '
                           '<strong>Precio final es el total con IVA incluido</strong>: '
                           'es el importe que se le exhibe y se le cobra al cliente.',
        }),
        ('Cancelación', {'fields': ('motivo_cancelacion', 'cancelada_por', 'fecha_cancelacion'), 'classes': ('collapse',)}),
        ('Documentos', {
            'fields': ('archivo_pdf', 'documentos_no_requeridos', 'identificacion_oficial', 'identificacion_revisada',
                       'identificacion_revisada_por', 'identificacion_revisada_en', 'privacidad_cliente', 'enviar_email_btn'),
        }),
    )
    readonly_fields = ('subtotal', 'iva', 'retencion_isr', 'retencion_iva', 'precio_final', 'enviar_email_btn', 'resumen_barra_html', 'consumo_barra', 'cancelada_por', 'fecha_cancelacion', 'identificacion_revisada_por', 'identificacion_revisada_en', 'atendido_por', 'privacidad_cliente', 'comision_ventas', 'seguimiento_venta', 'pedidos_venta', 'pedidos_costos', 'utilidad_venta')

    # Costos y márgenes que el grupo Ventas no ve (Issue #505), y las casillas que cambian el precio.
    SECCIONES_DE_COSTO = ('Insumos Base (Costos)', 'Barra por casillas')

    def get_fieldsets(self, request, obj=None):
        conjuntos = super().get_fieldsets(request, obj)
        if not self._es_hospedaje(obj):
            # Salida y evento dentro de la estancia: solo reservaciones de Hospedaje ya hechas.
            conjuntos = [
                (titulo, {'fields': tuple(c for c in opc['fields'] if c != 'fecha_salida')}
                 if titulo == 'Información del Evento' else opc)
                for titulo, opc in conjuntos if titulo != 'Evento durante la estancia']
        if obj is not None and obj.pk:
            conjuntos = [*conjuntos, ('Seguimiento', {'fields': ('seguimiento_venta',)})]
            if obj.estado in ('CONFIRMADA', 'EJECUTADA', 'CERRADA') or obj.pedidos_proveedor.exists():
                if request.user.is_superuser:
                    conjuntos.append(('Proveedores', {'fields': ('pedidos_costos', 'utilidad_venta')}))
                elif request.user.has_perm('comercial.view_pedidoproveedor'):
                    conjuntos.append(('Proveedores', {'fields': ('pedidos_venta',)}))
        if request.user.is_superuser and obj is not None and obj.vendedor_id:
            conjuntos = [*conjuntos, ('Comisión de ventas', {'fields': ('comision_ventas',)})]
        if request.user.is_superuser:
            return conjuntos
        if es_vendedor(request.user):
            return [(titulo, opc) for titulo, opc in conjuntos if titulo not in self.SECCIONES_DE_COSTO]
        # El encargado ve qué lleva la barra (cantidades), no su costo ni la utilidad.
        cambio = {'factor_utilidad_barra': (), 'resumen_barra_html': ('consumo_barra',)}
        return [(titulo, {**opc, 'fields': tuple(f for c in opc['fields'] for f in cambio.get(c, (c,)))})
                for titulo, opc in conjuntos]

    def get_readonly_fields(self, request, obj=None):
        # El descuento es un cambio de precio: solo Dirección.
        extra = ('descuento',) if es_vendedor(request.user) else ()
        return tuple(super().get_readonly_fields(request, obj)) + extra

    def get_form(self, request, obj=None, **kwargs):
        """Hospedaje se retiró de la venta (Issue #567): solo lo conserva una
        cotización que ya era de Hospedaje. Al quitarlo de las opciones, el
        servidor también lo rechaza si alguien lo manda a mano."""
        form = super().get_form(request, obj, **kwargs)
        campo = form.base_fields.get('tipo_servicio')
        if campo is not None and not self._es_hospedaje(obj):
            campo.choices = [(v, t) for v, t in campo.choices if v != 'HOSPEDAJE']
        return form

    @staticmethod
    def _es_hospedaje(obj):
        return obj is not None and obj.tipo_servicio == 'HOSPEDAJE'

    def get_actions(self, request):
        acciones = super().get_actions(request)
        if es_vendedor(request.user):
            return {}
        if not request.user.is_superuser:
            acciones.pop('asignar_vendedor', None)
        return acciones

    @admin.display(description='Qué le ha pasado a la venta')
    def seguimiento_venta(self, obj):
        """Línea de tiempo (quién y cuándo). Sin cifras de comisión: esas van en el panel «Comisión» de Dirección."""
        from django.utils import timezone

        from ventas.services_tablero import linea_de_tiempo

        filas = linea_de_tiempo(obj)
        if not filas:
            return ui.vacio()
        return format_html(
            '<table class="qkt-tabla"><tbody>{}</tbody></table>',
            format_html_join('', '<tr><th>{}</th><td>{}</td><td>{}</td><td>{}</td></tr>', (
                (f'{timezone.localtime(f["cuando"]):%d/%m/%Y %H:%M}', f['tipo'], f['detalle'], f['quien'])
                for f in filas)))

    @admin.display(description='Comisión')
    def comision_ventas(self, obj):
        c = getattr(obj, 'comision_contratacion', None)
        if c is None:
            return ui.vacio()
        return format_html(
            '<div class="qkt-datos">Contratación n.º {} de {} · fijo {} + extras {} (base {}) = <strong>{}</strong>'
            '<br>Devengado {} · por devengar {}</div>',
            c.numero_en_periodo, c.anio, ui.monto(c.monto_fijo), ui.monto(c.monto_extras),
            ui.monto(c.base_extras), ui.monto(c.total), ui.monto(c.devengado), ui.monto(c.por_devengar))

    @admin.display(description='Pedidos a proveedor')
    def pedidos_venta(self, obj):
        return panel_pedidos(obj, con_costos=False)

    @admin.display(description='Pedidos a proveedor')
    def pedidos_costos(self, obj):
        return panel_pedidos(obj, con_costos=True)

    @admin.display(description='Cuánto te deja')
    def utilidad_venta(self, obj):
        return panel_utilidad(obj)

    @admin.display(description='Atendido por')
    def atendido_por(self, obj):
        if not obj or not obj.vendedor_id:
            return ui.vacio()
        return format_html('{} {}', obj.vendedor.nombre,
                           ui.badge(obj.get_vendedor_origen_display(), ui.NEUTRO, categoria=True))

    # --- COLUMNAS DE LA LISTA (Issue #322: componentes de core_erp/admin_ui) ---
    TONOS_ESTADO = {
        'BORRADOR': ui.NEUTRO, 'COTIZADA': ui.INFO, 'CONFIRMADA': ui.EXITO,
        'EJECUTADA': ui.INFO, 'CERRADA': ui.EXITO, 'EXPIRADA': ui.ALERTA,
        'CANCELADA': ui.ERROR,
    }
    ETIQUETAS_ESTADO = {
        'BORRADOR': 'Borrador', 'COTIZADA': 'Cotizada', 'CONFIRMADA': 'Confirmada',
        'EJECUTADA': 'Ejecutada', 'CERRADA': 'Cerrada', 'EXPIRADA': 'Expirada',
        'CANCELADA': 'Cancelada',
    }

    def get_queryset(self, request):
        # `pagado_neto` en una sola consulta: antes cada fila hacía dos
        # agregados propios para pintar la columna "Pagado".
        # Portal y plan de pagos van en el mismo JOIN y las parcialidades en una
        # sola consulta: antes eran 2-4 consultas por fila (columna de acciones).
        qs = (super().get_queryset(request)
              .select_related('cliente', 'vendedor', 'portal', 'plan_pago')
              .prefetch_related('plan_pago__parcialidades'))
        return Cotizacion.anotar_pagado_neto(qs)

    @staticmethod
    def _pagado(obj):
        pagado = getattr(obj, 'pagado_neto', None)
        return obj.total_pagado() if pagado is None else pagado

    @admin.display(description='Folio', ordering='id')
    def folio_cotizacion(self, obj):
        return f"COT-{obj.id:03d}"

    @admin.display(description='Evento', ordering='nombre_evento')
    def evento_display(self, obj):
        # El vendedor va en la misma celda (no en una columna más): la lista debe caber en 1440 px sin scroll.
        atiende = format_html('<div class="qkt-sub">Atiende: {}</div>', obj.vendedor.nombre) if obj.vendedor_id else ''
        return format_html('{}<div class="qkt-sub">{}</div>{}', obj.nombre_evento or '—', obj.cliente, atiende)

    @admin.display(description='Fecha', ordering='fecha_evento')
    def fecha_display(self, obj):
        return date_format(obj.fecha_evento, 'd M Y') if obj.fecha_evento else ui.vacio()

    @admin.display(description='Servicio', ordering='tipo_servicio')
    def servicio_badge(self, obj):
        return ui.badge(obj.get_tipo_servicio_display(), ui.INFO, categoria=True)

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        return ui.badge_por_valor(obj.estado, self.TONOS_ESTADO,
                                  self.ETIQUETAS_ESTADO.get(obj.estado, obj.get_estado_display()))

    @admin.display(description='Pagado')
    def pago_badge(self, obj):
        if obj.precio_final <= 0:
            return ui.avance(100)
        return ui.avance(self._pagado(obj) / obj.precio_final * 100)

    @admin.display(description='INE')
    def identificacion_badge(self, obj):
        if not obj.identificacion_oficial:
            return ui.vacio()
        estado = (
            ui.badge('Revisada', ui.EXITO) if obj.identificacion_revisada
            else ui.badge('Sin revisar', ui.ALERTA)
        )
        enlace = ui.boton_icono(
            url_descarga(obj, 'identificacion_oficial'), 'id-card', 'Ver identificación',
            nueva_pestana=True,
        )
        return format_html('{} {}', estado, enlace)

    @admin.display(description='Total', ordering='precio_final')
    def total_display(self, obj):
        return ui.monto(obj.precio_final)

    @admin.display(description='Saldo')
    def saldo_display(self, obj):
        saldo = obj.precio_final - self._pagado(obj)
        if obj.estado in ('CANCELADA', 'EXPIRADA') or saldo <= 0:
            return ui.monto(max(saldo, Decimal('0.00')), tono=None)
        return ui.monto(saldo, tono=ui.ALERTA)

    @admin.display(description='Privacidad del cliente')
    def privacidad_cliente(self, obj):
        if not obj or not obj.cliente_id:
            return ui.vacio()
        if tiene_aceptacion_vigente(obj.cliente):
            return ui.badge('Aceptado', ui.EXITO)
        return ui.badge('Pendiente', ui.ALERTA)

    def enviar_email_btn(self, obj):
        if not obj.pk:
            return "-"
        return ui.boton('Enviar por email', reverse('cotizacion_email', args=[obj.id]), 'secundario',
                        icono='envelope', confirmar='¿Enviar cotización por email?', compacto=False)
    enviar_email_btn.short_description = "Email"

    def resumen_barra_html(self, obj):
        return self._resumen_barra(obj, con_costos=True)
    resumen_barra_html.short_description = "Reporte Ejecutivo"

    @admin.display(description='Consumo de la barra')
    def consumo_barra(self, obj):
        return self._resumen_barra(obj, con_costos=False)

    def _resumen_barra(self, obj, con_costos):
        calc = CalculadoraBarraService(obj)
        datos = calc.calcular()
        if not datos:
            return mark_safe('<p class="qkt-vacio">Seleccione servicios y guarde para calcular.</p>')
        return mark_safe(render_to_string('admin/comercial/resumen_barra_partial.html', {'datos': datos, 'con_costos': con_costos}))  # noqa: S308 -- revisado: solo interpola choices/numeros/HTML fijo, sin texto libre de usuario

    # --- SAVE MODEL CON VALIDACIONES ---
    def save_model(self, request, obj, form, change):
        if es_vendedor(request.user) and obj.estado == 'CANCELADA':
            messages.error(request, "Las cancelaciones las autoriza Dirección.")
            return
        if change:
            old_obj = Cotizacion.objects.filter(pk=obj.pk).values(
                'estado', 'identificacion_revisada',
            ).first()
            old_estado = old_obj['estado'] if old_obj else 'BORRADOR'

            if obj.identificacion_revisada and not (old_obj and old_obj['identificacion_revisada']):
                obj.identificacion_revisada_por = request.user
                from django.utils.timezone import now as _now
                obj.identificacion_revisada_en = _now()
            elif not obj.identificacion_revisada:
                obj.identificacion_revisada_por = None
                obj.identificacion_revisada_en = None

            if obj.estado != old_estado:
                permitidos = Cotizacion.TRANSICIONES_PERMITIDAS.get(old_estado, [])
                if obj.estado not in permitidos:
                    messages.error(request, f"No se puede cambiar de '{dict(Cotizacion.ESTADOS).get(old_estado)}' a '{obj.get_estado_display()}'.")
                    return

                if obj.estado == 'CONFIRMADA':
                    pct_min = Cotizacion.PORCENTAJE_PRIMER_PAGO
                    if obj.precio_final > 0:
                        pagado = obj.total_pagado()
                        pct_pagado = (pagado / obj.precio_final) * 100
                        if pct_pagado < pct_min:
                            messages.error(request, f"Se requiere al menos {pct_min}% de anticipo. Pagado: {pct_pagado:.1f}%")
                            return

                if old_estado == 'BORRADOR' and obj.estado != 'CANCELADA':
                    if obj.pk and not obj.items.exists():
                        messages.error(request, "La cotización debe tener al menos un item antes de avanzar.")
                        return

                if obj.estado == 'CANCELADA' and not obj.motivo_cancelacion:
                    messages.error(request, "Debe indicar el motivo de cancelación.")
                    return
                if obj.estado == 'CANCELADA':
                    obj.cancelada_por = request.user
                    from django.utils.timezone import now
                    obj.fecha_cancelacion = now()
                obj.marcar_reactivacion(old_estado, obj.estado)

        if not obj.pk:
            obj.usuario = request.user
            autocompletar_cotizacion_nueva(obj)
        if not obj.es_historica and obj.estado in Cotizacion.ESTADOS_PRECIO_ABIERTO \
                and 'horas_servicio' not in getattr(form, 'changed_data', ()):
            obj.horas_servicio = services_lineas.horas_de(obj) or obj.horas_servicio
        if change:
            obj.antes_de_guardar = {
                **Cotizacion.objects.filter(pk=obj.pk).values('num_personas', 'horas_servicio').first(),
                'tenia_base': services_lineas.tiene_base(obj)}
        super().save_model(request, obj, form, change)
        if not change:
            # El alta en el admin por una persona de ventas la deja como atendida por ella.
            from ventas.services_atribucion import atribuir, vendedor_de_usuario
            vendedor = vendedor_de_usuario(request.user)
            if vendedor is not None:
                atribuir(obj, vendedor, 'COTIZO', usuario=request.user)

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for obj in formset.deleted_objects:
            obj.delete()
        for instance in instances:
            if isinstance(instance, Pago) and not instance.pk:
                instance.usuario = request.user
            if isinstance(instance, ItemCotizacion) and instance.producto_id:
                cot = formset.instance
                if getattr(instance, 'cantidad_pendiente', False):
                    instance.cantidad = services_lineas.cantidad_automatica(
                        instance.producto, cot.num_personas, cot.horas_servicio) or 1
                if not instance.descripcion:
                    instance.descripcion = instance.producto.descripcion_para(cot.num_personas)
            instance.save()
        formset.save_m2m()
        cot = formset.instance
        if isinstance(cot, Cotizacion):
            cot.persistir_totales()

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        self._alinear_conceptos(request, form.instance, change)

    def _alinear_conceptos(self, request, cot, change):
        """Deja los conceptos como los cobraría el cotizador web y dice en pantalla qué cambió."""
        antes = getattr(cot, 'antes_de_guardar', None)
        if cot.es_historica or not cot.pk or (change and antes is None):
            return
        cambio = change and (antes['num_personas'], antes['horas_servicio']) != (cot.num_personas, cot.horas_servicio)
        avisos = []
        if cot.estado in Cotizacion.ESTADOS_PRECIO_ABIERTO:
            if cambio:
                avisos += services_lineas.ajustar_cantidades(cot, antes['num_personas'], antes['horas_servicio'])
            # Dirección puede quitar la renta a propósito; el personal de ventas no.
            con_base = not change or (es_vendedor(request.user) and antes['tenia_base'])
            if con_base or cambio:
                avisos += services_lineas.completar_lineas(cot, con_base=con_base)
        if avisos:
            cot.refresh_from_db()
            messages.info(request, f"{' '.join(avisos)} Total: ${cot.precio_final:,.2f} con IVA.")
        if cot.estado in Cotizacion.ESTADOS_PRECIO_ABIERTO and cot.tipo_servicio in ('EVENTO', 'PASADIA') \
                and not services_lineas.tiene_base(cot):
            messages.warning(request, 'Esta cotización no cobra la renta de la Quinta ni un paquete. Revisa si es '
                                      'lo que quieres.')
        faltan = services_lineas.cantidades_por_debajo(cot)
        if faltan and cot.estado in (*Cotizacion.ESTADOS_PRECIO_ABIERTO, 'CONFIRMADA'):
            messages.warning(request, f"Revisa las cantidades para {cot.num_personas} personas: {'; '.join(faltan)}.")
        repetida = cot.barra_por_productos() & {
            c for c in Producto.COMPONENTES_BARRA.values() if getattr(cot, c)}
        if repetida:
            messages.warning(request, 'La barra se está cobrando dos veces: está en Conceptos y también en «Barra por '
                                      'casillas». Deja solo una.')

    def ver_contrato(self, obj):
        # Va al formulario intermedio (no genera nada todavía) — ahí se ven
        # los contratos ya generados y solo se sube un PDF nuevo si el
        # usuario lo pide explícitamente. Antes apuntaba directo a
        # generar_contrato, que subía un PDF nuevo en CADA clic.
        if obj.id and obj.estado == 'CONFIRMADA':
            return ui.boton_icono(reverse('admin:cotizacion_contrato_form', args=[obj.id]),
                                  'file-signature', 'Contrato')
        return ui.hueco_icono()
    ver_contrato.short_description = "Contrato"

    def _items_menu(self, obj):
        items = []
        plan = getattr(obj, 'plan_pago', None)
        if plan and plan.activo:
            parcialidades = plan.parcialidades.all()
            pagadas = sum(1 for p in parcialidades if p.pagada)
            items.append({'texto': f'Plan de pagos ({pagadas}/{len(parcialidades)})',
                          'url': reverse('plan_pagos_pdf', args=[obj.id]), 'icono': 'calendar-check',
                          'nueva_pestana': True})
        elif obj.precio_final > 0:
            url_plan = reverse('generar_plan_pagos', args=[obj.id])
            items.append({'texto': 'Plan de pagos automático', 'url': url_plan, 'icono': 'calendar-plus'})
            items += [{'texto': f'Plan en {n} pagos', 'url': f'{url_plan}?parcialidades={n}', 'icono': 'calendar-plus'}
                      for n in range(2, 7)]
        items.append({'separador': True})
        items.append({'texto': 'Lista de compras', 'url': reverse('cotizacion_lista_compras', args=[obj.id]),
                      'icono': 'basket-shopping', 'nueva_pestana': True})
        portal = getattr(obj, 'portal', None)
        if portal and portal.activo:
            url = portal.get_full_url()
            items.append({'separador': True})
            items.append({'texto': 'Enviar portal por WhatsApp',
                          'url': reverse('admin:cotizacion_enviar_portal_wa', args=[obj.id]), 'icono': 'comment',
                          'confirmar': f'¿Enviar el portal por WhatsApp a {obj.cliente.nombre}?'})
            items.append({'texto': 'Copiar enlace del portal', 'copiar': url, 'icono': 'link'})
        return items

    @admin.display(description="")
    def acciones_display(self, obj):
        """PDF, email, contrato y portal a la vista; lo demás en el menú "⋯".
        Antes eran 8 botones de texto que no cabían en la fila."""
        portal = getattr(obj, 'portal', None)
        boton_portal = (ui.boton_icono(portal.get_full_url(), 'arrow-up-right-from-square', 'Portal del cliente',
                                       nueva_pestana=True)
                        if portal and portal.activo else ui.hueco_icono())
        return ui.acciones(
            ui.boton_icono(reverse('cotizacion_pdf', args=[obj.id]), 'file-pdf', 'PDF de la cotización',
                           nueva_pestana=True),
            ui.boton_icono(reverse('cotizacion_email', args=[obj.id]), 'envelope', 'Enviar por email',
                           confirmar='¿Enviar cotización por email?'),
            self.ver_contrato(obj),
            boton_portal,
            ui.menu_acciones(self._items_menu(obj)),
        )

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('<int:cotizacion_id>/contrato/',
                self.admin_site.admin_view(self.contrato_form_view),
                name='cotizacion_contrato_form'),
            path('<int:cotizacion_id>/descuentos/',
                self.admin_site.admin_view(self.descuentos_view),
                name='cotizacion_descuentos'),
            path('hoja-operacion/',
                self.admin_site.admin_view(hojas_operacion),
                name='cotizacion_hojas_operacion'),
            path('<int:cotizacion_id>/hoja-operacion/',
                self.admin_site.admin_view(hoja_operacion),
                name='cotizacion_hoja_operacion'),
            path('<int:cotizacion_id>/enviar-portal-whatsapp/',
                self.admin_site.admin_view(self.enviar_portal_wa_view),
                name='cotizacion_enviar_portal_wa'),
        ]
        return custom_urls + urls

    def enviar_portal_wa_view(self, request, cotizacion_id):
        """Manda el portal por la API de WhatsApp (número de Kooxi), sin abrir wa.me."""
        from comunicacion.services_notificaciones import EnvioPortalError, enviar_portal_whatsapp

        regreso = request.META.get('HTTP_REFERER') or reverse('admin:comercial_cotizacion_changelist')
        if not request.user.has_perm('comercial.change_cotizacion'):
            messages.error(request, "No tienes permiso para enviar mensajes de cotizaciones.")
            return redirect(regreso)
        cotizacion = get_object_or_404(Cotizacion.objects.select_related('cliente'), pk=cotizacion_id)
        try:
            enviar_portal_whatsapp(cotizacion)
        except EnvioPortalError as e:
            messages.error(request, f"COT-{cotizacion.pk:03d}: {e}")
        else:
            messages.success(request, f"Portal enviado por WhatsApp a {cotizacion.cliente.nombre}.")
        return redirect(regreso)

    def descuentos_view(self, request, cotizacion_id):
        """Página intermedia: muestra descuentos aplicables y ya aplicados,
        y permite aplicar/revertir manualmente. Solo staff con permiso de
        cambio de cotizaciones."""
        from .models import Descuento, DescuentoAplicado
        from .services_descuentos import DescuentoService

        if not request.user.has_perm('comercial.change_cotizacion') or es_vendedor(request.user):
            messages.error(request, "No tienes permiso para aplicar descuentos.")
            return redirect('admin:comercial_cotizacion_changelist')

        cotizacion = get_object_or_404(Cotizacion, id=cotizacion_id)

        if request.method == 'POST':
            accion = request.POST.get('accion')
            try:
                if accion == 'aplicar':
                    descuento = get_object_or_404(Descuento, id=request.POST.get('descuento_id'))
                    DescuentoService.aplicar(cotizacion, descuento, usuario=request.user, modo='MANUAL')
                    messages.success(request, f'Descuento "{descuento.nombre}" aplicado.')
                    if cotizacion.precio_final <= 0:
                        if cotizacion.estado == 'CONFIRMADA':
                            messages.info(request, 'Cortesía total: la cotización quedó CONFIRMADA y aparta la fecha.')
                        elif cotizacion.estado in Cotizacion.ESTADOS_SIN_APARTAR:
                            messages.warning(
                                request, 'Cortesía total, pero no se pudo confirmar: '
                                f'{cotizacion.motivo_no_confirmable_por_pago()}.')
                elif accion == 'aplicar_automaticos':
                    aplicados = DescuentoService.aplicar_automaticos(cotizacion, usuario=request.user)
                    if aplicados:
                        nombres = ", ".join(a.descuento.nombre for a in aplicados)
                        messages.success(request, f'Aplicados automáticamente: {nombres}.')
                    else:
                        messages.info(request, 'No hay descuentos automáticos aplicables.')
                elif accion == 'revertir':
                    da = get_object_or_404(DescuentoAplicado, id=request.POST.get('aplicado_id'), cotizacion=cotizacion)
                    DescuentoService.revertir(da)
                    messages.success(request, f'Descuento "{da.descuento.nombre}" revertido.')
            except Exception as e:
                messages.error(request, f'Error: {e}')
            return redirect(request.path)

        candidatos = DescuentoService.evaluar_automaticos(cotizacion)
        aplicados = cotizacion.descuentos_aplicados.select_related('descuento', 'aplicado_por').all()
        ids_aplicados = set(cotizacion.descuentos_aplicados.filter(activo=True).values_list('descuento_id', flat=True))
        manuales = Descuento.objects.filter(modo='MANUAL', activo=True).exclude(id__in=ids_aplicados)

        context = {
            **self.admin_site.each_context(request),
            'title': f'Descuentos — {cotizacion}',
            'cotizacion': cotizacion,
            'candidatos': candidatos,
            'manuales': manuales,
            'aplicados': aplicados,
            'opts': self.model._meta,
        }
        return render(request, 'admin/comercial/cotizacion/descuentos.html', context)

    actions = ['evaluar_descuentos_aplicables', 'aplicar_beneficio_referido', 'asignar_vendedor',
               'hoja_operacion_pdf']

    @admin.action(description='Hoja de operación (PDF)')
    def hoja_operacion_pdf(self, request, queryset):
        """Un solo PDF con la hoja de cada venta operable seleccionada (máximo `MAX_HOJAS`)."""
        if es_vendedor(request.user):
            raise PermissionDenied
        ids = list(queryset.values_list('pk', flat=True))
        operables = list(cotizaciones_operables().filter(pk__in=ids))
        omitidas = sorted(set(ids) - {c.pk for c in operables})
        if not operables:
            self.message_user(request, 'Ninguna de las seleccionadas es un evento, pasadía, arrendamiento u hospedaje '
                                       'confirmado o ejecutado.', messages.ERROR)
            return None
        if len(operables) > MAX_HOJAS:
            self.message_user(request, f'Selecciona máximo {MAX_HOJAS} cotizaciones por PDF '
                                       f'(elegiste {len(operables)}).', messages.ERROR)
            return None
        if omitidas:
            folios = ', '.join(f'COT-{pk:03d}' for pk in omitidas)
            self.message_user(request, f'Se omitieron por no ser operables: {folios}.', messages.WARNING)
        ids = ','.join(str(c.pk) for c in operables)
        return redirect(f"{reverse('admin:cotizacion_hojas_operacion')}?ids={ids}")

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        # Botón «Hoja de operación» (plantilla del detalle): solo operable y nunca para un vendedor.
        if obj is not None and obj.pk and not es_vendedor(request.user) \
                and obj.estado in ESTADOS_OPERABLES and obj.tipo_servicio in SERVICIOS_OPERABLES:
            context['hoja_operacion_url'] = reverse('admin:cotizacion_hoja_operacion', args=[obj.pk])
        return super().render_change_form(request, context, add, change, form_url, obj)

    @admin.action(description='Asignar vendedor (Dirección)')
    def asignar_vendedor(self, request, queryset):
        """Cambio manual de atribución, también sobre ventas ya confirmadas. Solo superusuario."""
        from nomina.models import Empleado
        from ventas.services_atribucion import atribuir

        if not request.user.is_superuser:
            raise PermissionDenied
        vendedores = Empleado.objects.filter(puesto='VENTAS', activo=True).order_by('nombre')
        elegido = vendedores.filter(pk=request.POST.get('vendedor') or None).first()
        if request.POST.get('confirmar') == 'si' and elegido is not None:
            hechas = sum(1 for c in queryset if atribuir(c, elegido, 'MANUAL', usuario=request.user, forzar=True))
            self.message_user(request, f'{hechas} cotización(es) atribuida(s) a {elegido.nombre}.',
                              messages.SUCCESS if hechas else messages.WARNING)
            return None
        return TemplateResponse(request, 'admin/comercial/cotizacion/asignar_vendedor.html', {
            **self.admin_site.each_context(request),
            'title': 'Asignar vendedor', 'queryset': queryset, 'vendedores': vendedores,
            'opts': self.model._meta, 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
            'action_name': request.POST.get('action'),
        })

    @admin.action(description="Aplicar beneficio de referido")
    def aplicar_beneficio_referido(self, request, queryset):
        """Aplica a una cotización el beneficio que su cliente ganó por recomendar (solo si es la mejor promoción)."""
        if not (request.user.is_superuser or request.user.has_perm('comercial.add_descuentoaplicado')):
            self.message_user(request, "No tienes permiso para aplicar descuentos.", messages.ERROR)
            return
        if queryset.count() != 1:
            self.message_user(request, "Selecciona exactamente una cotización.", messages.WARNING)
            return
        from marketing.services.referidos import aplicar
        r = aplicar(queryset.first(), usuario=request.user)
        self.message_user(request, f"{r.motivo} (${r.monto:,.2f} sin IVA)" if r.aplicado else r.motivo,
                          messages.SUCCESS if r.aplicado else messages.WARNING)

    @admin.action(description="Evaluar descuentos aplicables")
    def evaluar_descuentos_aplicables(self, request, queryset):
        """Abre la página de descuentos para una cotización BORRADOR/COTIZADA."""
        if queryset.count() != 1:
            self.message_user(request, "Selecciona exactamente una cotización.", messages.WARNING)
            return
        cot = queryset.first()
        if cot.estado not in ('BORRADOR', 'COTIZADA'):
            self.message_user(request, "Solo BORRADOR o COTIZADA admiten evaluar descuentos.", messages.WARNING)
            return
        from django.urls import reverse as _reverse
        return redirect(_reverse('admin:cotizacion_descuentos', args=[cot.id]))

    def contrato_form_view(self, request, cotizacion_id):
        """Formulario intermedio para seleccionar tipo y depósito antes de generar."""
        from .models import ContratoServicio
        cotizacion = get_object_or_404(Cotizacion, id=cotizacion_id)

        if cotizacion.estado != 'CONFIRMADA':
            messages.error(request, "Solo cotizaciones confirmadas.")
            return redirect('admin:comercial_cotizacion_changelist')

        contratos_previos = ContratoServicio.objects.filter(cotizacion=cotizacion).order_by('-generado_en')

        if request.method == 'POST':
            return redirect(f"/cotizacion/{cotizacion_id}/contrato/generar/?"
                        f"deposito={request.POST.get('deposito_garantia','0')}")

        from django.conf import settings

        from .reglas_contrato import deposito_sugerido
        context = {
            **self.admin_site.each_context(request),
            'title': f'Generar Contrato — {cotizacion}',
            'cotizacion': cotizacion,
            'contrato_propio_activo': settings.ERP_CONTRATO_PROPIO_ACTIVO,
            'deposito_sugerido': deposito_sugerido(cotizacion),
            'deposito_existente': getattr(cotizacion, 'deposito_garantia', None),
            'contratos_previos': contratos_previos,
            'opts': self.model._meta,
        }
        return render(request, 'admin/comercial/cotizacion/contrato_form.html', context)


class CambiarCuentaBancariaMixin:
    """Acción «Cambiar cuenta bancaria» (herramienta de corrección, no un paso del flujo normal) para un admin
    de Pago o MovimientoDeposito; el servicio es `contabilidad.services_cuenta_bancaria`."""

    @admin.action(description="Cambiar cuenta bancaria (reapunta la póliza)")
    def cambiar_cuenta_bancaria(self, request, queryset):
        """Paso intermedio propio: elige la cuenta y confirma; solo con `confirmar=si` y cuenta válida escribe."""
        from contabilidad.models import CuentaBancaria
        from contabilidad.services_cuenta_bancaria import CambioCuentaRechazado, cambiar_cuenta_bancaria

        opts = self.model._meta
        if not request.user.has_perm(f'{opts.app_label}.change_{opts.model_name}'):
            raise PermissionDenied
        cuentas = CuentaBancaria.objects.filter(activa=True, cuenta_contable__isnull=False)
        elegida = cuentas.filter(pk=request.POST.get('cuenta') or 0).first()
        if request.POST.get('confirmar') == 'si' and elegida:
            cambiados = 0
            for obj in queryset:
                try:
                    cambiar_cuenta_bancaria(obj, elegida, request.user)
                    cambiados += 1
                except CambioCuentaRechazado as e:
                    self.message_user(request, f"{opts.verbose_name.capitalize()} #{obj.pk}: {e}", messages.ERROR)
            if cambiados:
                self.message_user(request, f"{cambiados} {opts.verbose_name}(s) cambiado(s) a «{elegida}».",
                                  messages.SUCCESS)
            return None
        contexto = {
            **self.admin_site.each_context(request),
            'title': "Cambiar cuenta bancaria",
            'queryset': queryset,
            'cuentas': cuentas,
            'opts': opts,
            'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
            'action_name': request.POST.get('action'),
        }
        return TemplateResponse(request, 'admin/comercial/pago/cambiar_cuenta_bancaria.html', contexto)


@admin.register(Pago)
class PagoAdmin(CambiarCuentaBancariaMixin, admin.ModelAdmin):
    change_list_template = "admin/comercial/pago/change_list.html"
    list_display = ('cotizacion', 'tipo_badge', 'concepto_display', 'fecha_display', 'monto_display', 'metodo',
                    'comision_display', 'referencia', 'registro_display')
    list_filter = (filtro_periodo('fecha_pago', 'Fecha de pago'), 'tipo', ('metodo', con_titulo('Método')),
                   FacturacionPagoFilter, EstadoCotizacionDelPagoFilter, ConComisionTPVFilter, 'concepto')
    search_fields = ('cotizacion__cliente__nombre', 'referencia', 'cotizacion__nombre_evento')
    search_help_text = 'Cliente, evento o referencia'
    readonly_fields = ('usuario', 'created_at', 'updated_at')
    date_hierarchy = 'fecha_pago'
    actions = ['registrar_reembolso', 'reembolsar_en_openpay', 'cambiar_cuenta_bancaria']

    def get_form(self, request, obj=None, **kwargs):
        return candado_vendedor_en_pagos(super().get_form(request, obj, **kwargs), request)

    def get_actions(self, request):
        return {} if es_vendedor(request.user) else super().get_actions(request)

    def get_readonly_fields(self, request, obj=None):
        # La cuenta bancaria solo se elige al crear; cambiarla después reapunta la póliza (otro flujo).
        extra = ('cuenta_bancaria',) if obj else ()
        return tuple(self.readonly_fields) + extra
    fieldsets = (
        ('Tipo', {'fields': ('tipo', 'concepto')}),
        ('Datos', {'fields': ('cotizacion', 'fecha_pago', 'monto', 'metodo', 'cuenta_bancaria', 'referencia', 'notas')}),
        ('Comisión de terminal', {
            'fields': ('comision_tpv',),
            'description': 'Solo aplica a pagos cobrados con la terminal física (tarjeta de crédito/débito). '
                            'Captura el monto exacto que descontó el banco (IVA incluido) — genera automáticamente '
                            'la póliza del gasto financiero al guardar.',
        }),
        ('Facturación', {'fields': ('solicitar_factura',)}),
        ('Auditoría', {'fields': ('usuario', 'created_at', 'updated_at')}),
    )

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion', 'cotizacion__cliente', 'usuario')

    @admin.display(description='Tipo', ordering='tipo')
    def tipo_badge(self, obj):
        return ui.badge(obj.get_tipo_display(), ui.ERROR if obj.tipo == 'REEMBOLSO' else ui.EXITO)

    @admin.display(description='Concepto', ordering='concepto')
    def concepto_display(self, obj):
        # "Pago de la venta" / "Ingreso adicional (…)": en la lista basta la palabra clave
        return 'Venta' if obj.concepto == 'VENTA' else 'Extra'

    @admin.display(description='Fecha', ordering='fecha_pago')
    def fecha_display(self, obj):
        return date_format(obj.fecha_pago, 'd M Y') if obj.fecha_pago else ui.vacio()

    @admin.display(description='Monto', ordering='monto')
    def monto_display(self, obj):
        if obj.tipo == 'REEMBOLSO':
            return ui.monto(-obj.monto, tono=ui.ERROR)
        return ui.monto(obj.monto)

    @admin.display(description='Comisión TPV', ordering='comision_tpv')
    def comision_display(self, obj):
        return ui.monto(obj.comision_tpv) if obj.comision_tpv else ui.vacio(numerico=True)

    @admin.display(description='Registrado por', ordering='created_at')
    def registro_display(self, obj):
        cuando = date_format(timezone.localtime(obj.created_at), 'd M Y H:i') if obj.created_at else ''
        return format_html('{}<div class="qkt-sub">{}</div>', obj.usuario or '—', cuando)

    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.usuario = request.user
        super().save_model(request, obj, form, change)

    @confirmar_accion_destructiva(
        "¿Registrar un reembolso espejo de los pagos seleccionados? Crea un "
        "Pago tipo REEMBOLSO por cada uno, reduciendo el ingreso registrado."
    )
    def registrar_reembolso(self, request, queryset):
        """Crea un Pago tipo REEMBOLSO espejo por cada pago seleccionado."""
        creados = 0
        errores = []
        for pago in queryset.filter(tipo='INGRESO'):
            try:
                Pago.objects.create(
                    cotizacion=pago.cotizacion,
                    tipo='REEMBOLSO',
                    fecha_pago=timezone.now().date(),
                    monto=pago.monto,
                    metodo=pago.metodo,
                    referencia=f"REEMB de pago #{pago.pk}",
                    notas=f"Reembolso generado desde admin del pago #{pago.pk}",
                    usuario=request.user,
                )
                creados += 1
            except Exception as e:
                errores.append(f"Pago #{pago.pk}: {e}")
        if creados:
            self.message_user(request, f"{creados} reembolso(s) registrado(s).", messages.SUCCESS)
        for err in errores:
            self.message_user(request, err, messages.ERROR)
    registrar_reembolso.short_description = "Registrar reembolso (espejo del pago)"

    @confirmar_accion_destructiva(
        "¿Reembolsar en Openpay los pagos seleccionados? Dispara el refund "
        "real contra la API de Openpay — mueve dinero de verdad."
    )
    def reembolsar_en_openpay(self, request, queryset):
        """Dispara el refund real en Openpay para pagos que vinieron de ahí.
        Es adicional a 'registrar_reembolso' (que solo crea el registro interno)."""
        from .services_openpay import reembolsar_cargo_openpay
        ok, errores = 0, []
        for pago in queryset:
            resultado = reembolsar_cargo_openpay(pago)
            if resultado['ok']:
                ok += 1
            else:
                errores.append(f"Pago #{pago.pk}: {resultado['mensaje']}")
        if ok:
            self.message_user(request, f"{ok} reembolso(s) procesado(s) en Openpay.", messages.SUCCESS)
        for err in errores:
            self.message_user(request, err, messages.ERROR)
    reembolsar_en_openpay.short_description = "Reembolsar en Openpay (además de registrar reembolso)"

    # ─── Simulador de pago (no guarda nada) ──────────────────────
    # Para "¿cómo se comportaría esto?" sin crear un Pago real — que dispararía
    # póliza contable y solicitud de factura de verdad, y contaminaría el saldo
    # que ve el cliente en su portal. Reusa Pago.full_clean() sobre una
    # instancia en memoria: la misma validación real, sin persistir nada.
    def get_urls(self):
        urls = super().get_urls()
        my_urls = [path('simular/', self.admin_site.admin_view(self.simular_view), name='comercial_pago_simular')]
        return my_urls + urls

    def simular_view(self, request):
        from decimal import Decimal, InvalidOperation

        from django.core.exceptions import ValidationError

        from .services import calcular_desglose_proporcional

        q = request.GET.get('q', '').strip()
        cotizacion_id = request.GET.get('cotizacion_id', '').strip()
        monto_str = request.GET.get('monto', '').strip()
        metodo = request.GET.get('metodo') or Pago.METODOS[0][0]

        cotizaciones_encontradas = []
        cotizacion = None
        simulacion = None
        error_monto = None

        if q and not cotizacion_id:
            qs = Cotizacion.objects.select_related('cliente').exclude(estado='CANCELADA')
            folio = q.upper().removeprefix('COT-').strip()
            if folio.isdigit():
                qs = qs.filter(pk=int(folio))
            else:
                qs = qs.filter(Q(cliente__nombre__icontains=q) | Q(nombre_evento__icontains=q))
            cotizaciones_encontradas = list(qs.order_by('-created_at')[:20])

        if cotizacion_id.isdigit():
            cotizacion = Cotizacion.objects.select_related('cliente').filter(pk=int(cotizacion_id)).first()

        if cotizacion and monto_str:
            try:
                monto = Decimal(monto_str)
                if monto <= 0:
                    raise InvalidOperation
            except InvalidOperation:
                error_monto = "Ingresa un monto válido, mayor a cero."
            else:
                pago_prueba = Pago(
                    cotizacion=cotizacion, tipo='INGRESO', concepto='VENTA',
                    monto=monto, metodo=metodo, fecha_pago=timezone.now().date(),
                )
                try:
                    pago_prueba.full_clean()
                except ValidationError as e:
                    error_monto = ' '.join(
                        f"{campo}: {'; '.join(msgs)}" for campo, msgs in e.message_dict.items()
                    )
                else:
                    saldo_antes = cotizacion.saldo_pendiente()
                    minimo, motivo_minimo = cotizacion.monto_minimo_pago_detalle()
                    desglose = calcular_desglose_proporcional(monto, cotizacion)
                    saldo_despues = saldo_antes - monto
                    total_pagado_despues = cotizacion.total_pagado() + monto
                    porcentaje_pagado_despues = (
                        (total_pagado_despues / cotizacion.precio_final * 100)
                        if cotizacion.precio_final else Decimal('0')
                    )
                    porcentaje_minimo_confirmar = cotizacion.PORCENTAJE_PRIMER_PAGO

                    simulacion = {
                        'monto': monto,
                        'saldo_antes': saldo_antes,
                        'saldo_despues': saldo_despues,
                        'minimo': minimo,
                        'motivo_minimo': motivo_minimo,
                        'cumple_minimo': (monto >= minimo) if minimo else True,
                        'desglose': desglose,
                        'porcentaje_pagado_despues': porcentaje_pagado_despues,
                        'porcentaje_minimo_confirmar': porcentaje_minimo_confirmar,
                        'alcanzaria_confirmar': porcentaje_pagado_despues >= porcentaje_minimo_confirmar,
                        'cerraria_cotizacion': saldo_despues <= Decimal('0.50'),
                    }

        context = {
            **self.admin_site.each_context(request),
            'title': "Simulador de pago",
            'q': q,
            'cotizaciones_encontradas': cotizaciones_encontradas,
            'cotizacion': cotizacion,
            'monto_str': monto_str,
            'metodo': metodo,
            'metodos': Pago.METODOS,
            'simulacion': simulacion,
            'error_monto': error_monto,
        }
        return render(request, 'admin/comercial/simulador_pago.html', context)


class GastoInline(admin.TabularInline):
    model = Gasto
    extra = 0
    can_delete = True
    fields = ('cantidad', 'unidad_medida', 'descripcion', 'precio_unitario', 'total_linea', 'categoria', 'evento_relacionado')
    readonly_fields = ('cantidad', 'unidad_medida', 'descripcion', 'precio_unitario', 'total_linea')
    def get_readonly_fields(self, request, obj=None): return [f for f in self.readonly_fields]

    def has_view_permission(self, request, obj=None):
        # Quien ve la compra ve sus renglones; `view_gasto` abre además el reporte de gastos.
        return request.user.has_perm('comercial.view_compra')

@admin.register(Compra)
class CompraAdmin(admin.ModelAdmin):
    change_list_template = "comercial/compra_change_list.html"
    list_display = ('fecha_display', 'proveedor_display', 'total_format', 'categoria', 'pagado_con', 'es_deducible',
                    'cfdi_display', 'ver_pdf')
    list_editable = ('categoria', 'es_deducible')
    list_filter = (('es_deducible', con_titulo('Fiscal')), CfdiCompraFilter, PolizaCompraFilter, 'categoria',
                   ('forma_pago', con_titulo('Forma de pago')), 'cuenta_pago')
    actions = ['cambiar_forma_pago']
    filtros_visibles = 4
    columnas_texto = ('proveedor_display',)
    search_fields = ('proveedor__nombre', 'proveedor_nombre', 'uuid', 'rfc_emisor')
    date_hierarchy = 'fecha_emision'
    autocomplete_fields = ['proveedor']
    readonly_fields = ('proveedor_nombre',)
    inlines = [GastoInline]
    fieldsets = (
        ('Archivo Fuente (Opcional)', {
            'fields': ('archivo_xml', 'archivo_pdf'),
            'description': 'Si no hay factura (ej. compra en el extranjero), deja este bloque vacío y '
                            'captura los datos a mano abajo — el gasto se registrará como no deducible.',
        }),
        ('Datos Generales', {
            'fields': ('fecha_emision', 'proveedor', 'proveedor_nombre', 'rfc_emisor', 'uuid'),
            'description': 'El campo "Proveedor" se busca/crea automáticamente en el catálogo por RFC o '
                            'nombre al guardar (desde el XML o desde el nombre que captures). Puedes '
                            'corregirlo con el buscador, o dar de alta uno nuevo con el botón "+".',
        }),
        ('Contabilidad', {
            'fields': ('categoria', 'unidad_negocio', 'forma_pago', 'cuenta_pago', 'es_deducible'),
            'description': 'La categoría sale del proveedor; si la cambias, se reclasifica la póliza y el '
                            'proveedor la recuerda. Pagada con cuenta bancaria: sin unidad de negocio y cuenta de pago, la '
                            'póliza queda en BORRADOR y no se aplica. En efectivo sale de Caja; pagada por el dueño cuenta '
                            'como su aportación. "Deducible" se fuerza a No si no hay UUID (sin CFDI) o si se pagó en '
                            'efectivo más de $2,000 (art. 27-III LISR: tampoco acredita IVA).',
        }),
        ('Totales Globales', {'fields': ('subtotal', 'descuento', 'iva', 'ret_isr', 'ret_iva', 'total')})
    )
    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']
    def get_urls(self):
        urls = super().get_urls()
        my_urls = [path('carga-masiva/', self.admin_site.admin_view(self.carga_masiva_view), name='compra_carga_masiva')]
        return my_urls + urls
    def carga_masiva_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        from io import BytesIO

        from django.core.files.uploadedfile import InMemoryUploadedFile

        from contabilidad.models import UnidadNegocio

        from .services import analizar_xml_compra

        if request.method == "POST":
            files = request.FILES.getlist('xml_files')
            if not files:
                messages.error(request, "No seleccionaste ningún archivo.")
                return redirect('.')

            # Si forzaron unidad manual, respetarla
            unidad_id = request.POST.get('unidad_negocio')
            unidad_fija = None
            if unidad_id:
                unidad_fija = UnidadNegocio.objects.filter(pk=unidad_id).first()

            ignorar_filtros = request.POST.get('ignorar_filtros') == '1'

            exitos = errores = excluidas = duplicadas = clasificadas = 0
            motivos_excluidas = []
            motivos_duplicadas = []
            for f in files:
                try:
                    f.seek(0)
                    file_content = f.read()
                    if not file_content or len(file_content) < 100:
                        raise ValueError(f"Archivo vacío o muy pequeño ({len(file_content)} bytes)")

                    valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(file_content)

                    if not valido and not ignorar_filtros:
                        if es_duplicado:
                            duplicadas += 1
                            motivos_duplicadas.append(f"{f.name}: {motivo}")
                        else:
                            excluidas += 1
                            motivos_excluidas.append(f"{f.name}: {motivo}")
                        continue

                    # Si no se forzó una unidad manual, Compra.save() la
                    # detecta sola a partir del RFC receptor del propio XML
                    # (misma lógica que analizar_xml_compra, sin duplicarla aquí).
                    file_io = BytesIO(file_content)
                    new_file = InMemoryUploadedFile(
                        file=file_io,
                        field_name='archivo_xml',
                        name=f.name,
                        content_type='application/xml',
                        size=len(file_content),
                        charset=None
                    )
                    compra = Compra.objects.create(archivo_xml=new_file, unidad_negocio=unidad_fija)
                    exitos += 1
                    if compra.categoria != 'SIN_CLASIFICAR':
                        clasificadas += 1
                except Exception as e:
                    errores += 1
                    print(f"Error subiendo {f.name}: {e}")

            if exitos > 0:
                messages.success(
                    request,
                    f"{exitos} factura(s) del negocio procesada(s) correctamente; {clasificadas} ya "
                    "clasificada(s) por su proveedor. "
                    + (f"{exitos - clasificadas} quedaron 'Sin Clasificar': asígnales categoría en la "
                       "lista de Compras y el proveedor la recordará para sus próximas facturas. "
                       if exitos > clasificadas else "")
                    + "Las que pertenecen a una unidad de negocio con una sola cuenta bancaria activa ya "
                    "quedaron aplicadas solas; el resto se queda en BORRADOR hasta que subas el estado de "
                    "cuenta del mes y uses ahí la acción «Sugerir y aplicar Compras pendientes»."
                )
            if duplicadas > 0:
                resumen_dup = "; ".join(motivos_duplicadas[:5])
                extra_dup = f" (+{duplicadas - 5} más)" if duplicadas > 5 else ""
                messages.warning(
                    request,
                    f"{duplicadas} factura(s) OMITIDA(S) por ser duplicadas (ya existían): {resumen_dup}{extra_dup}"
                )
            if excluidas > 0:
                resumen = "; ".join(motivos_excluidas[:5])
                extra = f" (+{excluidas - 5} más)" if excluidas > 5 else ""
                messages.warning(
                    request,
                    f"{excluidas} factura(s) EXCLUIDA(S) por no pertenecer al negocio: {resumen}{extra}"
                )
            if errores > 0:
                messages.error(request, f"{errores} archivo(s) con errores técnicos (XML corrupto o inválido).")
            return redirect('..')

        # GET: mostrar formulario con unidades de negocio
        unidades = UnidadNegocio.objects.filter(activa=True)
        return render(request, 'comercial/carga_masiva_xml.html', {
            'title': 'Carga Masiva de XML',
            'unidades': unidades,
        })
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('proveedor', 'cuenta_pago')

    def get_readonly_fields(self, request, obj=None):
        # Cambiar cómo se pagó reescribe la póliza: es la acción «Cambiar forma de pago», no el formulario.
        extra = ('forma_pago', 'cuenta_pago') if obj else ()
        return tuple(self.readonly_fields) + extra

    @admin.display(description='Pagado con', ordering='forma_pago')
    def pagado_con(self, obj):
        if obj.forma_pago == 'EFECTIVO':
            return ui.badge('Efectivo', ui.ALERTA)
        if obj.forma_pago == 'DUENO':
            return ui.badge('Dueño', ui.INFO)
        return obj.cuenta_pago or ui.vacio()

    def has_forma_pago_permission(self, request):
        return request.user.is_superuser

    @admin.action(description="Cambiar forma de pago (reescribe la póliza)", permissions=['forma_pago'])
    def cambiar_forma_pago(self, request, queryset):
        """Paso intermedio propio: elige forma (y cuenta) y confirma; solo con `confirmar=si` escribe."""
        from contabilidad.models import CuentaBancaria
        from contabilidad.services_compras import ReapunteRechazado, cambiar_forma_pago

        if not self.has_forma_pago_permission(request):
            raise PermissionDenied
        cuentas = CuentaBancaria.objects.filter(activa=True, cuenta_contable__isnull=False)
        forma = request.POST.get('forma')
        elegida = cuentas.filter(pk=request.POST.get('cuenta') or 0).first()
        if request.POST.get('confirmar') == 'si' and forma in dict(Compra.FORMAS_PAGO) \
                and (forma != 'CUENTA' or elegida):
            cambiadas = 0
            for compra in queryset:
                try:
                    cambiadas += cambiar_forma_pago(compra, forma, request.user, cuenta_bancaria=elegida)
                except ReapunteRechazado as e:
                    self.message_user(request, f"Compra #{compra.pk}: {e}", messages.ERROR)
            if cambiadas:
                self.message_user(request, f"{cambiadas} compra(s) cambiada(s) a «{dict(Compra.FORMAS_PAGO)[forma]}».",
                                  messages.SUCCESS)
            return None
        if request.POST.get('confirmar') == 'si':
            self.message_user(request, "Elige la forma de pago (y la cuenta, si es «Cuenta bancaria»).", messages.ERROR)
        contexto = {
            **self.admin_site.each_context(request),
            'title': "Cambiar forma de pago",
            'queryset': queryset,
            'cuentas': cuentas,
            'formas': Compra.FORMAS_PAGO,
            'opts': self.model._meta,
            'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
            'action_name': request.POST.get('action'),
        }
        return TemplateResponse(request, 'admin/comercial/compra/cambiar_forma_pago.html', contexto)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # La cuenta depende de la categoría y de si es deducible (sin CFDI va a
        # la subcuenta no deducible de su grupo).
        if change and {'categoria', 'es_deducible'} & set(form.changed_data):
            from contabilidad.services_compras import reclasificar_compra
            reclasificar_compra(obj)
        if change and 'categoria' in form.changed_data:
            from contabilidad.services_compras import recordar_en_proveedor
            otras = recordar_en_proveedor(obj)
            if otras:
                messages.info(request, f"{obj.proveedor} recordará «{obj.get_categoria_display()}»: "
                                       f"{otras} compra(s) más suya(s) quedaron clasificadas.")

    @admin.display(description='Fecha', ordering='fecha_emision')
    def fecha_display(self, obj):
        return date_format(obj.fecha_emision, 'd M Y') if obj.fecha_emision else ui.vacio()

    @admin.display(description='Proveedor', ordering='proveedor__nombre')
    def proveedor_display(self, obj):
        return obj.proveedor or obj.proveedor_nombre or ui.vacio()

    @admin.display(description='Total', ordering='total')
    def total_format(self, obj):
        return ui.monto(obj.total)

    @admin.display(description='CFDI', ordering='uuid')
    def cfdi_display(self, obj):
        if not obj.uuid:
            return ui.badge('Sin CFDI', ui.ALERTA)
        return format_html('<span class="qkt-codigo" title="{}">{}…</span>', obj.uuid, obj.uuid[:8])

    @admin.display(description='')
    def ver_pdf(self, obj):
        if obj.archivo_pdf:
            return ui.acciones(ui.boton_icono(url_descarga(obj, 'archivo_pdf'), 'file-pdf', 'PDF de la factura',
                                              nueva_pestana=True))
        return ui.acciones(ui.hueco_icono())

from .models import ContratoServicio, DepositoGarantia, FirmaContrato, MovimientoDeposito


@admin.register(ContratoServicio)
class ContratoServicioAdmin(admin.ModelAdmin):
    list_display  = ('numero', 'cotizacion', 'servicio_badge', 'deposito_display',
                     'generado_display', 'enviado_badge', 'firma_badge', 'acciones_display')
    list_filter   = (('tipo_servicio', con_titulo('Servicio')), ('enviado_email', con_titulo('Enviado por email')),
                     filtro_periodo('generado_en', 'Generado'))
    search_fields = ('numero', 'cotizacion__cliente__nombre')
    readonly_fields = ('numero', 'generado_por', 'generado_en', 'enviado_email')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion__cliente', 'generado_por', 'firma')

    @admin.display(description='Servicio', ordering='tipo_servicio')
    def servicio_badge(self, obj):
        return ui.badge(obj.get_tipo_servicio_display(), ui.INFO, categoria=True)

    @admin.display(description='Depósito', ordering='deposito_garantia')
    def deposito_display(self, obj):
        return ui.monto(obj.deposito_garantia) if obj.deposito_garantia else ui.vacio(numerico=True)

    @admin.display(description='Generado', ordering='generado_en')
    def generado_display(self, obj):
        cuando = date_format(timezone.localtime(obj.generado_en), 'd M Y H:i') if obj.generado_en else ''
        return format_html('{}<div class="qkt-sub">{}</div>', cuando, obj.generado_por or '—')

    @admin.display(description='Email', ordering='enviado_email')
    def enviado_badge(self, obj):
        return ui.badge('Enviado', ui.EXITO) if obj.enviado_email else ui.badge('Sin enviar', ui.NEUTRO)

    @admin.display(description="Firma")
    def firma_badge(self, obj):
        firma = getattr(obj, 'firma', None)
        if firma and firma.firmado:
            return ui.badge(f"Firmado {date_format(firma.firmado_en, 'd M Y')}", ui.EXITO)
        return ui.badge('Sin firmar', ui.NEUTRO)

    @admin.display(description='')
    def acciones_display(self, obj):
        firma = getattr(obj, 'firma', None)
        return ui.acciones(
            ui.boton_icono(url_descarga(obj, 'archivo'), 'file-pdf', 'PDF del contrato', nueva_pestana=True)
            if obj.archivo else ui.hueco_icono(),
            ui.boton_icono(url_descarga(firma, 'archivo_firmado'), 'file-signature', 'PDF firmado',
                           nueva_pestana=True)
            if firma and firma.firmado else ui.hueco_icono(),
            ui.boton_icono(reverse('contrato_email', args=[obj.id]), 'envelope',
                           'Reenviar por email' if obj.enviado_email else 'Enviar por email',
                           confirmar='¿Enviar el contrato por email al cliente?'),
        )


@admin.register(FirmaContrato)
class FirmaContratoAdmin(admin.ModelAdmin):
    """Evidencia de firma electrónica: solo lectura, nunca se edita ni se borra."""
    list_display = ('contrato', 'nombre_firmante', 'firmado_display', 'codigo_destino', 'ip', 'pdf_firmado')
    list_filter = (filtro_periodo('firmado_en', 'Firmado'),)
    search_fields = ('contrato__numero', 'nombre_firmante', 'contrato__cotizacion__cliente__nombre')
    exclude = ('codigo_hash', 'imagen_firma', 'archivo_firmado')
    readonly_fields = (
        'contrato', 'nombre_firmante', 'firmado_en', 'codigo_canal', 'codigo_destino',
        'codigo_enviado_en', 'intentos', 'ip', 'user_agent', 'acepta_publicidad',
        'acepta_transmision', 'hash_documento', 'hash_firmado', 'pdf_firmado',
        'created_at', 'updated_at',
    )

    @admin.display(description='Firmado', ordering='firmado_en')
    def firmado_display(self, obj):
        return date_format(timezone.localtime(obj.firmado_en), 'd M Y H:i') if obj.firmado_en else ui.vacio()

    @admin.display(description="PDF firmado")
    def pdf_firmado(self, obj):
        url = url_descarga(obj, 'archivo_firmado')
        if not url:
            return ui.vacio()
        return ui.acciones(ui.boton_icono(url, 'file-signature', 'Descargar PDF firmado', nueva_pestana=True))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RecepcionDepositoForm(forms.Form):
    monto = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    metodo = forms.ChoiceField(choices=[
        c for c in MovimientoDeposito.METODOS if c[0] not in ('PLATAFORMA', 'NO_APLICA')
    ])
    referencia = forms.CharField(max_length=100, required=False)
    fecha = forms.DateField(initial=timezone.localdate, widget=forms.DateInput(attrs={'type': 'date'}))


class LiquidacionDepositoForm(forms.Form):
    retencion_danos = forms.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0'), initial=Decimal('0'),
        label="Retención por daños (sin IVA)")
    retencion_servicio = forms.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0'), initial=Decimal('0'),
        label="Retención por tiempo extra o limpieza (IVA incluido)")
    desglose = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 4}), required=False,
        label="Desglose (obligatorio si se retiene: qué, evidencia y valuación)")
    reembolsar_openpay = forms.BooleanField(
        required=False, label="Devolver en Openpay (solo lo pagado con tarjeta)")
    metodo_devolucion = forms.ChoiceField(
        choices=[c for c in MovimientoDeposito.METODOS if c[0] in ('TRANSFERENCIA', 'EFECTIVO')],
        label="Si no es por Openpay, ¿cómo se devuelve?")
    referencia = forms.CharField(max_length=100, required=False, label="Referencia de la devolución")
    confirmar = forms.BooleanField(label="Confirmo la liquidación: no se puede deshacer")


class MovimientoDepositoInline(admin.TabularInline):
    model = MovimientoDeposito
    extra = 0
    can_delete = False
    fields = ('fecha', 'tipo', 'monto', 'metodo', 'cuenta_bancaria', 'referencia', 'desglose', 'created_by')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(MovimientoDeposito)
class MovimientoDepositoAdmin(CambiarCuentaBancariaMixin, admin.ModelAdmin):
    """Solo para corregir la cuenta bancaria de un movimiento (no aparece en el menú: se llega desde el
    depósito). Los movimientos son inmutables: sin alta, cambio ni borrado."""
    list_display = ('deposito', 'fecha', 'tipo', 'monto', 'metodo', 'cuenta_bancaria')
    list_filter = ('tipo', 'cuenta_bancaria')
    search_fields = ('deposito__cotizacion__cliente__nombre', 'referencia')
    actions = ['cambiar_cuenta_bancaria']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False if obj else super().has_change_permission(request, obj)


@admin.register(DepositoGarantia)
class DepositoGarantiaAdmin(admin.ModelAdmin):
    """Depósito en garantía (Issue #318). Los importes salen de sus movimientos;
    se opera con las pantallas de recepción y liquidación, nunca editando."""
    list_display = ('cotizacion', 'monto', 'recibido_col', 'estado_col', 'limite_devolucion_col', 'acciones')
    search_fields = ('cotizacion__cliente__nombre', 'cotizacion__nombre_evento')
    readonly_fields = ('cotizacion', 'monto', 'recibido_col', 'estado_col', 'limite_devolucion_col',
                       'created_by', 'created_at', 'updated_by', 'updated_at')
    fields = readonly_fields + ('notas',)
    inlines = [MovimientoDepositoInline]

    def has_add_permission(self, request):
        return False  # nace al generar el contrato con depósito

    def has_delete_permission(self, request, obj=None):
        return False

    TONOS_ESTADO = {'PENDIENTE': ui.ALERTA, 'PARCIAL': ui.ALERTA, 'EN_CUSTODIA': ui.INFO, 'LIQUIDADO': ui.EXITO}

    @admin.display(description="Recibido")
    def recibido_col(self, obj):
        return ui.monto(obj.recibido)

    @admin.display(description="Límite de devolución")
    def limite_devolucion_col(self, obj):
        fecha = obj.fecha_limite_devolucion
        return date_format(fecha, 'd M Y') if fecha else ui.vacio()

    @admin.display(description="Estado")
    def estado_col(self, obj):
        estado = obj.estado
        vencido = (estado == 'EN_CUSTODIA' and obj.fecha_limite_devolucion
                   and obj.fecha_limite_devolucion < timezone.localdate())
        if vencido:
            return ui.badge('Devolución vencida', ui.ERROR)
        return ui.badge_por_valor(estado, self.TONOS_ESTADO, obj.get_estado_display())

    @admin.display(description="")
    def acciones(self, obj):
        if obj.liquidado:
            return ui.vacio()
        botones = []
        if obj.por_recibir > 0:
            botones.append(ui.boton('Registrar recibido', reverse('admin:deposito_recepcion', args=[obj.pk])))
        if obj.en_custodia > 0:
            botones.append(ui.boton('Liquidar', reverse('admin:deposito_liquidar', args=[obj.pk])))
        return ui.acciones(*botones)

    def get_urls(self):
        propias = [
            path('<int:pk>/recepcion/', self.admin_site.admin_view(self.recepcion_view), name='deposito_recepcion'),
            path('<int:pk>/liquidar/', self.admin_site.admin_view(self.liquidar_view), name='deposito_liquidar'),
        ]
        return propias + super().get_urls()

    def _pantalla(self, request, deposito, form, titulo):
        return render(request, 'admin/comercial/depositogarantia/operacion.html', {
            **self.admin_site.each_context(request),
            'title': titulo, 'deposito': deposito, 'form': form, 'opts': self.model._meta,
        })

    def recepcion_view(self, request, pk):
        from .services_deposito import DepositoError, registrar_recepcion

        if not request.user.has_perm('comercial.change_depositogarantia'):
            messages.error(request, "No tienes permiso para operar depósitos.")
            return redirect('admin:comercial_depositogarantia_changelist')
        deposito = get_object_or_404(DepositoGarantia, pk=pk)
        form = RecepcionDepositoForm(request.POST or None, initial={'monto': deposito.por_recibir})
        if request.method == 'POST' and form.is_valid():
            try:
                registrar_recepcion(deposito, usuario=request.user, **form.cleaned_data)
                messages.success(request, "Depósito recibido registrado.")
                return redirect('admin:comercial_depositogarantia_change', pk)
            except DepositoError as e:
                form.add_error(None, str(e))
        return self._pantalla(request, deposito, form, f"Registrar depósito recibido — {deposito}")

    def liquidar_view(self, request, pk):
        from .services_deposito import DepositoError, liquidar

        if not request.user.has_perm('comercial.change_depositogarantia'):
            messages.error(request, "No tienes permiso para operar depósitos.")
            return redirect('admin:comercial_depositogarantia_changelist')
        deposito = get_object_or_404(DepositoGarantia, pk=pk)
        form = LiquidacionDepositoForm(request.POST or None)
        if request.method == 'POST' and form.is_valid():
            datos = dict(form.cleaned_data)
            datos.pop('confirmar')
            try:
                resultado = liquidar(deposito, usuario=request.user, **datos)
                messages.success(request, "Depósito liquidado: devuelto ${:,.2f}, retenido ${:,.2f}.".format(
                    resultado['devuelto'], resultado['retenido']))
                return redirect('admin:comercial_depositogarantia_change', pk)
            except DepositoError as e:
                form.add_error(None, str(e))
        return self._pantalla(request, deposito, form, f"Liquidar depósito — {deposito}")


@admin.register(RecordatorioPago)
class RecordatorioPagoAdmin(admin.ModelAdmin):
    list_display = (
        'parcialidad_info', 'cliente', 'fecha_envio',
        'estado_badge', 'monto_parcialidad'
    )
    list_filter = ('estado', filtro_periodo('fecha_envio', 'Fecha de envío'))
    search_fields = (
        'parcialidad__plan__cotizacion__cliente__nombre',
        'parcialidad__plan__cotizacion__nombre_evento',
    )
    readonly_fields = (
        'parcialidad', 'fecha_envio', 'estado',
        'mensaje_enviado', 'respuesta_api', 'error_detalle', 'created_at'
    )
    date_hierarchy = 'fecha_envio'
    ordering = ['-fecha_envio']

    TONOS_ESTADO = {'ENVIADO': ui.EXITO, 'FALLIDO': ui.ERROR, 'OMITIDO': ui.NEUTRO}

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('parcialidad__plan__cotizacion__cliente')

    @admin.display(description='Parcialidad')
    def parcialidad_info(self, obj):
        cot = obj.parcialidad.plan.cotizacion
        return format_html('<span class="qkt-codigo">COT-{:03d}</span><div class="qkt-sub">{}</div>',
                           cot.id, obj.parcialidad.concepto)

    @admin.display(description='Cliente')
    def cliente(self, obj):
        return obj.parcialidad.plan.cotizacion.cliente.nombre

    @admin.display(description='Monto')
    def monto_parcialidad(self, obj):
        return ui.monto(obj.parcialidad.monto)

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        return ui.badge_por_valor(obj.estado, self.TONOS_ESTADO, obj.get_estado_display())

    def has_add_permission(self, request): return False
    def has_delete_permission(self, request, obj=None): return False


@admin.register(BloqueoFecha)
class BloqueoFechaAdmin(admin.ModelAdmin):
    """Cierra fechas sin contratación (mantenimiento, reparaciones). Se crea
    también desde el calendario seleccionando los días. Nunca se borra: se
    desactiva para liberar las fechas."""
    list_display = ('periodo', 'motivo', 'estado', 'notas', 'created_by')
    list_filter = ('activo', ('motivo', con_titulo('Motivo')), filtro_periodo('fecha_inicio', 'Desde'))
    search_fields = ('notas',)
    date_hierarchy = 'fecha_inicio'
    fields = ('fecha_inicio', 'fecha_fin', 'motivo', 'notas', 'activo')
    actions = ['liberar_fechas']

    @admin.display(description='Fechas', ordering='fecha_inicio')
    def periodo(self, obj):
        return obj.periodo_display()

    @admin.display(description='Estado', ordering='activo')
    def estado(self, obj):
        return ui.badge('Bloqueada', ui.ERROR) if obj.activo else ui.badge('Liberada', ui.NEUTRO)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
        if obj.activo:
            self._avisar_cotizaciones_abiertas(request, obj)

    def _avisar_cotizaciones_abiertas(self, request, obj):
        """Las BORRADOR/COTIZADA de esas fechas ya no podrán pagarse ni
        confirmarse (`admite_pago_detalle`): que el equipo lo sepa."""
        from .disponibilidad import rango_traslapa
        inicio, fin = obj.rango_ocupado()
        abiertas = list(rango_traslapa(
            Cotizacion.objects.filter(estado__in=Cotizacion.ESTADOS_SIN_APARTAR), inicio, fin,
        ).order_by('fecha_evento')[:10])
        if abiertas:
            folios = ', '.join(f"COT-{c.id:03d}" for c in abiertas)
            messages.warning(request, (
                f"Hay cotizaciones abiertas en esas fechas que ya no podrán pagarse "
                f"ni confirmarse mientras siga el bloqueo: {folios}. Avísales a los clientes."
            ))

    def response_add(self, request, obj, post_url_continue=None):
        # Alta desde el calendario: volver a él, en el mes del bloqueo.
        if request.GET.get('desde') == 'calendario' and '_addanother' not in request.POST \
                and '_continue' not in request.POST:
            messages.success(request, f"Fechas bloqueadas: {obj.periodo_display()}.")
            return redirect(f"{reverse('calendario_unificado')}?fecha={obj.fecha_inicio.isoformat()}")
        return super().response_add(request, obj, post_url_continue)

    @admin.action(description='Liberar fechas (desactivar bloqueo)')
    def liberar_fechas(self, request, queryset):
        n = 0
        for bloqueo in queryset.filter(activo=True):
            bloqueo.activo = False
            bloqueo.updated_by = request.user
            bloqueo.save(update_fields=['activo', 'updated_by', 'updated_at'])
            n += 1
        messages.success(request, f"{n} bloqueo(s) liberado(s).")


@admin.register(AccionWhatsApp)
class AccionWhatsAppAdmin(admin.ModelAdmin):
    """Bitácora de las órdenes que Dirección da por WhatsApp (Fase 2b): cada
    propuesta y cómo terminó. Solo lectura: es evidencia, no se edita ni se borra."""
    list_display = ('folio', 'tipo_badge', 'cotizacion', 'monto_display', 'estado_badge', 'telefono', 'fecha_display')
    list_filter = (('tipo', con_titulo('Tipo')), ('estado', con_titulo('Estado')), filtro_periodo('created_at', 'Fecha'))
    search_fields = ('telefono', 'resumen', 'resultado')
    readonly_fields = tuple(f.name for f in AccionWhatsApp._meta.fields if f.name != 'token_hash')
    exclude = ('token_hash',)
    TONOS_ESTADO = {'PROPUESTA': ui.INFO, 'CONFIRMADA': ui.EXITO, 'CANCELADA': ui.NEUTRO,
                    'VENCIDA': ui.NEUTRO, 'RECHAZADA': ui.ALERTA, 'FALLIDA': ui.ERROR}

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion')

    @admin.display(description='Folio', ordering='id')
    def folio(self, obj):
        return ui.badge(f'#{obj.pk}', ui.NEUTRO)

    @admin.display(description='Tipo', ordering='tipo')
    def tipo_badge(self, obj):
        return ui.badge(obj.get_tipo_display(), ui.INFO)

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        return ui.badge_por_valor(obj.estado, self.TONOS_ESTADO, obj.get_estado_display())

    @admin.display(description='Monto', ordering='monto')
    def monto_display(self, obj):
        return ui.monto(obj.monto) if obj.monto is not None else ui.vacio(numerico=True)

    @admin.display(description='Fecha', ordering='created_at')
    def fecha_display(self, obj):
        return date_format(timezone.localtime(obj.created_at), 'd M Y H:i')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ==========================================
# CONTENIDO DE LANDING PAGE
# ==========================================
class CargaMasivaImagenLandingForm(forms.ModelForm):
    """Valida cada archivo de la carga masiva.

    `ImagenLanding.objects.create(imagen=archivo)` se salta la verificación
    del `ImageField`, así que un PDF renombrado o un `.heic` acabaría en el
    bucket y después rompería la página web con una imagen muerta. Pasando
    por el formulario, ese archivo se rechaza antes de subir nada.
    """

    class Meta:
        model = ImagenLanding
        fields = ('seccion', 'categoria_galeria', 'posicion_vertical',
                  'mostrar_en_galeria', 'titulo', 'imagen', 'orden')


class DesactivarSinArchivoMixin:
    """Acción compartida por los modelos de la landing que guardan imagen.

    Es una acción sobre la selección, no una columna de `list_display`:
    `exists()` es una petición de red por registro y en la lista dispararía
    una por fila en cada carga de página.
    """

    @admin.action(description="Desactivar los que ya no tienen archivo")
    def desactivar_sin_archivo(self, request, queryset):
        # Desactivar, nunca borrar: el archivo se puede volver a subir, pero
        # el orden, la categoría y el alt_text del registro no se recuperan.
        sin_archivo = []
        con_archivo = 0
        for obj in queryset:
            if not obj.imagen:
                continue
            if obj.imagen.storage.exists(obj.imagen.name):
                con_archivo += 1
            else:
                obj.activo = False
                sin_archivo.append(obj)

        if sin_archivo:
            queryset.model.objects.bulk_update(sin_archivo, ['activo'])
            messages.warning(
                request,
                f"{len(sin_archivo)} registro(s) sin archivo en el storage: "
                "quedaron desactivados y fuera de la página web. Vuelve a "
                "subirles la imagen y reactívalos."
            )
        if con_archivo:
            messages.success(request, f"{con_archivo} registro(s) conservan su archivo.")
        if not sin_archivo and not con_archivo:
            messages.info(request, "Ninguno de los registros seleccionados tiene imagen asignada.")


@admin.register(ImagenLanding)
class ImagenLandingAdmin(DesactivarSinArchivoMixin, admin.ModelAdmin):
    list_display = ('preview_mini', 'seccion', 'categoria_galeria', 'mostrar_en_galeria', 'titulo', 'orden', 'activo')
    list_filter = ('seccion', ('categoria_galeria', con_titulo('Categoría')), ('mostrar_en_galeria', con_titulo('En galería')), 'activo')
    list_editable = ('orden', 'activo')
    list_display_links = ('preview_mini', 'seccion')
    actions = ['desactivar_sin_archivo']
    fieldsets = (
        (None, {
            'fields': ('seccion', 'categoria_galeria', 'mostrar_en_galeria', 'imagen', 'posicion_vertical', 'preview_grande'),
        }),
        ('Detalles', {
            'fields': ('titulo', 'alt_text', 'orden', 'activo'),
        }),
    )
    readonly_fields = ('preview_grande',)

    def get_urls(self):
        urls = super().get_urls()
        my_urls = [path(
            'carga-masiva/',
            self.admin_site.admin_view(self.carga_masiva_view),
            name='imagenlanding_carga_masiva',
        )]
        return my_urls + urls

    def carga_masiva_view(self, request):
        from pathlib import Path

        from django.conf import settings
        from django.core.exceptions import PermissionDenied, TooManyFilesSent

        # admin_view() solo comprueba is_staff; esta vista crea registros, así
        # que exige además el permiso de alta del modelo.
        if not request.user.has_perm('comercial.add_imagenlanding'):
            raise PermissionDenied

        limite = settings.DATA_UPLOAD_MAX_NUMBER_FILES
        contexto = {
            'title': 'Carga masiva de imágenes',
            'secciones': ImagenLanding.SECCION_CHOICES,
            'categorias': ImagenLanding.CATEGORIA_GALERIA_CHOICES,
            'posiciones': PosicionLanding.choices,
            'limite_archivos': limite,
        }
        if request.method != 'POST':
            return render(request, 'comercial/carga_masiva_imagenes.html', contexto)

        try:
            # TooManyFilesSent salta al tocar request.POST/FILES, antes de que
            # la vista pueda contar nada. El límite no se sube globalmente
            # (es superficie de DoS en todo el sitio): se avisa y se pide
            # subir en tandas.
            archivos = sorted(request.FILES.getlist('imagenes'), key=lambda f: f.name)
            seccion = request.POST.get('seccion') or ''
            categoria = request.POST.get('categoria_galeria') or ''
            posicion = request.POST.get('posicion_vertical') or PosicionLanding.CENTER
            mostrar_en_galeria = request.POST.get('mostrar_en_galeria') == '1'
        except TooManyFilesSent:
            messages.error(
                request,
                f"Enviaste más de {limite} archivos de una vez. Súbelos en "
                f"tandas de máximo {limite}."
            )
            return redirect('.')

        if not archivos:
            messages.error(request, "No seleccionaste ninguna imagen.")
            return redirect('.')
        if seccion not in dict(ImagenLanding.SECCION_CHOICES):
            messages.error(request, "Elige una sección válida.")
            return redirect('.')

        # El orden continúa desde el máximo de la sección: el orden en que se
        # nombran los archivos es el orden en que salen en la página.
        orden = ImagenLanding.objects.filter(seccion=seccion).aggregate(
            db_models.Max('orden')
        )['orden__max'] or 0

        creadas = 0
        invalidos = []
        errores = 0
        for archivo in archivos:
            datos = {
                'seccion': seccion,
                'categoria_galeria': categoria,
                'posicion_vertical': posicion,
                'mostrar_en_galeria': mostrar_en_galeria,
                # El alt_text lo escribe una persona: autogenerarlo desde el
                # nombre del archivo no describe nada y ensucia el SEO.
                'titulo': Path(archivo.name).stem[:120],
                'orden': orden + 1,
            }
            form = CargaMasivaImagenLandingForm(datos, {'imagen': archivo})
            if not form.is_valid():
                invalidos.append(archivo.name)
                continue
            try:
                form.save()
            except Exception:
                errores += 1
                logger.exception("Error subiendo la imagen %s en la carga masiva", archivo.name)
                continue
            orden += 1
            creadas += 1

        if creadas:
            messages.success(
                request,
                f"{creadas} imagen(es) creada(s) en «{dict(ImagenLanding.SECCION_CHOICES)[seccion]}». "
                "Les falta el texto alternativo: complétalo en cada una para accesibilidad y SEO."
            )
        if invalidos:
            resumen = ", ".join(invalidos[:5])
            extra = f" (+{len(invalidos) - 5} más)" if len(invalidos) > 5 else ""
            messages.warning(
                request,
                f"{len(invalidos)} archivo(s) descartado(s) por no ser imágenes válidas: {resumen}{extra}. "
                "Los .heic de iPhone hay que convertirlos a JPG antes de subirlos."
            )
        if errores:
            messages.error(request, f"{errores} archivo(s) fallaron al subir por un error técnico.")
        return redirect('..')

    @admin.display(description="Vista previa")
    def preview_mini(self, obj):
        if obj.imagen:
            return format_html('<img src="{}" class="qkt-thumb qkt-thumb--ancha" alt="">', obj.imagen.url)
        return mark_safe('<span class="qkt-thumb qkt-thumb--ancha" aria-hidden="true"></span>')

    @admin.display(description="Vista previa")
    def preview_grande(self, obj):
        if obj.imagen:
            pos = posicion(obj)
            recorte = ('<div style="width:{}px;height:{}px;border-radius:6px;overflow:hidden;'
                       'background:url({}) no-repeat;background-size:cover;background-position:{};"></div>')
            return format_html(
                '<div style="display:flex;gap:12px;align-items:flex-end;">' + recorte + recorte + '</div>'
                '<p style="margin-top:4px;font-size:11px;color:#666;">Recorte horizontal (landing) y vertical '
                '(portada del catálogo), centrados en la zona con más detalle de la foto. Enfoque: {}{}</p>',
                400, 200, obj.imagen.url, pos, 140, 198, obj.imagen.url, pos,
                obj.enfoque or 'se calcula al guardar',
                '' if obj.posicion_vertical == 'center' else f' (vertical fijo: {obj.get_posicion_vertical_display()})',
            )
        return "Sin imagen"


@admin.register(TestimonioLanding)
class TestimonioLandingAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'evento', 'estrellas_display', 'texto_corto', 'activo')
    list_filter = ('activo', ('estrellas', con_titulo('Estrellas')))
    list_editable = ('activo',)

    @admin.display(description="Estrellas")
    def estrellas_display(self, obj):
        return format_html('<span class="qkt-estrellas" aria-label="{} de 5">{}</span>',
                           obj.estrellas, '★' * obj.estrellas + '☆' * (5 - obj.estrellas))

    @admin.display(description="Testimonio")
    def texto_corto(self, obj):
        return obj.texto[:80] + '…' if len(obj.texto) > 80 else obj.texto


@admin.register(EspacioLanding)
class EspacioLandingAdmin(DesactivarSinArchivoMixin, admin.ModelAdmin):
    list_display = ('preview_mini', 'nombre', 'capacidad', 'orden', 'activo')
    list_editable = ('orden', 'activo')
    list_display_links = ('preview_mini', 'nombre')
    actions = ['desactivar_sin_archivo']
    fieldsets = (
        (None, {'fields': ('nombre', 'imagen', 'posicion_vertical', 'capacidad', 'descripcion')}),
        ('Opciones', {'fields': ('orden', 'activo')}),
    )

    @admin.display(description="Vista previa")
    def preview_mini(self, obj):
        if obj.imagen:
            return format_html('<img src="{}" class="qkt-thumb qkt-thumb--ancha" alt="">', obj.imagen.url)
        return mark_safe('<span class="qkt-thumb qkt-thumb--ancha" aria-hidden="true"></span>')


@admin.register(PreguntaFrecuente)
class PreguntaFrecuenteAdmin(admin.ModelAdmin):
    list_display = ('pregunta', 'respuesta_corta', 'orden', 'activo')
    # Los borradores que sugiere el resumen semanal de Kooxi nacen inactivos.
    list_filter = ('activo',)
    list_editable = ('orden', 'activo')

    @admin.display(description="Respuesta")
    def respuesta_corta(self, obj):
        return obj.respuesta[:100] + '…' if len(obj.respuesta) > 100 else obj.respuesta


# ==========================================
# DESCUENTOS
# ==========================================
@admin.register(TipoEvento)
class TipoEventoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'orden', 'activo')
    list_editable = ('orden', 'activo')
    ordering = ('orden', 'nombre')


@admin.register(GuiaTipoServicio)
class GuiaTipoServicioAdmin(admin.ModelAdmin):
    """Sube/reemplaza el PDF que se manda automáticamente antes del evento
    (comunicacion.enviar_guias, Issue #234). Solo 3 filas posibles (una por
    tipo_servicio con guía), no hace falta ninguna pantalla más elaborada."""
    list_display = ('tipo_servicio', 'archivo_pdf', 'actualizado_en')


@admin.register(Temporada)
class TemporadaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'anio', 'fecha_inicio', 'fecha_fin', 'activo')
    list_filter = ('anio', 'activo')
    search_fields = ('nombre',)
    ordering = ('-anio', 'fecha_inicio')

    def save_model(self, request, obj, form, change):
        obj.full_clean()
        super().save_model(request, obj, form, change)


@admin.register(Descuento)
class DescuentoAdmin(admin.ModelAdmin):
    list_display = (
        'nombre', 'tipo_valor_badge', 'valor_display', 'modo_badge',
        'cortesia_badge', 'activo', 'vigencia', 'acumulable', 'prioridad', 'usos_display',
    )
    list_filter = ('activo', ('modo', con_titulo('Modo')), ('es_cortesia', con_titulo('Cortesía')), 'temporada', ('acumulable', con_titulo('Acumulable')),
                   ('tipo_valor', con_titulo('Tipo')))
    search_fields = ('nombre', 'descripcion')
    filter_horizontal = ('tipos_evento',)
    autocomplete_fields = ('productos',)
    readonly_fields = ('usos', 'created_by', 'created_at', 'updated_by', 'updated_at')
    fieldsets = (
        (None, {'fields': ('nombre', 'descripcion', 'activo', 'es_cortesia')}),
        ('Valor', {'fields': ('tipo_valor', 'valor')}),
        ('Aplicación', {'fields': ('modo', 'acumulable', 'prioridad', 'max_usos', 'usos')}),
        ('Condiciones (opcionales, se evalúan con AND)', {
            'fields': ('monto_minimo', 'fecha_inicio', 'fecha_fin', 'temporada',
                       'tipos_evento', 'tipos_servicio', 'productos'),
            'description': 'Deja en blanco lo que no aplique. tipos_servicio: lista JSON con '
                           'EVENTO, PASADIA, HOSPEDAJE y/o ARRENDAMIENTO. productos: acota el '
                           'descuento a esos conceptos (un paquete cuenta como un concepto; '
                           'sus componentes internos no).',
        }),
        ('Auditoría', {'fields': ('created_by', 'created_at', 'updated_by', 'updated_at'), 'classes': ('collapse',)}),
    )

    class Media:
        css = MEDIA_CONFIG['css']
        js = MEDIA_CONFIG['js']

    @admin.display(description='Tipo', ordering='tipo_valor')
    def tipo_valor_badge(self, obj):
        return ui.badge(obj.get_tipo_valor_display(), ui.NEUTRO, categoria=True)

    @admin.display(description='Modo', ordering='modo')
    def modo_badge(self, obj):
        return ui.badge(obj.get_modo_display(), ui.INFO if obj.modo == 'AUTOMATICO' else ui.NEUTRO, categoria=True)

    @admin.display(description='Cortesía', ordering='es_cortesia')
    def cortesia_badge(self, obj):
        return ui.badge('Cortesía', ui.INFO) if obj.es_cortesia else ui.vacio()

    @admin.display(description='Valor', ordering='valor')
    def valor_display(self, obj):
        if obj.tipo_valor == 'PORCENTAJE':
            return format_html('<span class="qkt-num">{}%</span>', obj.valor)
        return ui.monto(obj.valor)

    @admin.display(description='Vigencia')
    def vigencia(self, obj):
        if obj.temporada:
            return f"Temporada: {obj.temporada.nombre}"
        if obj.fecha_inicio or obj.fecha_fin:
            ini = date_format(obj.fecha_inicio, 'd M Y') if obj.fecha_inicio else '—'
            fin = date_format(obj.fecha_fin, 'd M Y') if obj.fecha_fin else '—'
            return f"{ini} → {fin}"
        return "Sin restricción"

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(usos_confirmados=Count(
            'aplicaciones', filter=Q(
                aplicaciones__activo=True,
                aplicaciones__cotizacion__estado__in=Descuento.ESTADOS_QUE_CUENTAN_USO,
            ),
        ))

    def usos_display(self, obj):
        usos = obj.usos_confirmados
        return f"{usos}/{obj.max_usos}" if obj.max_usos is not None else f"{usos} (∞)"
    usos_display.short_description = 'Usos (ventas confirmadas)'

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        obj.full_clean()
        super().save_model(request, obj, form, change)


@admin.register(DescuentoAplicado)
class DescuentoAplicadoAdmin(admin.ModelAdmin):
    """Auditoría inmutable: solo lectura, sin borrado."""
    list_display = (
        'fecha_aplicacion', 'cotizacion', 'descuento', 'es_cortesia_display', 'monto_display',
        'porcentaje_equivalente', 'modo_aplicacion', 'aplicado_por', 'activo',
    )
    list_filter = (filtro_periodo('fecha_aplicacion', 'Fecha'), 'descuento', ('modo_aplicacion', con_titulo('Modo')),
                   ('descuento__es_cortesia', con_titulo('Cortesía')), 'activo')
    search_fields = ('cotizacion__id', 'cotizacion__nombre_evento', 'descuento__nombre')
    date_hierarchy = 'fecha_aplicacion'
    readonly_fields = (
        'cotizacion', 'descuento', 'monto_aplicado', 'porcentaje_equivalente',
        'modo_aplicacion', 'aplicado_por', 'fecha_aplicacion', 'activo', 'notas',
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion', 'descuento', 'aplicado_por')

    @admin.display(description='Monto', ordering='monto_aplicado')
    def monto_display(self, obj):
        return ui.monto(obj.monto_aplicado)

    @admin.display(description='Cortesía', ordering='descuento__es_cortesia')
    def es_cortesia_display(self, obj):
        return ui.badge('Cortesía', ui.INFO) if obj.descuento.es_cortesia else ui.vacio()

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OpenpayTransaccion)
class OpenpayTransaccionAdmin(admin.ModelAdmin):
    list_display = ('openpay_id', 'metodo', 'event_type', 'estado_openpay', 'monto_display', 'cotizacion', 'autorizacion',
                    'pago', 'procesado', 'fecha_display')
    list_filter = ('procesado', ('metodo', con_titulo('Método')), ('event_type', con_titulo('Evento')),
                   filtro_periodo('created_at', 'Fecha'))
    search_fields = ('openpay_id', 'referencia_pago', 'autorizacion', 'cotizacion__nombre_evento')
    readonly_fields = ('openpay_id', 'event_type', 'metodo', 'estado_openpay', 'monto', 'cotizacion', 'autorizacion', 'pago', 'referencia_pago', 'payload_crudo', 'procesado', 'error_detalle', 'created_at')
    actions = ['borrar_transacciones_de_prueba']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('cotizacion', 'pago')

    @admin.display(description='Monto', ordering='monto')
    def monto_display(self, obj):
        return ui.monto(obj.monto)

    @admin.display(description='Fecha', ordering='created_at')
    def fecha_display(self, obj):
        return date_format(timezone.localtime(obj.created_at), 'd M Y H:i') if obj.created_at else ui.vacio()

    def has_add_permission(self, request):
        return False  # solo se crean desde el webhook, nunca manual

    @confirmar_accion_destructiva(
        "¿Borrar las transacciones de prueba seleccionadas junto con su Pago "
        "y sus pólizas contables? La cotización queda intacta, pero esto no "
        "se puede deshacer."
    )
    def borrar_transacciones_de_prueba(self, request, queryset):
        """
        Borra las transacciones seleccionadas junto con su Pago y las pólizas
        contables que generaron (pago + comisión). Deja la Cotizacion intacta
        con su saldo pendiente restaurado. Se niega si OPENPAY_PAGOS_MODO ya es
        'production' (ver comercial.services_openpay.borrar_transacciones_openpay_prueba).
        """
        from .services_openpay import borrar_transacciones_openpay_prueba
        try:
            n_transacciones, n_pagos = borrar_transacciones_openpay_prueba(queryset)
        except ValueError as e:
            self.message_user(request, str(e), level=messages.ERROR)
            return
        self.message_user(
            request,
            f"Borradas {n_transacciones} transacciones y {n_pagos} pagos (con sus pólizas). "
            f"Las cotizaciones quedaron intactas con su saldo pendiente restaurado.",
            level=messages.SUCCESS,
        )
    borrar_transacciones_de_prueba.short_description = "Borrar transacción de prueba (y su Pago/póliza)"


@admin.register(Contracargo)
class ContracargoAdmin(admin.ModelAdmin):
    """
    Solo lectura salvo evidencia/notas: nace del webhook de Openpay
    (`services_openpay.py::procesar_webhook_contracargo`), capturarlo a mano
    rompería la idempotencia por la que se genera.
    """
    list_display = (
        'openpay_id', 'estado_badge', 'cotizacion', 'monto_display',
        'fecha_limite_evidencia', 'evidencia_enviada',
        'requiere_vinculacion_manual', 'fecha_recibido',
    )
    list_filter = ('estado', ('evidencia_enviada', con_titulo('Evidencia enviada')),
                   ('requiere_vinculacion_manual', con_titulo('Vinculación manual')),
                   filtro_periodo('fecha_recibido', 'Recibido'))
    search_fields = ('openpay_id', 'cotizacion__nombre_evento', 'cotizacion__cliente__nombre', 'motivo')
    readonly_fields = (
        'openpay_id', 'event_type', 'estado', 'transaccion_openpay', 'cotizacion',
        'pago_reversion', 'pago_reactivacion', 'monto', 'motivo', 'fecha_recibido',
        'fecha_limite_evidencia', 'fecha_resolucion', 'requiere_vinculacion_manual',
        'evidencia_pdf', 'evidencia_enviada_por', 'fecha_evidencia_enviada',
        'payload_crudo', 'created_at', 'updated_at',
    )
    fields = readonly_fields + ('evidencia_enviada', 'notas')
    actions = ['enviar_evidencia_openpay']

    def has_add_permission(self, request):
        return False  # solo se crean desde el webhook, nunca manual

    @confirmar_accion_destructiva(
        "¿Enviar la evidencia armada a soporte@openpay.mx? Es un correo real "
        "hacia Openpay para disputar el contracargo — no se puede deshacer, "
        "y un contracargo ya marcado como enviado no se reenvía.",
        # Doble confirmación (pedido explícito del propietario): además de esta
        # página, un popup del navegador vuelve a preguntar antes del envío real
        # — plantilla propia, no la compartida, para no afectar el resto de las
        # acciones que usan confirmar_accion_destructiva.
        template_name='admin/confirmar_envio_evidencia_contracargo.html',
    )
    def enviar_evidencia_openpay(self, request, queryset):
        from .services_evidencia_contracargo import enviar_evidencia_a_openpay
        ok, errores = 0, []
        for contracargo in queryset:
            enviado, mensaje = enviar_evidencia_a_openpay(contracargo, usuario=request.user)
            if enviado:
                ok += 1
            else:
                errores.append(f"Contracargo {contracargo.openpay_id}: {mensaje}")
        if ok:
            self.message_user(request, f"Evidencia enviada a Openpay para {ok} contracargo(s).", messages.SUCCESS)
        for err in errores:
            self.message_user(request, err, messages.ERROR)
    enviar_evidencia_openpay.short_description = "Enviar evidencia a Openpay (soporte@openpay.mx)"

    @admin.display(description='Monto', ordering='monto')
    def monto_display(self, obj):
        return ui.monto(obj.monto)

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        tonos = {'EN_DISPUTA': ui.ALERTA, 'GANADO': ui.EXITO, 'PERDIDO': ui.ERROR}
        return ui.badge_por_valor(obj.estado, tonos, obj.get_estado_display())


@admin.register(SolicitudCancelacion)
class SolicitudCancelacionAdmin(admin.ModelAdmin):
    """Bitácora de solo lectura de cambios y cancelaciones (Fase 2c). Nace del
    portal o de Kooxi; la decisión normal es el botón de WhatsApp de Dirección.
    Las acciones son el respaldo cuando la ventana de 24 h estaba cerrada o el
    botón venció, y solo las ve el superusuario."""
    list_display = ('folio_cotizacion', 'tipo_badge', 'estado_badge', 'canal', 'reembolso_display', 'created_at')
    list_filter = ('estado', 'tipo', 'canal', filtro_periodo('created_at', 'Creada'))
    search_fields = ('cotizacion__nombre_evento', 'cotizacion__cliente__nombre')
    readonly_fields = [f.name for f in SolicitudCancelacion._meta.fields
                       if f.name not in ('id',) and not f.name.startswith(('codigo_', 'token_'))]
    fields = readonly_fields
    actions = ['aprobar', 'rechazar', 'reintentar']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='Cotización', ordering='cotizacion')
    def folio_cotizacion(self, obj):
        return f'COT-{obj.cotizacion_id:03d}'

    @admin.display(description='Tipo', ordering='tipo')
    def tipo_badge(self, obj):
        return ui.badge(obj.get_tipo_display(), ui.INFO, categoria=True)

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        tonos = {'ANALISIS': ui.ALERTA, 'EJECUTADA': ui.EXITO, 'RECHAZADA': ui.NEUTRO, 'ERROR': ui.ERROR,
                 'CONTRAOFERTA': ui.INFO, 'VERIFICANDO': ui.NEUTRO, 'VENCIDA': ui.NEUTRO}
        return ui.badge_por_valor(obj.estado, tonos, obj.get_estado_display())

    @admin.display(description='Reembolso', ordering='monto_reembolso')
    def reembolso_display(self, obj):
        return ui.monto(obj.monto_reembolso) if obj.tipo == 'CANCELACION' else ui.vacio(numerico=True)

    def _decidir(self, request, queryset, accion):
        from .services_cancelacion import decidir
        if not request.user.is_superuser:
            self.message_user(request, 'Solo Dirección (superusuario) puede resolver solicitudes.', messages.ERROR)
            return
        for s in queryset.filter(estado='ANALISIS'):
            resultado = decidir(s.pk, accion, quien=f'Admin {request.user.get_username()}', usuario=request.user)
            self.message_user(request, resultado.texto, messages.INFO)

    @confirmar_accion_destructiva(
        "¿Aprobar las solicitudes seleccionadas? Cancela la reservación y reembolsa a la tarjeta de origen "
        "en Openpay: mueve dinero de verdad.")
    def aprobar(self, request, queryset):
        self._decidir(request, queryset, 'ok')
    aprobar.short_description = 'Aprobar (cancela y reembolsa al medio de origen)'

    @confirmar_accion_destructiva("¿Rechazar las solicitudes seleccionadas? Se avisa al cliente.")
    def rechazar(self, request, queryset):
        self._decidir(request, queryset, 'no')
    rechazar.short_description = 'Rechazar'

    @confirmar_accion_destructiva(
        "¿Reintentar la ejecución? Solo continúa lo que falta; si Openpay pudo haber devuelto el dinero sin "
        "registrarlo, no lo repite hasta que lo verifiques.")
    def reintentar(self, request, queryset):
        from .services_cancelacion import ejecutar
        if not request.user.is_superuser:
            self.message_user(request, 'Solo Dirección (superusuario) puede reintentar.', messages.ERROR)
            return
        for s in queryset.filter(estado__in=('APROBADA', 'ERROR', 'EJECUTANDO')):
            self.message_user(request, ejecutar(s.pk, usuario=request.user).texto, messages.INFO)
    reintentar.short_description = 'Reintentar ejecución'


# Los 3 submódulos de Productos por línea de negocio (Eventos/Pasadía/
# Hospedaje) heredan de `ProductoAdmin` ya completo, así que se registran
# hasta el final (Django solo autodescubre `admin.py`, así que se importan
# aquí para que se registren).
from . import admin_lineas_negocio  # noqa: E402, F401
from .admin_pedidos import panel_pedidos, panel_utilidad  # noqa: E402
