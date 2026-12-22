"""Declaraciones de impuestos: acuses del SAT, líneas de captura y su pago."""
from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from core_erp import admin_ui as ui
from core_erp.admin_filtros import con_titulo
from core_erp.admin_utils import confirmar_accion_destructiva
from core_erp.descargas import url_descarga

from . import services_impuestos as servicio
from .admin_sat import SoloDireccion
from .models import ConceptoDeclaracion, CorreoImpuesto, CuentaBancaria, DeclaracionImpuesto, LineaCaptura
from .services_acuses import leer_comprobante

MAX_PDF = 15 * 1024 * 1024
TONOS = {'POR_REVISAR': ui.ALERTA, 'POR_PAGAR': ui.INFO, 'VENCIDA': ui.ERROR, 'PAGADA': ui.EXITO,
         'SIN_PAGO': ui.NEUTRO, 'SUSTITUIDA': ui.NEUTRO, 'CANCELADA': ui.NEUTRO}


class ConceptoInline(admin.TabularInline):
    model = ConceptoDeclaracion
    extra = 0
    fields = ['impuesto', 'descripcion', 'a_cargo', 'a_favor', 'a_pagar']

    def _editable(self, obj):
        return obj is not None and obj.estado == 'POR_REVISAR'

    def has_add_permission(self, request, obj=None):
        return self._editable(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return self._editable(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._editable(obj) and super().has_delete_permission(request, obj)


class LineaInline(admin.TabularInline):
    model = LineaCaptura
    extra = 0
    fields = ['linea', 'importe', 'vigencia', 'estado', 'nueva_solicitada_en']
    readonly_fields = ['estado', 'nueva_solicitada_en']

    def _editable(self, obj):
        return obj is not None and obj.estado == 'POR_REVISAR'

    def has_add_permission(self, request, obj=None):
        return self._editable(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return self._editable(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


class PagoForm(forms.Form):
    importe = forms.DecimalField(label="Importe que pagaste, según tu comprobante", max_digits=14, decimal_places=2,
                                 required=False,
                                 widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0'}))
    fecha = forms.DateField(label="Fecha del pago", widget=forms.DateInput(attrs={'type': 'date'}))
    cuenta_bancaria = forms.ModelChoiceField(
        label="Pagada desde", queryset=CuentaBancaria.objects.filter(activa=True, cuenta_contable__isnull=False))
    comprobante = forms.FileField(label="Comprobante de BBVA (con el PDF se comprueba solo)", required=False)

    def __init__(self, *args, linea=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.linea = linea

    def clean_importe(self):
        importe = self.cleaned_data['importe']
        if importe is not None and self.linea is not None and importe != self.linea.importe:
            raise forms.ValidationError(
                f"La línea está registrada por {servicio.dinero(self.linea.importe)}. No se registró el pago: revisa "
                "el comprobante; si la línea está mal, usa la acción «Regresar a revisión» en la lista y corrígela.")
        return importe

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        if fecha > timezone.localdate():
            raise forms.ValidationError("La fecha del pago no puede ser futura.")
        return fecha

    def clean_comprobante(self):
        archivo = self.cleaned_data.get('comprobante')
        if archivo and archivo.size > MAX_PDF:
            raise forms.ValidationError("El archivo pasa de 15 MB.")
        return archivo

    def clean(self):
        """Si el comprobante es el PDF de BBVA, línea, importe, fecha y cuenta deben coincidir con él; si no se
        puede leer (o no se subió), el importe se teclea."""
        datos = super().clean()
        archivo = datos.get('comprobante')
        comprobante = None
        if archivo:
            comprobante = leer_comprobante(archivo.read())
            archivo.seek(0)
        if comprobante is None:
            if datos.get('importe') is None and 'importe' not in self.errors:
                self.add_error('importe', "Escribe el importe que pagaste.")
            return datos
        if self.linea is not None:
            diferencias = servicio.diferencias_comprobante(
                comprobante, linea=self.linea, importe=self.linea.importe, fecha=datos.get('fecha'),
                cuenta_bancaria=datos.get('cuenta_bancaria'))
            for campo, mensaje in diferencias.items():
                self.add_error('comprobante' if campo == 'linea' else campo, mensaje)
        return datos


@admin.register(DeclaracionImpuesto)
class DeclaracionImpuestoAdmin(admin.ModelAdmin):
    change_list_template = 'admin/contabilidad/declaracionimpuesto/change_list.html'
    change_form_template = 'admin/contabilidad/declaracionimpuesto/change_form.html'
    inlines = [ConceptoInline, LineaInline]
    list_display = ['periodo_display', 'tipo', 'importe_display', 'estado_display', 'vencimiento_display',
                    'linea_display', 'pago_display', 'acciones_display']
    columnas_texto = ('linea_display',)
    list_filter = [('estado', con_titulo('Estado')), ('ejercicio', con_titulo('Ejercicio')),
                   ('tipo', con_titulo('Tipo'))]
    search_fields = ['numero_operacion', 'lineas__linea', 'rfc']
    search_help_text = 'Número de operación, línea de captura o RFC'
    actions = ['confirmar_revision', 'regresar_a_revision', 'corregir_importe_pagado', 'cancelar']
    EDITABLES_EN_REVISION = ['rfc', 'ejercicio', 'mes', 'tipo', 'numero_operacion', 'fecha_presentacion',
                             'vencimiento', 'importe_a_pagar']
    fieldsets = [
        ('Declaración', {'fields': ['estado', 'rfc', 'ejercicio', 'mes', 'tipo', 'numero_operacion',
                                    'fecha_presentacion', 'vencimiento', 'importe_a_pagar', 'acuse', 'origen',
                                    'motivo_revision', 'sustituida_por']}),
        ('Pago', {'fields': ['fecha_pago', 'importe_pagado', 'cuenta_bancaria', 'poliza_pago',
                             'comprobante_pago', 'pago_registrado_por']}),
        ('Control', {'classes': ['collapse'],
                     'fields': ['comparacion', 'lectura', 'avisos_enviados', 'created_by', 'created_at',
                                'updated_by', 'updated_at']}),
    ]

    def get_readonly_fields(self, request, obj=None):
        todos = [f.name for f in self.model._meta.fields]
        if obj is not None and obj.estado == 'POR_REVISAR':
            return [f for f in todos if f not in self.EDITABLES_EN_REVISION]
        return todos

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        """El importe vive en la declaración y en su línea: corregir uno solo dejaba el otro con el dato viejo
        (y el pago se asienta por el de la línea). Se copia al que no se tocó; si se cambiaron los dos con
        cifras distintas, `confirmar_revision` no deja pasar."""
        super().save_related(request, form, formsets, change)
        decl = form.instance
        linea = decl.linea_vigente
        if decl.estado != 'POR_REVISAR' or linea is None or linea.documento or linea.importe == decl.importe_a_pagar:
            return
        cambio_linea = any('importe' in f.changed_data for fs in formsets if fs.model is LineaCaptura
                           for f in fs.forms if f.instance.pk == linea.pk)
        cambio_decl = 'importe_a_pagar' in form.changed_data
        if cambio_decl and not cambio_linea and decl.importe_a_pagar > 0:
            linea.importe = decl.importe_a_pagar
            linea.save(update_fields=['importe', 'updated_at'])
        elif cambio_linea and not cambio_decl:
            decl.importe_a_pagar = linea.importe
            decl.save(update_fields=['importe_a_pagar', 'updated_at'])
        else:
            return
        messages.info(request, f"El importe {servicio.dinero(linea.importe)} quedó igual en la declaración y en su "
                               "línea de captura.")

    def get_urls(self):
        return [
            path('subir/', self.admin_site.admin_view(self.subir_view), name='contabilidad_declaracionimpuesto_subir'),
            path('<int:pk>/pagar/', self.admin_site.admin_view(self.pagar_view),
                 name='contabilidad_declaracionimpuesto_pagar'),
        ] + super().get_urls()

    # ── Vistas propias ──

    def subir_view(self, request):
        """Sube el PDF del acuse (o de una línea de captura nueva) y lo registra como si llegara por correo."""
        if not request.user.has_perm('contabilidad.add_declaracionimpuesto'):
            raise PermissionDenied
        lista = reverse('admin:contabilidad_declaracionimpuesto_changelist')
        if request.method == 'POST':
            archivo = request.FILES.get('acuse')
            if not archivo:
                messages.error(request, "Elige el PDF del acuse.")
                return redirect(request.path)
            if archivo.size > MAX_PDF:
                messages.error(request, "El archivo pasa de 15 MB; no es un acuse del SAT.")
                return redirect(request.path)
            contenido = archivo.read()
            if contenido[:5] != b'%PDF-':
                messages.error(request, "El archivo no es un PDF.")
                return redirect(request.path)
            resultado = servicio.procesar_pdf_seguro(contenido, origen='ADMIN', nombre=archivo.name,
                                                     usuario=request.user)
            if resultado.declaracion is None:
                messages.error(request, resultado.mensaje)
                return redirect(request.path)
            nivel = messages.SUCCESS if resultado.declaracion.estado != 'POR_REVISAR' else messages.WARNING
            messages.add_message(request, nivel, resultado.mensaje)
            return redirect(reverse('admin:contabilidad_declaracionimpuesto_change',
                                    args=[resultado.declaracion.pk]))
        return TemplateResponse(request, 'admin/contabilidad/declaracionimpuesto/subir.html', {
            **self.admin_site.each_context(request), 'title': 'Subir acuse del SAT', 'opts': self.model._meta,
            'volver': lista,
        })

    def pagar_view(self, request, pk):
        if not request.user.has_perm('contabilidad.change_declaracionimpuesto'):
            raise PermissionDenied
        decl = get_object_or_404(DeclaracionImpuesto, pk=pk)
        ficha = reverse('admin:contabilidad_declaracionimpuesto_change', args=[decl.pk])
        if decl.estado not in DeclaracionImpuesto.ABIERTAS:
            messages.warning(request, f"La declaración está {decl.get_estado_display().lower()}.")
            return redirect(ficha)
        inicial = {'fecha': timezone.localdate(), 'cuenta_bancaria': servicio._cuenta_pagadora()}
        linea = decl.lineas.filter(estado__in=('VIGENTE', 'VENCIDA')).order_by('-created_at').first()
        form = PagoForm(request.POST or None, request.FILES or None, initial=inicial, linea=linea)
        if request.method == 'POST' and form.is_valid():
            try:
                servicio.registrar_pago(decl, fecha=form.cleaned_data['fecha'],
                                        cuenta_bancaria=form.cleaned_data['cuenta_bancaria'], usuario=request.user,
                                        comprobante=form.cleaned_data.get('comprobante'))
            except servicio.PagoRechazado as e:
                messages.error(request, str(e))
            else:
                messages.success(request, "Pago registrado y póliza generada.")
            return redirect(ficha)
        return TemplateResponse(request, 'admin/contabilidad/declaracionimpuesto/pagar.html', {
            **self.admin_site.each_context(request), 'title': f'Registrar pago: impuestos de {decl.periodo_texto}',
            'opts': self.model._meta, 'decl': decl, 'linea': linea, 'form': form, 'volver': ficha,
        })

    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = extra_context or {}
        decl = DeclaracionImpuesto.objects.filter(pk=object_id).first()
        if decl is not None and decl.estado in DeclaracionImpuesto.ABIERTAS \
                and request.user.has_perm('contabilidad.change_declaracionimpuesto'):
            extra_context['url_pagar'] = reverse('admin:contabilidad_declaracionimpuesto_pagar', args=[decl.pk])
        return super().change_view(request, object_id, form_url, extra_context)

    # ── Acciones ──

    @admin.action(description="Confirmar lectura revisada")
    def confirmar_revision(self, request, queryset):
        for decl in queryset:
            mensaje = servicio.confirmar_revision(decl, request.user)
            nivel = messages.WARNING if decl.estado == 'POR_REVISAR' else messages.SUCCESS
            messages.add_message(request, nivel, mensaje)

    @admin.action(description="Regresar a revisión (para corregir datos)")
    def regresar_a_revision(self, request, queryset):
        if not self.has_change_permission(request):
            raise PermissionDenied
        for decl in queryset:
            messages.info(request, servicio.regresar_a_revision(decl, request.user))

    @admin.action(description="Corregir importe pagado con el código de barras (solo Dirección)")
    @confirmar_accion_destructiva("Se cancela la póliza del pago y se reemite por el importe del código de barras del "
                                  "acuse, con la misma fecha y cuenta. No borra nada.")
    def corregir_importe_pagado(self, request, queryset):
        if not request.user.is_superuser:
            messages.error(request, "Solo Dirección corrige un pago registrado.")
            return
        for decl in queryset:
            try:
                messages.success(request, servicio.corregir_importe_pagado(decl, request.user))
            except servicio.PagoRechazado as e:
                messages.error(request, f"{servicio._periodo(decl)}: {e}")

    @admin.action(description="Cancelar declaración (solo Dirección)")
    @confirmar_accion_destructiva("La declaración queda cancelada: deja de avisar y no se le registra pago. "
                                  "No borra nada.")
    def cancelar(self, request, queryset):
        if not request.user.is_superuser:
            messages.error(request, "Solo Dirección cancela declaraciones.")
            return
        n = 0
        for decl in queryset.exclude(estado__in=('PAGADA', 'CANCELADA')):
            decl.estado, decl.updated_by = 'CANCELADA', request.user
            decl.save(update_fields=['estado', 'updated_by', 'updated_at'])
            decl.lineas.filter(estado='VIGENTE').update(estado='SUSTITUIDA', updated_at=timezone.now())
            servicio._resolver_pendientes(decl)
            n += 1
        messages.info(request, f"{n} declaración(es) cancelada(s).")

    # ── Columnas ──

    @admin.display(description="Periodo", ordering="ejercicio")
    def periodo_display(self, obj):
        return format_html('{}<div class="qkt-sub qkt-codigo">{}</div>', servicio._periodo(obj),
                           obj.numero_operacion or 'sin número')

    @admin.display(description="A pagar", ordering="importe_a_pagar")
    def importe_display(self, obj):
        return ui.monto(obj.importe_a_pagar)

    @admin.display(description="Estado", ordering="estado")
    def estado_display(self, obj):
        return ui.badge_por_valor(obj.estado, TONOS, obj.get_estado_display())

    @admin.display(description="Pagar antes de", ordering="vencimiento")
    def vencimiento_display(self, obj):
        """Lo que importa para pagar es la vigencia de la línea (después el banco la rechaza). El
        vencimiento de la obligación va debajo: pasado ese día corren recargos, pero la línea sigue
        sirviendo hasta su vigencia."""
        if not obj.vencimiento:
            return ui.vacio()
        if obj.estado not in DeclaracionImpuesto.ABIERTAS:
            return f"{obj.vencimiento:%d/%m/%Y}"
        linea = obj.linea_vigente
        hoy = timezone.localdate()
        dias_obligacion = obj.dias_para_vencer(hoy)
        if linea is None or not linea.vigencia:
            tono = ui.ERROR if dias_obligacion < 0 else ui.ALERTA if dias_obligacion <= 2 else ui.NEUTRO
            return format_html('{}<div>{}</div>', f"{obj.vencimiento:%d/%m/%Y}",
                               ui.badge(servicio._cuando(dias_obligacion), tono))
        dias = (linea.vigencia - hoy).days
        tono = ui.ERROR if dias < 0 else ui.ALERTA if dias <= 2 else ui.NEUTRO
        texto = "línea vencida" if dias < 0 else f"línea vence {servicio._cuando(dias)}"
        obligacion = (f"Obligación venció el {obj.vencimiento:%d/%m/%Y} (con recargos)" if dias_obligacion < 0
                      else f"Obligación: {obj.vencimiento:%d/%m/%Y}")
        return format_html('{}<div>{}</div><div class="qkt-sub">{}</div>', f"{linea.vigencia:%d/%m/%Y}",
                           ui.badge(texto, tono), obligacion)

    @admin.display(description="Línea de captura")
    def linea_display(self, obj):
        linea = obj.lineas.exclude(estado='SUSTITUIDA').order_by('-created_at').first()
        if linea is None:
            return ui.vacio()
        vigencia = f"vigente hasta {linea.vigencia:%d/%m/%Y}" if linea.vigencia else ''
        return format_html('<span class="qkt-codigo">{}</span><div class="qkt-sub">{} {}</div>',
                           linea.linea_legible, linea.get_estado_display(), vigencia)

    @admin.display(description="Pago")
    def pago_display(self, obj):
        if obj.estado != 'PAGADA':
            return ui.vacio()
        return format_html('{}<div class="qkt-sub">{}</div>', ui.monto(obj.importe_pagado),
                           f"{obj.fecha_pago:%d/%m/%Y}" if obj.fecha_pago else '')

    @admin.display(description="")
    def acciones_display(self, obj):
        acuse = url_descarga(obj, 'acuse')
        comprobante = url_descarga(obj, 'comprobante_pago')
        return ui.acciones(
            ui.boton_icono(acuse, 'file-pdf', 'Acuse', nueva_pestana=True) if acuse else ui.hueco_icono(),
            ui.boton_icono(comprobante, 'receipt', 'Comprobante de pago', nueva_pestana=True)
            if comprobante else ui.hueco_icono())


@admin.register(CorreoImpuesto)
class CorreoImpuestoAdmin(SoloDireccion, admin.ModelAdmin):
    """Bitácora de los correos que llegan a impuestos@. Solo lectura, solo Dirección."""
    list_display = ['recibido_en', 'asunto_display', 'resultado_display', 'detalle_display', 'intentos', 'eml_display']
    columnas_texto = ('asunto_display', 'detalle_display')
    list_filter = [('resultado', con_titulo('Resultado'))]
    search_fields = ['asunto', 'remitente', 'message_id']
    search_help_text = 'Asunto, remitente o Message-ID'
    actions = ['reprocesar']
    TONOS = {'PROCESADO': ui.EXITO, 'ERROR': ui.ERROR, 'PENDIENTE': ui.ALERTA, 'PROCESANDO': ui.ALERTA,
             'IGNORADO': ui.NEUTRO, 'DUPLICADO': ui.NEUTRO}

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields] + ['declaraciones']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Asunto", ordering="asunto")
    def asunto_display(self, obj):
        return format_html('{}<div class="qkt-sub">{}</div>', obj.asunto[:80] or '(sin asunto)', obj.remitente[:80])

    @admin.display(description="Resultado", ordering="resultado")
    def resultado_display(self, obj):
        return ui.badge_por_valor(obj.resultado, self.TONOS, obj.get_resultado_display())

    @admin.display(description="Detalle")
    def detalle_display(self, obj):
        return format_html('{}', obj.detalle[:160]) if obj.detalle else ui.vacio()

    @admin.display(description="")
    def eml_display(self, obj):
        url = url_descarga(obj, 'archivo_eml')
        return ui.acciones(ui.boton_icono(url, 'envelope', 'Correo (.eml)', nueva_pestana=True)
                           if url else ui.hueco_icono())

    @admin.action(description="Reprocesar")
    def reprocesar(self, request, queryset):
        from . import services_impuestos_correo as correo
        ok = 0
        for bitacora in queryset.filter(resultado__in=('PENDIENTE', 'ERROR', 'IGNORADO')):
            bitacora.resultado, bitacora.intentos = 'PENDIENTE', 0
            bitacora.save(update_fields=['resultado', 'intentos', 'updated_at'])
            if correo.procesar_correo(bitacora).resultado == 'PROCESADO':
                ok += 1
        messages.info(request, f"{ok} correo(s) procesado(s) de {queryset.count()} seleccionado(s).")
