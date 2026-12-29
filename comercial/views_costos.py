"""Pantalla «Costos» (`/admin/comercial/costos/`): costo, precio y ganancia de todos los productos.

Solo Dirección. Es la misma información de la ficha del producto, junta para
llenarla de una vez. Cada cambio queda en el historial del producto.
"""
from itertools import groupby

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core_erp import impuestos

from .admin import ProductoAdminForm
from .models import Producto, Proveedor
from .services_catalogo import unidad_de_cobro
from .services_costos import productos_en_venta, resumen_costo


class CostoForm(ProductoAdminForm):
    """Hereda la captura del precio con IVA y sus validaciones de la ficha."""

    class Meta(ProductoAdminForm.Meta):
        fields = ('origen', 'proveedor', 'minutos_antes', 'costo_unidad', 'costo_con_factura', 'precio_venta_fijo')

    def __init__(self, *args, proveedores=(), **kwargs):
        super().__init__(*args, **kwargs)
        # Una sola consulta de proveedores para todas las filas.
        self.fields['proveedor'].choices = [('', 'Sin proveedor'), *proveedores]
        self.fields['origen'].choices = [('', 'Elige…'), *Producto.ORIGEN_CHOICES]
        for nombre in ('costo_unidad', 'precio_venta_fijo'):
            self.fields[nombre].widget.attrs.update(inputmode='decimal', step='0.01', min='0')
        for nombre, campo in self.fields.items():
            campo.widget.attrs['aria-label'] = f'{campo.label}: {self.instance.nombre}'
            campo.widget.attrs['data-costo'] = nombre


CostoFormSet = forms.modelformset_factory(Producto, form=CostoForm, extra=0)


def _texto(valor):
    if valor in (None, ''):
        return 'vacío'
    if isinstance(valor, bool):
        return 'sí' if valor else 'no'
    return str(valor)


def _foto_captura(producto):
    """Lo capturado, como lo lee una persona, para el historial (antes → después)."""
    fijo = producto.precio_venta_fijo
    return {
        'Quién lo pone': producto.get_origen_display(),
        'Proveedor': str(producto.proveedor or ''),
        'Debe estar listo': producto.get_minutos_antes_display(),
        'Te cuesta': producto.costo_unidad,
        'Me dan factura': producto.costo_con_factura,
        'Precio con IVA': impuestos.con_iva(fijo) if fijo else None,
    }


def _guardar(request, formset):
    cambiados = []
    formas = [f for f in formset.forms if f.has_changed()]
    with transaction.atomic():
        antes = {p.pk: p for p in Producto.objects.filter(
            pk__in=[f.instance.pk for f in formas]).select_related('proveedor')}
        for forma in formas:
            previo = _foto_captura(antes[forma.instance.pk])
            producto = forma.save()
            notas = [f'{campo}: {_texto(previo[campo])} → {_texto(valor)}'
                     for campo, valor in _foto_captura(producto).items() if valor != previo[campo]]
            if notas:
                LogEntry.objects.log_actions(request.user.pk, [producto], CHANGE, '. '.join(notas), single_object=True)
                cambiados.append(producto.nombre)
    return cambiados


def _fila(producto, forma=None):
    resumen = resumen_costo(producto)
    return {'producto': producto, 'form': forma, 'unidad': unidad_de_cobro(producto), **resumen,
            'url': reverse('admin:comercial_producto_change', args=[producto.pk])}


@staff_member_required
@require_http_methods(['GET', 'POST'])
def costos_productos(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    todos = request.GET.get('todos') == '1'
    productos = productos_en_venta(todos)
    proveedores = list(Proveedor.objects.order_by('nombre').values_list('pk', 'nombre'))
    formset = CostoFormSet(request.POST or None, queryset=productos.filter(es_paquete=False),
                           form_kwargs={'proveedores': proveedores})
    if request.method == 'POST':
        if formset.is_valid():
            cambiados = _guardar(request, formset)
            if cambiados:
                messages.success(request, f"Guardado: {', '.join(cambiados)}.")
            else:
                messages.info(request, 'No había cambios que guardar.')
            return redirect(request.get_full_path())
        messages.error(request, 'No se guardó nada. Revisa los renglones marcados en rojo.')

    # Con errores, la instancia del formulario ya trae lo tecleado: el resumen se calcula de la base.
    guardados = {p.pk: p for p in productos}
    filas = [_fila(guardados[f.instance.pk], f) for f in formset.forms]
    grupos = [{'nombre': nombre or 'Renta y cargos automáticos', 'filas': list(items)}
              for nombre, items in groupby(filas, key=lambda f: f['producto'].get_grupo_cotizador_display())]
    return render(request, 'admin/comercial/costos_productos.html', {
        **admin.site.each_context(request),
        'title': 'Costos',
        'formset': formset,
        'grupos': grupos,
        'paquetes': [_fila(p) for p in guardados.values() if p.es_paquete],
        'faltan': sum(1 for f in filas if f['costo'] is None),
        'total': len(filas),
        'todos': todos,
        'tasa_iva': impuestos.TASA_IVA,
    })
