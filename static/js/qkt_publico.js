/* Menú de las páginas públicas (catálogo): mismo comportamiento que el de la landing. */
(function () {
  var nb = document.getElementById('nb');
  var mb = document.getElementById('mb'), mn = document.getElementById('mn'), mc = document.getElementById('mc');
  if (!nb || !mb || !mn || !mc) return;
  window.addEventListener('scroll', function () { nb.classList.toggle('scrolled', window.scrollY > 60); });
  function menuMovil(abrir) {
    mn.classList.toggle('open', abrir);
    mb.setAttribute('aria-expanded', abrir ? 'true' : 'false');
    (abrir ? mc : mb).focus();
  }
  mb.addEventListener('click', function () { menuMovil(true); });
  mc.addEventListener('click', function () { menuMovil(false); });
  mn.querySelectorAll('a').forEach(function (l) { l.addEventListener('click', function () { menuMovil(false); }); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && mn.classList.contains('open')) menuMovil(false); });
})();
