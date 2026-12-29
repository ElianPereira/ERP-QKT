"""Cierre mensual para el contador: consultar lo enviado y lo que contestó, y reenviar si hubo correcciones."""
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone

from core_erp import admin_ui as ui
from core_erp.admin_filtros import con_titulo
from core_erp.descargas import url_descarga

from . import services_cierre as servicio
from .models import CierreMensual


@admin.register(CierreMensual)
class CierreMensualAdmin(admin.ModelAdmin):
    change_form_template = 'admin/contabilidad/cierremensual/change_form.html'
    list_display = ['periodo_display', 'estado_display', 'enviado_display', 'comparacion_display', 'pdf_display']
    list_filter = [('estado', con_titulo('Estado')), ('anio', con_titulo('Año'))]
    CONTROL = ['estado', 'version', 'enviado_en', 'enviado_a', 'enviado_por', 'whatsapp', 'created_by', 'created_at',
               'updated_by', 'updated_at']
    RESPUESTA = ['respuesta', 'respondido_en']
    fieldsets = [
        ('Cierre', {'fields': ['anio', 'mes', 'notas']}),
        ('Respuesta del contador', {'fields': [*RESPUESTA, 'contador_ingresos', 'contador_egresos', 'observaciones_contador'],
                                    'description': "Kooxi lo llena con lo que contesta por WhatsApp; captura aquí "
                                                   "lo que llegue por correo. Cifras sin IVA. El ISR y el IVA no se capturan: "
                                                   "salen de su acuse del SAT."}),
        ('Control', {'fields': CONTROL}),
    ]

    def get_readonly_fields(self, request, obj=None):
        return self.CONTROL + self.RESPUESTA + (['anio', 'mes'] if obj else [])

    def get_fieldsets(self, request, obj=None):
        return self.fieldsets if obj else self.fieldsets[:1]

    def get_changeform_initial_data(self, request):
        anio, mes = servicio.mes_anterior()
        return {'anio': anio, 'mes': mes, **super().get_changeform_initial_data(request)}

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        if not change:
            obj.created_by = request.user
            return super().save_model(request, obj, form, change)
        # Solo lo capturado: guardar el formulario no debe pisar un envío hecho mientras estaba abierto.
        campos = [*form.changed_data, 'updated_by', 'updated_at']
        if 'observaciones_contador' in form.changed_data and obj.observaciones_contador and not obj.respuesta:
            obj.respuesta, obj.respondido_en = 'OBSERVACIONES', timezone.now()
            campos += self.RESPUESTA
        obj.save(update_fields=campos)

    def response_add(self, request, obj, post_url_continue=None):
        messages.success(request, f"{obj}: revisa los puntos y envíalo.")
        return redirect(self._ficha(obj.pk))

    @staticmethod
    def _ficha(pk):
        return reverse('admin:contabilidad_cierremensual_change', args=[pk])

    def get_urls(self):
        return [
            path('<int:pk>/pdf/', self.admin_site.admin_view(self.pdf_view), name='contabilidad_cierremensual_pdf'),
        ] + super().get_urls()

    def pdf_view(self, request, pk):
        """El PDF con los libros de hoy (el que se envió se descarga aparte)."""
        if not self.has_view_permission(request):
            raise PermissionDenied
        cierre = get_object_or_404(CierreMensual, pk=pk)
        respuesta = HttpResponse(servicio.generar_pdf(cierre, request=request), content_type='application/pdf')
        respuesta['Content-Disposition'] = f'inline; filename="{servicio.nombre_pdf(cierre)}"'
        return respuesta

    def response_change(self, request, obj):
        """«Enviar al contador» guarda primero lo escrito, así las notas nunca se quedan fuera del PDF."""
        if '_enviar' not in request.POST:
            return super().response_change(request, obj)
        if not request.user.is_superuser:
            raise PermissionDenied
        try:
            correo = servicio.enviar(obj, request.user, version_vista=int(request.POST.get('version') or 0))
        except (servicio.CierreRechazado, ValueError) as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"{obj} enviado a {correo}.")
        return redirect(self._ficha(obj.pk))

    def change_view(self, request, object_id, form_url='', extra_context=None):
        cierre = CierreMensual.objects.filter(pk=object_id).first() if str(object_id).isdigit() else None
        extra = extra_context or {}
        if cierre is not None and self.has_view_permission(request, cierre):
            puntos = servicio.armar(cierre)['puntos']
            extra.update({
                'puntos': puntos, 'puede_enviar': request.user.is_superuser and not any(p.bloquea for p in puntos),
                'comparacion': cierre.comparacion_resultado(),
                'url_pdf': reverse('admin:contabilidad_cierremensual_pdf', args=[cierre.pk]),
                'url_enviado': url_descarga(cierre, 'archivo'),
            })
        return super().change_view(request, object_id, form_url, extra)

    @admin.display(description="Mes", ordering="anio")
    def periodo_display(self, obj):
        return obj.periodo_texto.capitalize()

    @admin.display(description="Estado", ordering="estado")
    def estado_display(self, obj):
        return ui.badge(obj.get_estado_display(), ui.EXITO if obj.estado == 'ENVIADO' else ui.ALERTA)

    @admin.display(description="Enviado", ordering="enviado_en")
    def enviado_display(self, obj):
        return f"{timezone.localtime(obj.enviado_en):%d/%m/%Y}" if obj.enviado_en else ui.vacio()

    @admin.display(description="Contra el contador")
    def comparacion_display(self, obj):
        filas = obj.comparacion_resultado()
        if not filas:
            tonos = {'CONFORME': ui.EXITO, 'OBSERVACIONES': ui.ALERTA}
            return (ui.badge(obj.get_respuesta_display(), tonos.get(obj.respuesta, ui.NEUTRO))
                    if obj.estado == 'ENVIADO' else ui.vacio())
        diferencia = max((abs(f[3]) for f in filas))
        return ui.badge('Igual', ui.EXITO) if not diferencia else ui.badge(f"Difiere ${diferencia:,.2f}", ui.ALERTA)

    @admin.display(description="")
    def pdf_display(self, obj):
        return ui.acciones(ui.boton_icono(reverse('admin:contabilidad_cierremensual_pdf', args=[obj.pk]),
                                          'fas fa-file-pdf', 'Ver PDF', nueva_pestana=True))
