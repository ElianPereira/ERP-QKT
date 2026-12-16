"""Admin de «Arqueos» (arqueo de caja). La lógica vive en `contabilidad/services_caja.py`."""
from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from core_erp import admin_ui as ui
from core_erp.admin_filtros import filtro_periodo
from core_erp.admin_utils import confirmar_accion_destructiva

from .models import ArqueoCaja
from .services_caja import aplicar_arqueo, cancelar_arqueo


def _campo(denominacion):
    return 'den_' + denominacion.replace('.', '_')


class ArqueoCajaForm(forms.ModelForm):
    """Conteo por denominación opcional: si se llena, el efectivo contado es su suma."""

    class Meta:
        model = ArqueoCaja
        fields = ('fecha', 'contado', 'clasificacion', 'notas')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        guardado = (self.instance.desglose or {}) if self.instance else {}
        for den in ArqueoCaja.DENOMINACIONES:
            if _campo(den) in self.fields:
                self.fields[_campo(den)].initial = guardado.get(den)
        if 'contado' in self.fields:
            self.fields['contado'].required = False

    def clean(self):
        datos = super().clean()
        desglose = {den: datos.get(_campo(den)) for den in ArqueoCaja.DENOMINACIONES if datos.get(_campo(den))}
        if desglose:
            datos['contado'] = sum((Decimal(den) * n for den, n in desglose.items()), Decimal('0.00'))
        elif datos.get('contado') is None:
            raise ValidationError("Captura el efectivo contado o el desglose por billetes y monedas.")
        self.instance.desglose = {den: n for den, n in desglose.items()}
        return datos


for _den in ArqueoCaja.DENOMINACIONES:
    ArqueoCajaForm.base_fields[_campo(_den)] = ArqueoCajaForm.declared_fields[_campo(_den)] = forms.IntegerField(
        label=f"Piezas de ${_den}", required=False, min_value=0)


@admin.register(ArqueoCaja)
class ArqueoCajaAdmin(admin.ModelAdmin):
    form = ArqueoCajaForm
    list_display = ('fecha', 'contado_display', 'libros_display', 'diferencia_display', 'clasificacion', 'estado_badge',
                    'created_by')
    list_filter = (filtro_periodo('fecha', 'Fecha'), 'estado', 'clasificacion')
    date_hierarchy = 'fecha'
    actions = ['aplicar', 'cancelar']
    readonly_fields = ('saldo_libros', 'por_entregar', 'diferencia', 'estado', 'poliza', 'created_by', 'created_at', 'aplicado_por',
                       'aplicado_en', 'cancelado_por', 'cancelado_en', 'motivo_cancelacion')

    def get_fieldsets(self, request, obj=None):
        conteo = ['fecha', 'contado']
        if obj is None or obj.estado == 'BORRADOR':
            conteo += [_campo(d) for d in ArqueoCaja.DENOMINACIONES]
        return (
            ('Conteo', {
                'fields': conteo,
                'description': "Cuenta todo el efectivo de la caja. Puedes capturar solo el total o las piezas de "
                               "cada billete y moneda (entonces el total se calcula solo). El primer arqueo fija el "
                               "saldo real de Caja.",
            }),
            ('Resultado', {
                'fields': ('saldo_libros', 'por_entregar', 'diferencia', 'clasificacion', 'notas'),
                'description': "Libros = efectivo que según el ERP debería haber a esa fecha; lo que la vendedora "
                               "aún no entrega cuenta como si estuviera en la caja. Si no cuadra, elige qué fue y "
                               "aplícalo (solo entonces se asienta la póliza). Se recalcula al guardar.",
            }),
            ('Auditoría', {'fields': ('estado', 'poliza', 'created_by', 'created_at', 'aplicado_por', 'aplicado_en',
                                      'cancelado_por', 'cancelado_en', 'motivo_cancelacion')}),
        )

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.estado != 'BORRADOR':
            return self.readonly_fields + ('fecha', 'contado', 'clasificacion', 'notas')
        return self.readonly_fields

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        acciones = super().get_actions(request)
        if not request.user.is_superuser:
            acciones.pop('aplicar', None)
            acciones.pop('cancelar', None)
        return acciones

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
        if obj.diferencia:
            que = "Falta" if obj.diferencia < 0 else "Sobra"
            messages.info(request, f"{que} ${abs(obj.diferencia):,.2f} contra libros (${obj.saldo_libros:,.2f}). "
                                   "Dirección lo revisa y lo aplica.")

    @admin.display(description='Contado', ordering='contado')
    def contado_display(self, obj):
        return ui.monto(obj.contado)

    @admin.display(description='Libros', ordering='saldo_libros')
    def libros_display(self, obj):
        return ui.monto(obj.saldo_libros)

    @admin.display(description='Diferencia', ordering='diferencia')
    def diferencia_display(self, obj):
        if not obj.diferencia:
            return ui.badge('Cuadra', ui.EXITO)
        tono = ui.ERROR if obj.diferencia < 0 else ui.ALERTA
        return ui.badge(f"{'−' if obj.diferencia < 0 else '+'}${abs(obj.diferencia):,.2f}", tono)

    @admin.display(description='Estado', ordering='estado')
    def estado_badge(self, obj):
        return ui.badge_por_valor(obj.estado, {'BORRADOR': ui.ALERTA, 'APLICADO': ui.EXITO, 'CANCELADO': ui.NEUTRO},
                                  obj.get_estado_display())

    @admin.action(description="Aplicar arqueo (solo Dirección)")
    @confirmar_accion_destructiva(
        "Se recalcula el saldo de libros y, si hay diferencia, se asienta la póliza de ajuste contra Caja con la "
        "clasificación elegida. Tras aplicarlo, Caja a esa fecha queda en lo contado."
    )
    def aplicar(self, request, queryset):
        if not request.user.is_superuser:
            raise PermissionDenied
        for arqueo in queryset.order_by('fecha', 'id'):
            try:
                aplicar_arqueo(arqueo, request.user)
                self.message_user(request, f"{arqueo}: aplicado.", messages.SUCCESS)
            except ValidationError as e:
                self.message_user(request, f"{arqueo}: {' '.join(e.messages)}", messages.ERROR)

    @admin.action(description="Cancelar arqueo (solo Dirección)")
    @confirmar_accion_destructiva(
        "El arqueo queda cancelado y su póliza de ajuste también (no se borra).",
        template_name='admin/contabilidad/arqueocaja/confirmar_cancelar.html',
    )
    def cancelar(self, request, queryset):
        if not request.user.is_superuser:
            raise PermissionDenied
        for arqueo in queryset.order_by('-fecha', '-id'):
            try:
                cancelar_arqueo(arqueo, request.user, request.POST.get('motivo'))
                self.message_user(request, f"{arqueo}: cancelado.", messages.SUCCESS)
            except ValidationError as e:
                self.message_user(request, f"{arqueo}: {' '.join(e.messages)}", messages.ERROR)
