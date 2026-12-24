/* static/js/qkt_ui.js — comportamiento de los componentes del admin (Issue #322).
   Se carga en todas las páginas del admin (templates/admin/base.html). */
(function () {
    'use strict';

    // Diálogo de confirmación con el estilo del ERP (sustituye a window.confirm).
    // QKT.confirmar({titulo, mensaje, aceptar, tono: 'primario'|'peligro'})
    // devuelve una promesa que se resuelve en true (aceptó) o false.
    function confirmar(opciones) {
        var o = opciones || {};
        return new Promise(function (resolver) {
            var dialogo = document.createElement('dialog');
            dialogo.className = 'qkt-dialogo';
            dialogo.setAttribute('aria-labelledby', 'qkt-dialogo-titulo');
            dialogo.innerHTML =
                '<h2 class="qkt-dialogo__titulo" id="qkt-dialogo-titulo"></h2>' +
                '<p class="qkt-dialogo__mensaje"></p>' +
                '<div class="qkt-dialogo__botones">' +
                '<button type="button" class="qkt-btn qkt-btn--secundario" data-r="0">Cancelar</button>' +
                '<button type="button" class="qkt-btn" data-r="1"></button>' +
                '</div>';
            // textContent: el mensaje puede traer datos capturados por usuarios.
            dialogo.querySelector('.qkt-dialogo__titulo').textContent = o.titulo || 'Confirmar acción';
            dialogo.querySelector('.qkt-dialogo__mensaje').textContent = o.mensaje || '';
            var aceptar = dialogo.querySelector('[data-r="1"]');
            aceptar.textContent = o.aceptar || 'Continuar';
            aceptar.classList.add(o.tono === 'peligro' ? 'qkt-btn--peligro' : 'qkt-btn--primario');

            var resultado = false;
            dialogo.addEventListener('click', function (e) {
                var boton = e.target.closest('[data-r]');
                if (boton) {
                    resultado = boton.getAttribute('data-r') === '1';
                    dialogo.close();
                } else if (e.target === dialogo) {
                    dialogo.close();  // clic en el fondo = cancelar
                }
            });
            // Esc también cierra (evento 'close' nativo del <dialog>).
            dialogo.addEventListener('close', function () {
                dialogo.remove();
                resolver(resultado);
            });
            document.body.appendChild(dialogo);
            dialogo.showModal();
            aceptar.focus();
        });
    }
    window.QKT = window.QKT || {};
    window.QKT.confirmar = confirmar;

    // Botones y enlaces con confirmación (antes: onclick="return confirm(...)").
    // Se detiene el clic, se pregunta y, si acepta, se repite el mismo clic:
    // así un botón submit sigue mandando su name/value con el formulario.
    document.addEventListener('click', function (e) {
        var el = e.target.closest('[data-qkt-confirmar]');
        if (!el) return;
        if (el.dataset.qktConfirmado) {
            delete el.dataset.qktConfirmado;
            return;
        }
        e.preventDefault();
        e.stopImmediatePropagation();
        confirmar({
            mensaje: el.getAttribute('data-qkt-confirmar'),
            tono: el.classList.contains('qkt-btn--peligro') ? 'peligro' : 'primario'
        }).then(function (ok) {
            if (!ok) return;
            el.dataset.qktConfirmado = '1';
            el.click();
        });
    }, true);

    // Copiar al portapapeles (enlace del portal, etc.)
    document.addEventListener('click', function (e) {
        var el = e.target.closest('[data-qkt-copiar]');
        if (!el) return;
        e.preventDefault();
        var texto = el.getAttribute('data-qkt-copiar');
        var original = el.innerHTML;
        var avisar = function (msg) {
            el.textContent = msg;
            setTimeout(function () { el.innerHTML = original; }, 1500);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(texto).then(
                function () { avisar('Copiado'); },
                function () { window.prompt('Copia el enlace:', texto); }
            );
        } else {
            window.prompt('Copia el enlace:', texto);
        }
    });

    // Menús "más acciones": uno abierto a la vez, se cierran al hacer clic fuera
    // pointerdown y no solo click: Safari iOS no emite click al tocar un
    // área sin elementos interactivos, y el menú se quedaba abierto.
    function cerrarMenusFuera(e) {
        document.querySelectorAll('details.qkt-menu[open]').forEach(function (d) {
            if (!d.contains(e.target)) d.removeAttribute('open');
        });
    }
    document.addEventListener('click', cerrarMenusFuera);
    document.addEventListener('pointerdown', cerrarMenusFuera);
    // La tabla tiene overflow-x: auto, que recortaría un panel absoluto: el
    // panel se posiciona fijo respecto a la ventana, pegado a su botón, y se
    // abre hacia arriba si no cabe abajo.
    document.addEventListener('toggle', function (e) {
        var d = e.target;
        if (!d.matches || !d.matches('details.qkt-menu') || !d.open) return;
        var panel = d.querySelector('.qkt-menu__panel');
        var r = d.querySelector('summary').getBoundingClientRect();
        panel.style.position = 'fixed';
        panel.style.right = 'auto';
        panel.style.left = Math.max(8, r.right - panel.offsetWidth) + 'px';
        var abajo = r.bottom + 4;
        panel.style.top = (abajo + panel.offsetHeight > window.innerHeight - 8
            ? Math.max(8, r.top - 4 - panel.offsetHeight) : abajo) + 'px';
    }, true);
    window.addEventListener('scroll', function () {
        document.querySelectorAll('details.qkt-menu[open]').forEach(function (d) { d.removeAttribute('open'); });
    }, true);
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') return;
        document.querySelectorAll('details.qkt-menu[open]').forEach(function (d) { d.removeAttribute('open'); });
    });

    // Ayudas «?»: un solo globo para toda la página. Clic o toque lo deja fijo;
    // con mouse o teclado se muestra al pasar o enfocar. Esc o tocar fuera lo cierra.
    // Cualquier botón con data-qkt-ayuda="texto" lo usa.
    var globo = null, botonAyuda = null, ayudaFija = false;

    function cerrarAyuda() {
        if (!botonAyuda) return;
        globo.hidden = true;
        botonAyuda.setAttribute('aria-expanded', 'false');
        botonAyuda.removeAttribute('aria-describedby');
        botonAyuda = null;
        ayudaFija = false;
    }

    function abrirAyuda(boton) {
        if (botonAyuda === boton) return;
        cerrarAyuda();
        if (!globo) {
            globo = document.createElement('div');
            globo.className = 'qkt-ayuda-globo';
            globo.id = 'qkt-ayuda-globo';
            globo.setAttribute('role', 'tooltip');
            document.body.appendChild(globo);
        }
        globo.textContent = boton.getAttribute('data-qkt-ayuda');
        globo.hidden = false;
        botonAyuda = boton;
        boton.setAttribute('aria-expanded', 'true');
        boton.setAttribute('aria-describedby', globo.id);
        var r = boton.getBoundingClientRect();
        var ancho = document.documentElement.clientWidth;
        globo.style.left = Math.max(12, Math.min(r.left - 12, ancho - globo.offsetWidth - 12)) + 'px';
        var abajo = r.bottom + 8;
        globo.style.top = (abajo + globo.offsetHeight > window.innerHeight - 8
            ? Math.max(8, r.top - 8 - globo.offsetHeight) : abajo) + 'px';
    }

    function deAyuda(e) { return e.target.closest && e.target.closest('[data-qkt-ayuda]'); }

    document.addEventListener('click', function (e) {
        var boton = deAyuda(e);
        if (!boton) return;
        e.preventDefault();
        e.stopPropagation();  // dentro de un encabezado o etiqueta no debe activar nada más
        if (botonAyuda === boton && ayudaFija) { cerrarAyuda(); return; }
        abrirAyuda(boton);
        ayudaFija = true;
    }, true);
    document.addEventListener('pointerdown', function (e) {
        if (botonAyuda && !deAyuda(e) && !globo.contains(e.target)) cerrarAyuda();
    });
    document.addEventListener('pointerover', function (e) {
        if (e.pointerType !== 'mouse' || ayudaFija) return;
        var boton = deAyuda(e);
        if (boton) abrirAyuda(boton); else if (globo && !globo.contains(e.target)) cerrarAyuda();
    });
    document.addEventListener('focusin', function (e) {
        var boton = deAyuda(e);
        if (boton && boton.matches(':focus-visible')) abrirAyuda(boton);
        else if (!boton) cerrarAyuda();
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') cerrarAyuda(); });
    window.addEventListener('scroll', cerrarAyuda, true);

    // Encabezados de tablas de captura (conceptos, pagos…): Jazzmin pinta su propio
    // ícono con `title`, que no se puede leer en un celular.
    function convertirAyudasDeTabla() {
        document.querySelectorAll('img.help-tooltip').forEach(function (img) {
            var boton = document.createElement('button');
            boton.type = 'button';
            boton.className = 'qkt-ayuda';
            boton.setAttribute('data-qkt-ayuda', img.title);
            boton.setAttribute('aria-label', 'Ayuda: ' + img.closest('th').textContent.trim());
            boton.setAttribute('aria-expanded', 'false');
            boton.innerHTML = '<i class="fas fa-question" aria-hidden="true"></i>';
            img.replaceWith(boton);
        });
    }
    // El script va con `defer`: el documento ya está completo.
    convertirAyudasDeTabla();

    // Zona de carga de archivos: cuenta los elegidos y acepta soltarlos encima
    function contarArchivos(input) {
        var zona = input.closest('.qkt-zona-carga');
        var salida = zona && zona.querySelector('.qkt-zona-carga__conteo');
        if (!salida) return;
        var n = input.files.length;
        salida.textContent = n === 0 ? '' : (n === 1 ? '1 archivo seleccionado' : n + ' archivos seleccionados');
    }
    document.addEventListener('change', function (e) {
        if (e.target.matches('.qkt-zona-carga input[type="file"]')) contarArchivos(e.target);
    });
    ['dragenter', 'dragover'].forEach(function (tipo) {
        document.addEventListener(tipo, function (e) {
            var zona = e.target.closest && e.target.closest('.qkt-zona-carga');
            if (!zona) return;
            e.preventDefault();
            zona.classList.add('is-arrastrando');
        });
    });
    ['dragleave', 'drop'].forEach(function (tipo) {
        document.addEventListener(tipo, function (e) {
            var zona = e.target.closest && e.target.closest('.qkt-zona-carga');
            if (!zona) return;
            zona.classList.remove('is-arrastrando');
            if (tipo !== 'drop') return;
            e.preventDefault();
            var input = zona.querySelector('input[type="file"]');
            if (input && e.dataTransfer && e.dataTransfer.files.length) {
                input.files = e.dataTransfer.files;
                contarArchivos(input);
            }
        });
    });

    function iniciarLista() {
        var tabla = document.getElementById('result_list');
        if (tabla) {
            // Encabezados de columnas numéricas a la derecha, como sus celdas
            var filas = tabla.querySelectorAll('tbody tr');
            tabla.querySelectorAll('thead th').forEach(function (th, i) {
                for (var r = 0; r < filas.length; r++) {
                    var celda = filas[r].children[i];
                    if (celda && celda.querySelector(':scope > .qkt-num')) {
                        th.classList.add('qkt-col-num');
                        return;
                    }
                }
            });
            // Columnas de texto libre que pueden partirse en dos líneas
            var contenedor = document.querySelector('[data-qkt-texto]');
            var texto = contenedor && contenedor.getAttribute('data-qkt-texto');
            if (texto) {
                texto.split(',').filter(Boolean).forEach(function (campo) {
                    tabla.querySelectorAll('td.field-' + campo + ', th.field-' + campo).forEach(function (td) {
                        td.classList.add('qkt-col-texto');
                    });
                });
            }
        }

        // Acciones masivas: visibles solo con registros seleccionados
        var acciones = document.querySelector('.change-list-actions .actions');
        if (acciones) {
            var sincronizar = function () {
                var n = document.querySelectorAll('input.action-select:checked').length;
                acciones.classList.toggle('is-visible', n > 0);
            };
            document.addEventListener('change', function (e) {
                if (e.target.matches('input.action-select, #action-toggle')) sincronizar();
            });
            sincronizar();
        }

        // list_editable: con un cambio pendiente, el botón Guardar flota a la
        // vista para que no quede escondido al final de una lista larga
        var guardar = document.querySelector('.qkt-guardar-lista');
        if (guardar && tabla) {
            var marcarPendiente = function (e) {
                if (!e.target.matches('input.action-select, #action-toggle')) {
                    guardar.classList.add('is-pendiente');
                    guardar.querySelector('.qkt-guardar-lista__aviso').hidden = false;
                }
            };
            tabla.addEventListener('change', marcarPendiente);
            tabla.addEventListener('input', marcarPendiente);
        }

        // "Más filtros"
        var boton = document.querySelector('.qkt-mas-filtros');
        var extra = document.getElementById('qkt-filtros-extra');
        if (boton && extra) {
            boton.addEventListener('click', function () {
                extra.hidden = !extra.hidden;
                boton.setAttribute('aria-expanded', String(!extra.hidden));
            });
        }

        // Filtro activo en verde + recarga al elegir un valor (antes había que
        // pulsar "Buscar" después de cada filtro)
        var $ = window.jQuery || (window.django && window.django.jQuery);
        document.querySelectorAll('.qkt-filtro select.search-filter').forEach(function (sel) {
            var marcar = function () {
                var op = sel.options[sel.selectedIndex];
                sel.closest('.qkt-filtro').classList.toggle('is-activo', !!(op && op.getAttribute('data-name')));
            };
            marcar();
            var enviar = function () {
                marcar();
                // Jazzmin asigna el `name` del select en su propio handler de
                // change; se envía en el siguiente ciclo para correr después.
                setTimeout(function () { sel.form && sel.form.submit(); }, 0);
            };
            // Solo eventos de select2 (los dispara el usuario): Jazzmin lanza un
            // `change` sintético al iniciar, que aquí provocaría un bucle de envíos.
            if ($ && $.fn.select2) { $(sel).on('select2:select', enviar); } else { sel.addEventListener('change', enviar); }
        });
        var ocultosActivos = document.querySelectorAll('#qkt-filtros-extra .qkt-filtro.is-activo').length;
        var contador = document.querySelector('.qkt-mas-filtros__n');
        if (contador && ocultosActivos) {
            contador.textContent = ocultosActivos;
            contador.hidden = false;
        }
    }

    // Listas en celular: marca el contenedor con la posición del scroll
    // (degradado de "hay más columnas" y sombra del folio fijo) y fija la
    // cabecera de la columna del folio. Estilos en qkt_ui.css, sección MÓVIL.
    function iniciarTablaMovil() {
        var tabla = document.getElementById('result_list');
        var resultados = tabla && tabla.closest('.table-responsive');
        if (!resultados) { return; }
        var contenedor = resultados.parentElement;
        contenedor.classList.add('qkt-tabla-wrap');
        var celdaFolio = tabla.querySelector('tbody th');
        if (celdaFolio) {
            var cabecera = tabla.querySelectorAll('thead th')[celdaFolio.cellIndex];
            if (cabecera) { cabecera.classList.add('qkt-col-fija'); }
        }
        function actualizar() {
            var maximo = resultados.scrollWidth - resultados.clientWidth;
            contenedor.classList.toggle('qkt-mas-derecha', resultados.scrollLeft < maximo - 1);
            contenedor.classList.toggle('qkt-mas-izquierda', resultados.scrollLeft > 1);
        }
        resultados.addEventListener('scroll', actualizar, { passive: true });
        window.addEventListener('resize', actualizar);
        actualizar();
    }

    // Generador de reportes: el periodo de arriba se copia a cada renglón. El
    // último periodo rápido elegido se recuerda en este navegador.
    function iniciarReportes() {
        var barra = document.querySelector('[data-reportes-periodo]');
        if (!barra) { return; }
        var CLAVE = 'qkt-reportes-periodo';
        var desde = barra.querySelector('[data-desde-campo]');
        var hasta = barra.querySelector('[data-hasta-campo]');
        var unidad = barra.querySelector('[data-unidad-campo]');
        var rapidos = Array.from(barra.querySelectorAll('button[data-desde]'));

        function copiar(nombre, valor) {
            document.querySelectorAll('[data-copia="' + nombre + '"]').forEach(function (el) { el.value = valor; });
        }
        function actualizar() {
            var alReves = desde.value && hasta.value && desde.value > hasta.value;
            hasta.setCustomValidity(alReves ? 'La fecha final es anterior a la inicial.' : '');
            copiar('desde', desde.value);
            copiar('hasta', hasta.value);
            if (unidad) { copiar('unidad', unidad.value); }
            document.querySelectorAll('[data-corte]').forEach(function (el) {
                el.textContent = hasta.value.split('-').reverse().join('/');
            });
            rapidos.forEach(function (b) {
                var activo = b.dataset.desde === desde.value && b.dataset.hasta === hasta.value;
                b.classList.toggle('is-activo', activo);
                b.setAttribute('aria-pressed', activo ? 'true' : 'false');
            });
        }
        function elegir(boton) {
            desde.value = boton.dataset.desde;
            hasta.value = boton.dataset.hasta;
            actualizar();
        }
        rapidos.forEach(function (b) {
            b.addEventListener('click', function () {
                elegir(b);
                try { localStorage.setItem(CLAVE, b.textContent.trim()); } catch (e) { /* sin almacenamiento */ }
            });
        });
        barra.addEventListener('change', actualizar);
        document.addEventListener('submit', function (e) {
            var usaDesde = e.target.querySelector('[data-copia="desde"]');
            var usaHasta = e.target.querySelector('[data-copia="hasta"]');
            if (usaHasta && !hasta.value || usaDesde && !(desde.checkValidity() && hasta.checkValidity())) {
                e.preventDefault();
                (desde.checkValidity() ? hasta : desde).reportValidity();
            }
        });
        var guardado = null;
        try { guardado = localStorage.getItem(CLAVE); } catch (e) { /* sin almacenamiento */ }
        var previo = rapidos.find(function (b) { return b.textContent.trim() === guardado; });
        if (previo) { elegir(previo); } else { actualizar(); }
    }

    function iniciar() {
        iniciarLista();
        iniciarTablaMovil();
        iniciarReportes();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', iniciar);
    } else {
        iniciar();
    }
})();
