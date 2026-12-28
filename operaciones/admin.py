from datetime import timedelta

from django.contrib import admin, messages
from django.db import models as db_models
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from comercial.widgets import TimeSlotWidget
from core_erp import admin_ui as ui
from core_erp.admin_filtros import con_titulo, filtro_periodo

from .forms import PlantillaChecklistForm
from .models import EjecucionCron, ItemChecklist, PlantillaChecklist, PuntoTarea, TareaProgramada
from .services_supervision import TONOS, ahora_local


class ItemChecklistInline(admin.TabularInline):
    model = ItemChecklist
    extra = 1
    fields = ['orden', 'texto']
    ordering = ['orden']


@admin.register(PlantillaChecklist)
class PlantillaChecklistAdmin(admin.ModelAdmin):
    form = PlantillaChecklistForm
    list_display = ['nombre', 'cuando', 'area', 'responsable_badge', 'proxima', 'activa']
    list_filter = ['tipo', 'area', ('responsable_default', con_titulo('Responsable')), 'activa', ('cadencia', con_titulo('Cada cuánto'))]
    search_fields = ['nombre', 'encabezado']
    columnas_texto = ['nombre', 'cuando']
    inlines = [ItemChecklistInline]
    actions = ['duplicar']
    readonly_fields = ['proximas_fechas']
    # Mismo widget que usa Cotizacion para hora_inicio/hora_fin — un
    # dropdown buscable con franjas de 15 min, en vez del popover nativo de
    # Django ("Elija una hora", 5 atajos fijos).
    formfield_overrides = {
        db_models.TimeField: {'widget': TimeSlotWidget},
    }
    # En una sola página y no en pestañas: `operaciones_plantilla.js` deja a la vista solo lo que pide el tipo.
    fieldsets = [
        ('Qué se hace', {'fields': ['nombre', 'tipo', 'area', 'responsable_default', 'encabezado', 'pide_foto', 'activa']}),
        ('Cuándo se hace', {'fields': ['cadencia', 'dias_semana', 'dia_mes', 'fecha_inicio', 'dias_desplazamiento',
                                       'duracion_estimada_horas', 'hora_limite_default', 'proximas_fechas']}),
    ]

    class Media:
        css = {'all': ('css/admin_fix.css',)}
        js = ('js/tabs_fix.js', 'js/operaciones_plantilla.js')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('responsable_default')

    @admin.display(description='Cuándo', ordering='cadencia')
    def cuando(self, obj):
        if obj.es_turnover():
            return f'{obj.get_tipo_display().split(" — ")[-1]}: {obj.describir().lower()}'
        return obj.describir()

    @admin.display(description='Responsable', ordering='responsable_default__nombre')
    def responsable_badge(self, obj):
        empleado = obj.responsable_default
        if empleado is None:
            return ui.badge('Sin responsable', ui.ERROR)
        return empleado.nombre if empleado.activo else ui.badge(f'{empleado.nombre} ya no trabaja aquí', ui.ERROR)

    def _fechas(self, obj, cuantas):
        hoy = timezone.localdate()
        desde = max(hoy, obj.fecha_inicio or hoy)
        # Una anual cae a lo más un año después de empezar.
        return obj.fechas(desde, desde + timedelta(days=370))[:cuantas]

    @admin.display(description='Próxima')
    def proxima(self, obj):
        if obj.es_turnover():
            return ui.vacio()
        fechas = self._fechas(obj, 1) if obj.activa else []
        if fechas:
            return fechas[0].strftime('%d/%m/%Y')
        return ui.badge('Sin programar', ui.ALERTA) if obj.activa else ui.vacio()

    @admin.display(description='Próximas fechas')
    def proximas_fechas(self, obj):
        if obj is None or obj.pk is None:
            return 'Guarda para verlas.'
        if obj.es_turnover():
            return 'Sale sola con cada servicio confirmado.'
        fechas = self._fechas(obj, 5)
        return ', '.join(f.strftime('%d/%m/%Y') for f in fechas) or 'Sin programar: elige cada cuánto y el día.'

    @admin.action(description='Duplicar (para otra persona u otro servicio)')
    def duplicar(self, request, queryset):
        if not self.has_add_permission(request):
            self.message_user(request, 'No tienes permiso para crear plantillas.', messages.ERROR)
            return
        with transaction.atomic():
            for original in queryset:
                items = list(original.items.all())
                original.pk = None
                original._state.adding = True
                original.nombre, original.activa = f'{original.nombre} (copia)'[:150], False
                original.save()
                ItemChecklist.objects.bulk_create(
                    [ItemChecklist(plantilla=original, orden=i.orden, texto=i.texto) for i in items])
        self.message_user(request, 'Copia lista e inactiva: cambia lo que haga falta y actívala.', messages.SUCCESS)


class PuntoTareaInline(admin.TabularInline):
    model = PuntoTarea
    fields = readonly_fields = ['orden', 'texto', 'resultado']
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(TareaProgramada)
class TareaProgramadaAdmin(admin.ModelAdmin):
    """Historial de lo asignado. Se trabaja en el tablero (`views_tablero`): aquí solo se consulta."""
    list_display = ['fecha', 'titulo_columna', 'responsable', 'hora_limite', 'situacion_badge', 'operativo_badge',
                    'terminada', 'acciones']
    list_filter = [filtro_periodo('fecha', 'Periodo'), 'responsable', ('revision', con_titulo('Revisión')),
                   'area', ('estado_operativo', con_titulo('Lista enviada')), ('plantilla__tipo', con_titulo('Tipo')),
                   ('requiere_tiempo_extra', con_titulo('Tiempo extra'))]
    search_fields = ['titulo_propio', 'plantilla__nombre', 'responsable__nombre']
    columnas_texto = ['titulo_columna']
    date_hierarchy = 'fecha'
    inlines = [PuntoTareaInline]
    fields = readonly_fields = [
        'titulo_propio', 'plantilla', 'area', 'cotizacion', 'responsable', 'fecha', 'hora_entrada', 'hora_limite',
        'requiere_tiempo_extra', 'pide_foto', 'estado_aviso_horario', 'estado_operativo', 'estado_resumen_propietario',
        'recordatorio_en', 'completada_en', 'completada_por_telefono', 'completada_por', 'revision', 'revisada_por',
        'revisada_en', 'nota_revision', 'correcciones', 'cancelada_en', 'cancelada_por', 'motivo_cancelacion',
        'created_by', 'created_at',
    ]

    TONOS_ENVIO = {'NO_APLICA': ui.NEUTRO, 'PENDIENTE': ui.ALERTA, 'ENVIADO': ui.EXITO, 'FALLIDO': ui.ERROR}

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('plantilla', 'responsable', 'cotizacion')

    @admin.display(description='Actividad', ordering='plantilla__nombre')
    def titulo_columna(self, obj):
        return obj.titulo

    @admin.display(description='Situación')
    def situacion_badge(self, obj):
        situacion = obj.situacion(ahora_local())
        return ui.badge(obj.SITUACIONES[situacion], TONOS[situacion])

    @admin.display(description='Lista', ordering='estado_operativo')
    def operativo_badge(self, obj):
        return ui.badge_por_valor(obj.estado_operativo, self.TONOS_ENVIO, obj.get_estado_operativo_display())

    @admin.display(description='Terminó', ordering='completada_en')
    def terminada(self, obj):
        if not obj.completada_en:
            return ui.vacio()
        hora = timezone.localtime(obj.completada_en).strftime('%d/%m %H:%M')
        return hora if obj.a_tiempo else format_html('{} {}', hora, ui.badge('Tarde', ui.ALERTA))

    @admin.display(description='')
    def acciones(self, obj):
        return ui.acciones(ui.boton_icono(reverse('operaciones:actividad', args=[obj.pk]), 'eye', 'Ver y revisar'))

    def has_add_permission(self, request):
        # Nacen de las plantillas o de «Nueva actividad» en el tablero.
        return False

    def has_change_permission(self, request, obj=None):
        # `change` es el permiso para revisar en el tablero; esta ficha no se edita.
        return False


@admin.register(EjecucionCron)
class EjecucionCronAdmin(admin.ModelAdmin):
    """Bitácora del programador único (Issue #423): solo lectura, sin alta,
    cambio ni borrado."""
    list_display = ['tarea', 'ranura', 'estado_badge', 'duracion_legible', 'inicio']
    list_filter = ['tarea', 'estado']
    search_fields = ['tarea']
    date_hierarchy = 'programada_para'
    fields = ['tarea', 'programada_para', 'inicio', 'fin', 'estado', 'error', 'salida']
    readonly_fields = fields

    TONOS = {'EXITO': ui.EXITO, 'ERROR': ui.ERROR, 'EN_CURSO': ui.INFO}

    @admin.display(description='Ranura', ordering='programada_para')
    def ranura(self, obj):
        return timezone.localtime(obj.programada_para).strftime('%d/%m/%Y %H:%M')

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        return ui.badge_por_valor(obj.estado, self.TONOS, obj.get_estado_display())

    @admin.display(description='Duración')
    def duracion_legible(self, obj):
        if obj.duracion is None:
            return ui.vacio(numerico=True)
        segundos = int(obj.duracion.total_seconds())
        return f'{segundos // 60} min {segundos % 60} s' if segundos >= 60 else f'{segundos} s'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
