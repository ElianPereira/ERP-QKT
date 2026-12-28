/* Ficha de una plantilla de actividades: deja a la vista solo los campos que
   usa el tipo (preparación o mantenimiento) y la cadencia elegidos. */
(function () {
    'use strict';
    var POR_SEMANA = ['SEMANAL', 'QUINCENAL'];
    var POR_MES = ['DOS_MES', 'MENSUAL', 'BIMESTRAL', 'TRIMESTRAL', 'SEMESTRAL', 'ANUAL'];

    function campo(id) { return document.getElementById('id_' + id); }

    function mostrar(nombre, visible) {
        var fila = document.querySelector('.field-' + nombre);
        if (!fila) { return; }
        fila = fila.closest('.form-group') || fila;
        fila.style.display = visible ? '' : 'none';
    }

    function actualizar() {
        var tipo = campo('tipo'), cadencia = campo('cadencia');
        if (!tipo || !cadencia) { return; }
        var mantenimiento = tipo.value === 'MANTENIMIENTO_RECURRENTE';
        var cada = cadencia.value;
        var mismoDia = Number((campo('dias_desplazamiento') || {}).value || 0) === 0;
        mostrar('cadencia', mantenimiento);
        mostrar('dias_semana', mantenimiento && POR_SEMANA.indexOf(cada) >= 0);
        mostrar('dia_mes', mantenimiento && POR_MES.indexOf(cada) >= 0);
        mostrar('fecha_inicio', mantenimiento);
        mostrar('dias_desplazamiento', !!tipo.value && !mantenimiento);
        mostrar('duracion_estimada_horas', !!tipo.value && !mantenimiento && mismoDia);
        mostrar('hora_limite_default', mantenimiento || (!!tipo.value && !mismoDia));
    }

    function iniciar() {
        ['tipo', 'cadencia', 'dias_desplazamiento'].forEach(function (id) {
            var el = campo(id);
            if (!el) { return; }
            el.addEventListener('change', actualizar);
            el.addEventListener('input', actualizar);
            // Jazzmin pone select2: su cambio solo llega como evento de jQuery.
            if (window.jQuery) { window.jQuery(el).on('change', actualizar); }
        });
        actualizar();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', iniciar);
    } else {
        iniciar();
    }
})();
