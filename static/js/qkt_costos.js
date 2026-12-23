/* Pantalla «Costos»: «Te queda» en vivo. Solo es una vista previa; lo guardado lo calcula el servidor
   (comercial/services_costos.py). */
(function () {
    'use strict';
    var form = document.getElementById('qkt-costos');
    if (!form) return;
    var iva = 1 + parseFloat(form.dataset.iva);

    function campo(fila, nombre) { return fila.querySelector('[data-costo="' + nombre + '"]'); }
    function numero(el) { return el.value === '' ? null : parseFloat(el.value); }
    function dinero(n) {
        return (n < 0 ? '-$' : '$') + Math.abs(n).toLocaleString('es-MX', {minimumFractionDigits: 2, maximumFractionDigits: 2});
    }

    function calcular(fila) {
        var costo = numero(campo(fila, 'costo_unidad'));
        var precio = numero(campo(fila, 'precio_venta_fijo'));
        if (costo !== null && campo(fila, 'costo_con_factura').checked) costo = costo / iva;
        if (costo === null && fila.dataset.receta) costo = parseFloat(fila.dataset.receta);
        var base = costo;
        if (costo === null && campo(fila, 'origen').value === 'PROPIO') costo = 0;
        var neto = precio !== null ? precio / iva : (base ? base * (1 + parseFloat(fila.dataset.margen)) : null);
        var salida = fila.querySelector('[data-queda]');
        var texto = costo === null ? 'Falta el costo' : (!neto ? 'Falta el precio' :
            dinero(neto - costo) + ' · ' + Math.round((neto - costo) * 100 / neto) + ' %');
        salida.textContent = texto;
        salida.className = costo === null || !neto ? 'qkt-costos__falta' : (neto < costo ? 'qkt-costos__pierde' : '');
        campo(fila, 'precio_venta_fijo').placeholder = precio === null && neto ? (neto * iva).toFixed(2) : '';
    }

    form.querySelectorAll('tbody tr').forEach(function (fila) {
        calcular(fila);
        fila.addEventListener('input', function () { calcular(fila); });
        fila.addEventListener('change', function () { calcular(fila); });
    });

    var sucio = false;
    form.addEventListener('input', function () { sucio = true; });
    form.addEventListener('submit', function () { sucio = false; });
    window.addEventListener('beforeunload', function (e) { if (sucio) e.preventDefault(); });
})();
