/* Chat de WhatsApp del admin (Comunicación → Conversaciones).
   Baja al último mensaje y la caja crece con el texto. En laptop Enter envía
   (Shift+Enter salto de línea) y Esc vuelve a la lista; en el celular Enter es
   salto de línea y se envía con el botón, como en WhatsApp. Cada 15 s trae los
   mensajes nuevos sin recargar. */
(function () {
    'use strict';
    // El chat ocupa exactamente lo que queda de pantalla debajo de la barra del
    // ERP (y de un aviso, si lo hay): sin doble scroll en laptop ni en celular.
    var chat = document.querySelector('.qkt-chat');
    function ajustarAlto() {
        if (!chat) { return; }
        var alto = (window.visualViewport ? window.visualViewport.height : window.innerHeight);
        var arriba = chat.getBoundingClientRect().top + window.scrollY;
        var abajo = window.innerWidth < 768 ? 0 : 12;
        chat.style.height = Math.max(360, Math.floor(alto - arriba - abajo)) + 'px';
    }
    ajustarAlto();
    window.addEventListener('resize', ajustarAlto);
    window.addEventListener('orientationchange', ajustarAlto);

    var lista = document.getElementById('qkt-chat-mensajes');
    if (!lista) { return; }

    function alFinal() { lista.scrollTop = lista.scrollHeight; }
    function cercaDelFinal() { return lista.scrollHeight - lista.scrollTop - lista.clientHeight < 120; }
    function ultimoId() {
        var b = lista.querySelectorAll('[data-id]');
        return b.length ? b[b.length - 1].getAttribute('data-id') : '';
    }
    alFinal();

    // Los avisos de éxito («Kooxi en pausa…») ya se ven en la barra de estado del
    // chat: se quitan solos para devolverle la pantalla a la conversación.
    setTimeout(function () {
        document.querySelectorAll('.alert-success, .alert-info').forEach(function (a) { a.remove(); });
        ajustarAlto();
    }, 4000);

    var form = document.getElementById('qkt-chat-escribir');
    if (form) {
        var caja = form.querySelector('textarea');
        var boton = form.querySelector('button[type=submit]');
        var crecer = function () {
            caja.style.height = 'auto';
            caja.style.height = Math.min(caja.scrollHeight, 160) + 'px';
        };
        caja.addEventListener('input', crecer);
        var tactil = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
        caja.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && form.dataset.volver) { window.location.href = form.dataset.volver; return; }
            if (!tactil && e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                e.preventDefault();
                if (caja.value.trim()) { form.requestSubmit ? form.requestSubmit() : form.submit(); }
            }
        });
        form.addEventListener('submit', function (e) {
            if (!caja.value.trim()) { e.preventDefault(); return; }
            boton.disabled = true;
        });
        // En el celular no se abre el teclado solo: taparía la conversación al entrar.
        if (!tactil) { caja.focus(); }
        // Al abrirse el teclado del celular la pantalla se encoge: mantener a la vista lo último.
        if (window.visualViewport) {
            window.visualViewport.addEventListener('resize', function () {
                if (document.activeElement === caja) { alFinal(); }
            });
        }
    }

    var url = lista.getAttribute('data-url');
    if (!url || !window.fetch) { return; }
    setInterval(function () {
        if (document.hidden) { return; }
        fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (r) { return r.ok ? r.text() : null; })
            .then(function (html) {
                if (html === null) { return; }
                var tmp = document.createElement('div');
                tmp.innerHTML = html;
                var nuevos = tmp.querySelectorAll('[data-id]');
                var nuevoUltimo = nuevos.length ? nuevos[nuevos.length - 1].getAttribute('data-id') : '';
                if (nuevoUltimo === ultimoId()) { return; }
                var bajar = cercaDelFinal();
                lista.innerHTML = html;
                if (bajar) { alFinal(); }
            })
            .catch(function () {});
    }, 15000);
}());
