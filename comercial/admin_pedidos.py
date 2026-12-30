"""Admin «Pedidos»: lo que cada venta necesita de un proveedor (Issue #587, fase 3).

Dirección pide, pacta el costo y liga la factura; el grupo Encargado solo consulta
y no ve costos. La lógica vive en `services_pedidos`.
"""
from datetime import timedelta

from django import forms
from django.contrib import admin, messages
from django.db.models import BooleanField, Case, F, Q, Value, When
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html, format_html_join

from core_erp import admin_ui as ui
from core_erp.admin_utils import confirmar_accion_destructiva

from . import services_pedidos as svc
from . import services_proveedores_wa as kooxi
from .models import PedidoProveedor

TONOS = {'POR_PEDIR': ui.ALERTA, 'PEDIDO': ui.EXITO, 'CANCELADO': ui.NEUTRO}


def badge_estado(pedido):
    if pedido.desactualizado:
        return ui.badge('Avisar cambio', ui.ERROR)
    return ui.badge_por_valor(pedido.estado, TONOS, pedido.get_estado_display())


def _solicitudes(pedido):
    """Lo que Kooxi le ha escrito al proveedor de este pedido por esta venta, lo último primero."""
    proveedor = pedido.proveedor_actual
    if proveedor is None:
        return []
    return [s for s in pedido.cotizacion.solicitudes_proveedor.all()
            if s.proveedor_id == proveedor.pk and s.estado != 'SUSTITUIDA']


class CuandoFilter(admin.SimpleListFilter):
    title = 'Evento'
    parameter_name = 'cuando'

    def lookups(self, request, model_admin):
        return (('proximos', 'Por venir'), ('pasados', 'Ya pasaron'))

    def queryset(self, request, queryset):
        hoy = timezone.localdate()
        if self.value() == 'proximos':
            return queryset.filter(cotizacion__fecha_evento__gte=hoy)
        if self.value() == 'pasados':
            return queryset.filter(cotizacion__fecha_evento__lt=hoy)
        return queryset


class CompraConDatos(forms.ModelMultipleChoiceField):
    def label_from_instance(self, compra):
        fecha = date_format(compra.fecha_emision, 'j M Y') if compra.fecha_emision else 'Sin fecha'
        tipo = 'con factura' if compra.uuid else 'sin factura'
        return f'{fecha} · {compra.proveedor_display or "Sin proveedor"} · ${compra.total:,.2f} · {tipo}'


class PedidoForm(forms.ModelForm):
    ya_avise = forms.BooleanField(
        required=False, label='Ya le avisé el cambio al proveedor',
        help_text='Guarda la cantidad y la fecha nuevas como lo pedido.')
    compras = CompraConDatos(
        queryset=None, required=False, widget=forms.CheckboxSelectMultiple, label='Facturas o compras',
        help_text='Marca lo que te cobró por esta venta. Aparecen las de este proveedor, o del mismo importe, que '
                  'no son de otra venta. ¿No está? Dala de alta en Compras con este proveedor y regresa.')

    class Meta:
        model = PedidoProveedor
        fields = ('proveedor', 'costo_pactado', 'sin_factura', 'entrega_autorizada', 'estado', 'notas')
        widgets = {'notas': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        pedido = self.instance
        if 'compras' in self.fields:
            self.fields['compras'].queryset = svc.compras_candidatas(pedido)
            self.fields['compras'].initial = svc.compras_ligadas(pedido)
        if 'costo_pactado' in self.fields and pedido.costo_calculado() is not None:
            self.fields['costo_pactado'].widget.attrs['placeholder'] = f'{pedido.costo_calculado():.2f} según Costos'
        if 'proveedor' in self.fields:
            for permiso in ('can_change_related', 'can_delete_related', 'can_view_related'):
                setattr(self.fields['proveedor'].widget, permiso, False)
            if pedido.producto.proveedor_id:
                self.fields['proveedor'].empty_label = f'{pedido.producto.proveedor} (el de Costos)'

    def clean(self):
        datos = super().clean()
        if datos.get('estado') == 'PEDIDO' and not (datos.get('proveedor') or self.instance.producto.proveedor):
            self.add_error('proveedor', 'Elige a quién se lo pediste.')
        entrega = datos.get('entrega_autorizada')
        if entrega and 'entrega_autorizada' in self.changed_data:
            vispera = self.instance.cotizacion.fecha_evento - timedelta(days=1)
            if entrega != vispera:
                self.add_error('entrega_autorizada', f'Solo puede ser un día antes del evento: {vispera:%d/%m/%Y}.')
            elif not svc.vispera_libre(self.instance.cotizacion):
                self.add_error('entrega_autorizada', 'Ese día ya pasó, o hay un evento o un bloqueo.')
        return datos


@admin.register(PedidoProveedor)
class PedidoProveedorAdmin(admin.ModelAdmin):
    form = PedidoForm
    list_display = ('evento', 'que_se_pide', 'proveedor_col', 'costo_col', 'estado_col', 'acciones_col')
    list_display_links = ('evento', 'que_se_pide')
    list_filter = (CuandoFilter, 'estado', 'proveedor')
    search_fields = ('cotizacion__id', 'cotizacion__nombre_evento', 'cotizacion__cliente__nombre', 'producto__nombre',
                     'proveedor__nombre', 'producto__proveedor__nombre')
    search_help_text = 'Folio, cliente, producto o proveedor'
    columnas_texto = ('evento', 'que_se_pide', 'proveedor_col')
    actions = ['marcar_pedidos', 'cancelar_pedidos']
    list_select_related = ('cotizacion', 'producto__proveedor', 'proveedor')
    readonly_fields = ('resumen', 'mensaje', 'se_pidio', 'con_kooxi')

    def has_add_permission(self, request):
        return False  # Nacen al confirmarse la venta.

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(pasado=Case(
            When(Q(cotizacion__fecha_evento__lt=timezone.localdate()), then=Value(True)),
            default=Value(False), output_field=BooleanField())).prefetch_related('compras', 'cotizacion__solicitudes_proveedor')

    def get_ordering(self, request):
        return [F('pasado').asc(), 'cotizacion__fecha_evento', 'cotizacion_id', 'id']

    def get_list_display(self, request):
        columnas = super().get_list_display(request)
        ocultas = () if request.user.is_superuser else ('costo_col', 'acciones_col')
        return [c for c in columnas if c not in ocultas]

    def get_fieldsets(self, request, obj=None):
        if not request.user.is_superuser:
            return [('Pedido', {'fields': ('resumen', 'estado', 'se_pidio')})]
        cambio = ('ya_avise',) if obj and obj.desactualizado else ()
        factura = ('sin_factura',) if obj and obj.producto.costo_con_factura else ()
        historia = [('Kooxi con el proveedor', {'fields': ('con_kooxi',)})] if obj and _solicitudes(obj) else []
        return [
            ('Qué se necesita', {'fields': ('resumen',)}),
            ('Lo que acordaste', {'fields': ('proveedor', 'costo_pactado', *factura, 'entrega_autorizada', 'estado', *cambio, 'notas', 'se_pidio')}),
            *historia,
            ('Mensaje para el proveedor', {'fields': ('mensaje',)}),
            ('Lo que te cobró', {'fields': ('compras',)}),
        ]

    def get_form(self, request, obj=None, **kwargs):
        # Los dos campos propios del formulario no son del modelo que edita ModelForm.
        kwargs['fields'] = ('proveedor', 'costo_pactado', 'sin_factura', 'entrega_autorizada', 'estado', 'notas') if request.user.is_superuser else ()
        return super().get_form(request, obj, **kwargs)

    # ── Columnas ──
    @admin.display(description='Evento', ordering='cotizacion__fecha_evento')
    def evento(self, obj):
        cot = obj.cotizacion
        return format_html('{}<div class="qkt-sub">{} · {}</div>', date_format(cot.fecha_evento, 'D j M Y'),
                           svc.folio(cot), cot.nombre_evento)

    @admin.display(description='Qué se pide', ordering='producto__nombre')
    def que_se_pide(self, obj):
        return obj.describir()

    @admin.display(description='Proveedor')
    def proveedor_col(self, obj):
        return obj.proveedor_actual or ui.badge('Falta elegir', ui.ALERTA)

    @admin.display(description='Costo pactado')
    def costo_col(self, obj):
        costo = ui.badge('Falta', ui.ALERTA) if obj.costo_actual is None else ui.monto(obj.costo_actual)
        if obj.compras.all():
            return format_html('{}<div class="qkt-sub">{}</div>', costo, 'Con factura')
        return costo

    @admin.display(description='Estado', ordering='estado')
    def estado_col(self, obj):
        solicitudes = _solicitudes(obj)
        if obj.estado == 'CANCELADO' or not solicitudes:
            return badge_estado(obj)
        return format_html('{}<div class="qkt-sub">{}</div>', badge_estado(obj), kooxi.estado_corto(solicitudes[0]))

    @admin.display(description='')
    def acciones_col(self, obj):
        enlace = '' if obj.estado == 'CANCELADO' else svc.enlace_whatsapp(obj)
        if not enlace:
            return ui.acciones(ui.hueco_icono())
        return ui.acciones(ui.boton_icono(enlace, 'comment-dots', 'Escribirle al proveedor por WhatsApp',
                                          nueva_pestana=True))

    # ── Ficha ──
    @admin.display(description='Pedido')
    def resumen(self, obj):
        cot = obj.cotizacion
        texto = format_html(
            '<strong>{}</strong><br>{} · <a href="{}">{} {}</a> · evento de {} personas',
            obj.describir(), date_format(cot.fecha_evento, 'l j \\d\\e F \\d\\e Y') + svc.a_mas_tardar(obj.hora_limite),
            reverse('admin:comercial_cotizacion_change', args=[cot.pk]), svc.folio(cot), cot.nombre_evento,
            cot.num_personas)
        if obj.desactualizado:
            texto = format_html('{}<div class="qkt-aviso qkt-aviso--error">Cambió después de pedirlo: {}. Avísale al '
                                'proveedor.</div>', texto, svc.describir_cambio(obj))
        return texto

    @admin.display(description='Se pidió')
    def se_pidio(self, obj):
        if not obj.pedido_en:
            return ui.vacio()
        quien = f' · {obj.pedido_por.get_full_name() or obj.pedido_por.username}' if obj.pedido_por else ''
        return f"{date_format(timezone.localtime(obj.pedido_en), 'j M Y H:i')}{quien}"

    @admin.display(description='Qué han hablado')
    def con_kooxi(self, obj):
        tonos = {'ACEPTADA': ui.EXITO, 'RECHAZADA': ui.ERROR, 'OTRO_PRECIO': ui.ALERTA, 'SIN_RESPUESTA': ui.ALERTA,
                 'PROBLEMA': ui.ERROR, 'FALLIDA': ui.ERROR}
        def importe(s):
            if s.total is None:
                return ''
            pide = f', pide ${s.costo_propuesto:,.2f}' if s.estado == 'OTRO_PRECIO' else ''
            return format_html('<div class="qkt-sub">${}{}</div>', f'{s.total:,.2f}', pide)

        filas = format_html_join('', '<tr><td>{}<div class="qkt-sub">{}</div>{}</td>'
                                     '<td>{}<div class="qkt-sub">{}</div></td></tr>', (
            (s.get_clase_display(), date_format(timezone.localtime(s.enviada_en or s.created_at), 'j M Y H:i'), importe(s),
             ui.badge(s.get_estado_display(), tonos.get(s.estado, ui.INFO)), f'«{s.respuesta}»' if s.respuesta else '')
            for s in _solicitudes(obj)))
        return format_html('<table class="qkt-tabla qkt-tabla--angosta"><tbody>{}</tbody></table>', filas)

    @admin.display(description='Texto')
    def mensaje(self, obj):
        texto, enlace = svc.mensaje_proveedor(obj), svc.enlace_whatsapp(obj)
        abrir = ui.boton('Abrir en WhatsApp', enlace, 'primario', icono='comment-dots', nueva_pestana=True) if enlace else ''
        return format_html(
            '<div class="qkt-mensaje">{}</div><div class="qkt-botonera qkt-botonera--mensaje">{}'
            '<button type="button" class="qkt-btn qkt-btn--secundario qkt-btn--sm" data-qkt-copiar="{}">'
            '<i class="fas fa-copy" aria-hidden="true"></i>Copiar</button></div>{}',
            texto, abrir, texto,
            '' if enlace else format_html('<div class="qkt-sub">{}</div>',
                                          'Para abrirlo en WhatsApp, captura el teléfono en Proveedores.'))

    # ── Guardar ──
    def save_model(self, request, obj, form, change):
        antes = PedidoProveedor.objects.get(pk=obj.pk)
        obj.updated_by = request.user
        if 'proveedor' in form.changed_data and 'sin_factura' not in form.changed_data:
            obj.sin_factura = False  # Era lo acordado con el anterior.
            if 'entrega_autorizada' not in form.changed_data:
                obj.entrega_autorizada = None
        if obj.estado == 'PEDIDO' and (antes.estado != 'PEDIDO' or form.cleaned_data.get('ya_avise')):
            svc.marcar_pedido(obj, request.user)
        elif obj.estado != antes.estado:
            svc.cambiar_estado(obj, obj.estado, request.user)
        else:
            super().save_model(request, obj, form, change)
            svc.programar(obj.cotizacion_id)  # Otro proveedor o costo: a quién se le pide puede haber cambiado.
        if obj.sin_factura and not antes.sin_factura:
            svc.cerrar_falta_factura(obj)
        if 'compras' in form.cleaned_data and svc.ligar_compras(obj, form.cleaned_data['compras'], request.user):
            messages.info(request, 'Se actualizó lo que te cobró el proveedor en esta venta.')
        if obj.estado == 'PEDIDO' and obj.costo_actual is None:
            messages.warning(request, 'Falta el costo pactado: sin él no se sabe cuánto deja la venta.')

    @admin.action(description='Marcar como ya pedido', permissions=['change'])
    def marcar_pedidos(self, request, queryset):
        hechos, sin_proveedor = 0, []
        for pedido in queryset.exclude(estado='CANCELADO'):
            if pedido.proveedor_actual is None:
                sin_proveedor.append(pedido.producto.nombre)
                continue
            svc.marcar_pedido(pedido, request.user)
            hechos += 1
        if hechos:
            self.message_user(request, f'{hechos} pedido(s) marcado(s) como ya pedido.', messages.SUCCESS)
        if sin_proveedor:
            self.message_user(request, f"Falta elegir proveedor en: {', '.join(sin_proveedor)}.", messages.WARNING)

    @admin.action(description='Cancelar pedido', permissions=['change'])
    @confirmar_accion_destructiva('La venta deja de pedirlo. Si ya se lo habías pedido al proveedor, avísale tú, salvo que Kooxi se lo haya pedido: entonces le avisa solo.')
    def cancelar_pedidos(self, request, queryset):
        pedidos = list(queryset.exclude(estado='CANCELADO'))
        for pedido in pedidos:
            svc.cambiar_estado(pedido, 'CANCELADO', request.user)
        self.message_user(request, f'{len(pedidos)} pedido(s) cancelado(s).', messages.SUCCESS)


# ── Panel en la cotización ──

def panel_pedidos(cotizacion, con_costos):
    pedidos = list(cotizacion.pedidos_proveedor.select_related('producto__proveedor', 'proveedor', 'cotizacion'))
    if not pedidos:
        return 'Esta venta no lleva nada de un proveedor. Si lo lleva, aparece aquí al confirmarse.'
    filas = format_html_join('', '<tr><td><a href="{}">{}</a><div class="qkt-sub">{}</div></td>'
                                 '<td class="qkt-der">{}<div>{}</div></td></tr>', (
        (reverse('admin:comercial_pedidoproveedor_change', args=[p.pk]), p.describir(),
         p.proveedor_actual or 'Falta elegir proveedor',
         '' if not con_costos else 'Falta el costo' if p.costo_actual is None else ui.monto(p.costo_actual),
         badge_estado(p)) for p in pedidos))
    return format_html('<table class="qkt-tabla qkt-tabla--angosta"><tbody>{}</tbody></table>', filas)


def panel_utilidad(cotizacion):
    u = svc.utilidad_venta(cotizacion)
    renglones = [('Venta sin IVA', u['venta'], ''),
                 ('Facturas y gastos ligados', -u['comprobado'], 'Compras que ya marcaste para esta venta.'),
                 ('Falta que te facturen', -u['por_facturar'], 'Lo pactado con proveedores que aún no tiene factura.'),
                 ('Personal eventual', -u['personal'], format_html(
                     'Pago, IMSS e impuestos. <a href="{}">Ver personal</a>',
                     reverse('eventuales:evento', args=[cotizacion.pk]))),
                 ('Comisión de ventas', -u['comision'], '')]
    filas = format_html_join('', '<tr><td>{}{}</td><td class="qkt-der">{}</td></tr>', (
        (titulo, format_html('<div class="qkt-sub">{}</div>', nota) if nota else '', ui.monto(valor))
        for titulo, valor, nota in renglones if valor or titulo == 'Venta sin IVA'))
    aviso = ''
    if u['sin_costo']:
        aviso = format_html('<div class="qkt-aviso qkt-aviso--alerta">Todavía te va a costar más: falta el costo de {}.'
                            '</div>', ', '.join(u['sin_costo']))
    return format_html(
        '{}<table class="qkt-tabla qkt-tabla--angosta"><tbody>{}<tr class="qkt-tabla__total"><td><strong>Te queda</strong>'
        '<div class="qkt-sub">No descuenta sueldos, gastos fijos ni compras sin ligar a esta venta.</div></td>'
        '<td class="qkt-der"><strong>{}</strong>{}</td></tr></tbody></table>',
        aviso, filas, ui.monto(u['queda'], tono=ui.ERROR if u['queda'] < 0 else ui.EXITO),
        '' if u['porcentaje'] is None else format_html('<div class="qkt-sub">{} % de la venta</div>', u['porcentaje']))
