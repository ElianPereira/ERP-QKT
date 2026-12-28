"""
Barrido móvil del admin (Issue #417): viewport iPhone 13 (390 px, táctil) sobre
todas las listas con registros. Falla si una tabla queda recortada sin scroll,
si la última columna es inalcanzable o si la página desborda en horizontal.

Se salta solo si no hay Playwright o Chromium (CI no los instala).
Ejecutar: python manage.py test core_erp.test_movil
"""
import glob
import os
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import NoReverseMatch, reverse

from comercial.models import Cliente, Cotizacion, ItemCotizacion
from core_erp.test_utils import login_superuser_con_totp

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

ANCHO_IPHONE = 390

# Elementos recortados a propósito (accesibilidad) o con elipsis normal.
JS_BARRIDO = """
() => {
  const ancho = window.innerWidth;
  const res = {desborde_pagina: document.documentElement.scrollWidth - ancho, tablas: []};
  const tabla = document.querySelector('#result_list');
  if (tabla) {
    let scroller = null, recortada = false;
    for (let el = tabla; el && el !== document.documentElement; el = el.parentElement) {
      const cs = getComputedStyle(el);
      const ox = cs.overflowX;
      if ((ox === 'auto' || ox === 'scroll') && el.scrollWidth > el.clientWidth + 1) { scroller = el; break; }
      if ((ox === 'hidden' || ox === 'clip') && el.scrollWidth > el.clientWidth + 1) { recortada = true; break; }
    }
    const filas = tabla.querySelectorAll('tbody tr');
    const ultima = filas.length ? filas[0].lastElementChild : null;
    let alcanza = null;
    if (scroller && ultima) {
      scroller.scrollLeft = scroller.scrollWidth;
      const r = ultima.getBoundingClientRect();
      alcanza = r.right <= ancho + 1 && r.left >= 0;
      scroller.scrollLeft = 0;
    }
    res.tablas.push({
      recortada: recortada,
      sin_scroll: !scroller && tabla.getBoundingClientRect().right > ancho + 1,
      alcanza_ultima: alcanza,
    });
  }
  return res;
}
"""

# Controles de formulario que se salen de su panel o del viewport, o que
# quedan demasiado angostos para leerse (< 120 px).
JS_CULPABLES = """
() => {
  const ancho = window.innerWidth, malos = [];
  const visibles = document.querySelectorAll(
    'form textarea, form input:not([type=hidden]):not([type=checkbox]):not([type=radio]), form select, form .select2-container, .selector');
  for (const el of visibles) {
    if (el.closest('.sr-only, .qkt-panel__cuerpo--tabla, .select2-hidden-accessible, .empty-form, .inline-related.empty-form')) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0) continue;
    const panel = el.closest('.card-body, .tab-pane');
    const limite = panel ? panel.getBoundingClientRect().right : ancho;
    const etiqueta = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + ' w=' + Math.round(r.width);
    if (r.right > Math.min(limite, ancho) + 1) malos.push('desborda ' + etiqueta);
    else if (el.classList.contains('select2-container') && r.width < 120) malos.push('angosto ' + etiqueta);
  }
  return malos.slice(0, 6);
}
"""

# Elementos que sobresalen del viewport fuera de un scroller (auto/scroll).
JS_SOBRESALEN = """
() => {
  const ancho = window.innerWidth, malos = [];
  for (const el of document.body.querySelectorAll('main *, .content-wrapper *')) {
    if (el.closest('.sr-only, .select2-container--open, .select2-hidden-accessible')) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.right <= ancho + 1) continue;
    let ok = false;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const ox = getComputedStyle(p).overflowX;
      if (ox === 'auto' || ox === 'scroll') { ok = true; break; }
    }
    if (!ok && getComputedStyle(el).position !== 'fixed') {
      malos.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + '.' + String(el.className).split(' ')[0] + ' r=' + Math.round(r.right));
    }
  }
  return malos.slice(0, 5);
}
"""


def _ruta_chromium():
    ruta = os.environ.get('PLAYWRIGHT_CHROMIUM_PATH')
    if ruta:
        return ruta
    for patron in ('/opt/pw-browsers/chromium-*/chrome-linux/chrome', '/opt/pw-browsers/chromium'):
        encontrados = sorted(glob.glob(patron))
        if encontrados:
            return encontrados[-1]
    return None


class MovilBase(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            from unittest import SkipTest
            raise SkipTest('Playwright no está instalado')
        # Playwright síncrono deja un event loop activo en el hilo y Django
        # lo toma por contexto async al limpiar la BD entre tests.
        os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
        super().setUpClass()
        cls._pw = sync_playwright().start()
        try:
            cls._browser = cls._pw.chromium.launch(executable_path=_ruta_chromium())
        except Exception as exc:
            cls._pw.stop()
            super().tearDownClass()
            from unittest import SkipTest
            raise SkipTest(f'Sin Chromium disponible: {exc}')

    @classmethod
    def tearDownClass(cls):
        cls._browser.close()
        cls._pw.stop()
        super().tearDownClass()

    def setUp(self):
        usuario = get_user_model().objects.create_superuser('movil', 'movil@example.com', 'x' * 20)
        cliente = Cliente.objects.create(nombre='Cliente Móvil', tipo_persona='FISICA', telefono='9991234567')
        for i in range(3):
            cot = Cotizacion.objects.create(
                cliente=cliente, nombre_evento=f'Evento móvil {i}',
                fecha_evento=date.today() + timedelta(days=60 + i), incluye_refrescos=False,
            )
            ItemCotizacion.objects.create(
                cotizacion=cot, descripcion='Servicio', cantidad=1, precio_unitario=10000,
            )
        self.cotizacion = cot
        django_client = Client()
        login_superuser_con_totp(django_client, usuario)
        self.ctx = self._browser.new_context(**self._pw.devices['iPhone 13'])
        self.ctx.add_cookies([{
            'name': 'sessionid', 'value': django_client.cookies['sessionid'].value,
            'url': self.live_server_url,
        }])
        self.page = self.ctx.new_page()

    def tearDown(self):
        self.ctx.close()

    def barrer(self, ruta):
        self.page.goto(self.live_server_url + ruta)
        self.page.wait_for_load_state('networkidle')
        return self.page.evaluate(JS_BARRIDO)


def urls_de_listas():
    urls = []
    for modelo in admin.site._registry:
        nombre = f'admin:{modelo._meta.app_label}_{modelo._meta.model_name}_changelist'
        try:
            urls.append(reverse(nombre))
        except NoReverseMatch:
            continue
    return sorted(urls)


class ListasMovilTest(MovilBase):
    def test_todas_las_listas_se_deslizan_hasta_la_ultima_columna(self):
        problemas = []
        for ruta in urls_de_listas():
            res = self.barrer(ruta)
            for t in res['tablas']:
                if t['recortada'] or t['sin_scroll'] or t['alcanza_ultima'] is False:
                    problemas.append(f'{ruta}: {t}')
        self.assertEqual(problemas, [], 'Listas recortadas en móvil:\n' + '\n'.join(problemas))

    def test_escritorio_no_agrega_scroll_ni_pierde_el_redondeo(self):
        self.page.set_viewport_size({'width': 1440, 'height': 900})
        self.page.goto(self.live_server_url + reverse('admin:comercial_cotizacion_changelist'))
        datos = self.page.evaluate("""() => {
          const c = document.querySelector('#result_list').closest('.table-responsive');
          const cs = getComputedStyle(c);
          return {sw: c.scrollWidth, cw: c.clientWidth, desborda: c.scrollWidth > c.clientWidth + 1, radio: cs.borderTopLeftRadius};
        }""")
        self.assertFalse(datos['desborda'], datos)
        self.assertNotEqual(datos['radio'], '0px')


class FlujoCotizacionMovilTest(MovilBase):
    """Desde el celular: lista de Cotizaciones, íconos de acción y menú «⋯»
    con el dedo."""

    def setUp(self):
        super().setUp()
        self.page.goto(self.live_server_url + reverse('admin:comercial_cotizacion_changelist'))
        self.page.wait_for_load_state('networkidle')

    def test_iconos_de_accion_tienen_area_tactil(self):
        chicos = self.page.evaluate("""() => [...document.querySelectorAll('#result_list .qkt-btn--icono')]
            .map(e => e.getBoundingClientRect()).filter(r => r.width < 43.5 || r.height < 43.5).length""")
        self.assertEqual(chicos, 0)

    def test_menu_mas_acciones_abre_dentro_de_pantalla_y_cierra_al_tocar_fuera(self):
        resumen = self.page.locator('details.qkt-menu > summary').first
        resumen.tap()
        panel = self.page.locator('details.qkt-menu[open] .qkt-menu__panel').first
        panel.wait_for(state='visible')
        caja = panel.bounding_box()
        alto = self.page.evaluate('window.innerHeight')
        self.assertGreaterEqual(caja['x'], 0)
        self.assertLessEqual(caja['x'] + caja['width'], ANCHO_IPHONE + 1)
        self.assertGreaterEqual(caja['y'], 0)
        self.assertLessEqual(caja['y'] + caja['height'], alto + 1)
        self.page.touchscreen.tap(385, 130)
        self.assertEqual(self.page.locator('details.qkt-menu[open]').count(), 0)

    def test_tocar_el_folio_abre_la_cotizacion(self):
        self.page.locator('#result_list tbody th a').first.tap()
        self.page.wait_for_url('**/change/')
        self.assertIn('/change/', self.page.url)


class MenuLateralMovilTest(MovilBase):
    def test_menu_lateral_abre_cabe_y_enlaza(self):
        self.barrer('/admin/')
        self.page.locator('a[data-lte-toggle="sidebar"]').first.tap()
        lateral = self.page.locator('aside.main-sidebar, aside.app-sidebar').first
        self.page.wait_for_timeout(500)
        caja = lateral.bounding_box()
        self.assertGreaterEqual(caja['x'], -1)
        self.assertLessEqual(caja['x'] + caja['width'], ANCHO_IPHONE + 1)
        enlaces = self.page.locator('aside .nav-link:visible')
        self.assertGreater(enlaces.count(), 0)
        destino = self.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        self.assertTrue(destino)
        if os.environ.get('MOVIL_CAPTURAS'):
            self.page.screenshot(path=os.environ['MOVIL_CAPTURAS'] + '/menu_lateral.png')


class PaginasMovilTest(MovilBase):
    """Ninguna pantalla desborda la página en horizontal (formularios,
    altas y páginas propias)."""

    def _rutas(self):
        rutas = []
        for modelo, model_admin in admin.site._registry.items():
            if not model_admin.has_add_permission(self._peticion()):
                continue
            nombre = f'admin:{modelo._meta.app_label}_{modelo._meta.model_name}_add'
            try:
                rutas.append(reverse(nombre))
            except NoReverseMatch:
                continue
        rutas.append(reverse('admin:comercial_cotizacion_change', args=[self.cotizacion.pk]))
        return sorted(rutas)

    def _peticion(self):
        from django.test import RequestFactory
        peticion = RequestFactory().get('/')
        peticion.user = get_user_model().objects.get(username='movil')
        return peticion

    def test_ninguna_pantalla_desborda(self):
        problemas = []
        for ruta in self._rutas():
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES)
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Páginas que desbordan en móvil:\n' + '\n'.join(problemas))

    def test_pestañas_del_formulario_ocupan_un_renglon(self):
        self.barrer(reverse('admin:comercial_cotizacion_change', args=[self.cotizacion.pk]))
        alto = self.page.evaluate("document.querySelector('.nav-tabs').getBoundingClientRect().height")
        self.assertLess(alto, 60)

    def test_directorio_de_responsables_no_desborda(self):
        from comunicacion.models import Responsable
        resp = Responsable.objects.create(rol='DIRECCION', nombre='Dirección móvil', telefono_wa='525555550011',
                                          telefono_pendiente='525555550012')
        problemas = []
        for ruta in (reverse('admin:comunicacion_responsable_changelist'),
                     reverse('admin:comunicacion_responsable_change', args=[resp.pk])):
            res = self.barrer(ruta)
            # Los filtros de las listas (select2 en dos columnas) ya los barre
            # ListasMovilTest; aquí solo importa el formulario.
            culpables = self.page.evaluate(JS_CULPABLES) if '/change/' in ruta else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Responsables desborda en móvil:\n' + '\n'.join(problemas))

    def test_horarios_y_visitas_no_desbordan(self):
        from datetime import time, timedelta

        from django.utils import timezone

        from comunicacion.models import HorarioVisita, Visita
        horario = HorarioVisita.objects.create(dia_semana=1, hora_inicio=time(16, 0), hora_fin=time(18, 0))
        visita = Visita.objects.create(nombre='Visitante móvil', telefono='525555550021',
                                       inicio=timezone.now() + timedelta(days=3))
        problemas = []
        for ruta in (reverse('admin:comunicacion_horariovisita_changelist'),
                     reverse('admin:comunicacion_horariovisita_change', args=[horario.pk]),
                     reverse('admin:comunicacion_visita_changelist'),
                     reverse('admin:comunicacion_visita_change', args=[visita.pk])):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES) if '/change/' in ruta else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Horarios/Visitas desbordan en móvil:\n' + '\n'.join(problemas))

    def test_pantallas_de_ventas_no_desbordan(self):
        """Alta de visita (la usa la vendedora desde el celular), cotización, expediente y condiciones."""
        from nomina.models import CondicionesPago, Empleado
        ana = Empleado.objects.create(nombre='Ana Móvil', puesto='VENTAS')
        condiciones = CondicionesPago.objects.create(empleado=ana, vigente_desde=date.today())
        problemas = []
        for ruta in (reverse('admin:comunicacion_visita_add'),
                     reverse('admin:comercial_cotizacion_change', args=[self.cotizacion.pk]),
                     reverse('admin:nomina_empleado_change', args=[ana.pk]),
                     reverse('admin:nomina_condicionespago_changelist'),
                     reverse('admin:nomina_condicionespago_change', args=[condiciones.pk])):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES) if ('/change/' in ruta or '/add/' in ruta) else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Pantallas de ventas desbordan en móvil:\n' + '\n'.join(problemas))

    def test_pantallas_de_cortes_y_entregas_no_desbordan(self):
        """Cortes de comisiones (los revisa Dirección desde el celular), su pantalla de pago, entregas y comisiones."""
        from decimal import Decimal

        from nomina.models import Empleado
        from ventas.models import CorteComision, MovimientoComision
        ana = Empleado.objects.create(nombre='Ana Cortes Móvil', puesto='VENTAS')
        MovimientoComision.objects.create(vendedor=ana, tipo='CONTRATACION', monto=Decimal('500.00'),
                                          fecha=date.today(), clave_idempotencia='movil:1')
        corte = CorteComision.objects.create(vendedor=ana, tipo='COMISIONES', desde=date.today(), hasta=date.today(),
                                             bruto=Decimal('500.00'), total=Decimal('500.00'), estado='APROBADO')
        problemas = []
        for ruta in (reverse('admin:ventas_cortecomision_changelist'),
                     reverse('admin:ventas_cortecomision_change', args=[corte.pk]),
                     reverse('admin:ventas_movimientocomision_changelist'),
                     reverse('admin:ventas_comisioncontratacion_changelist'),
                     reverse('admin:ventas_entregaefectivo_changelist'),
                     reverse('admin:ventas_entregaefectivo_add')):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES) if ('/change/' in ruta or '/add/' in ruta) else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Cortes/Entregas desbordan en móvil:\n' + '\n'.join(problemas))

    def test_tablero_y_mis_comisiones_no_desbordan(self):
        """Tablero «Ventas» (Dirección) y «Mis comisiones» (ella trabaja desde el celular), con datos reales."""
        from decimal import Decimal

        from nomina.models import Empleado
        from ventas.models import MovimientoComision
        usuario = get_user_model().objects.get(username='movil')
        ana = Empleado.objects.create(nombre='Ana Tablero Móvil con un nombre largo', puesto='VENTAS')
        Empleado.objects.filter(pk=ana.pk).update(usuario=usuario)
        MovimientoComision.objects.create(vendedor=ana, tipo='CONTRATACION', monto=Decimal('500.00'),
                                          fecha=date.today(), clave_idempotencia='movil:tablero')
        problemas = []
        for ruta in (reverse('ventas:tablero'), reverse('ventas:mis_comisiones')):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES)
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Tablero/Mis comisiones desbordan en móvil:\n' + '\n'.join(problemas))

    def test_bandeja_de_pendientes_no_desborda(self):
        from django.utils import timezone

        from comunicacion.models import Pendiente
        pend = Pendiente.objects.create(
            titulo='WhatsApp: un cliente con un nombre bastante largo necesita atención', rol='ENCARGADO',
            tipo='PASE_HUMANO', severidad='URGENTE', detalle='Motivo: quiere negociar el precio del evento.',
            vence_en=timezone.now() - timedelta(hours=1))
        problemas = []
        for ruta in (reverse('admin:comunicacion_pendiente_changelist'),
                     reverse('admin:comunicacion_pendiente_change', args=[pend.pk])):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES) if '/change/' in ruta else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Pendientes desborda en móvil:\n' + '\n'.join(problemas))

    def test_bitacora_de_ordenes_por_whatsapp_no_desborda(self):
        from comercial.models import AccionWhatsApp
        orden = AccionWhatsApp.objects.create(
            telefono='525555550012', rol='DIRECCION', tipo='DEVOLUCION_DEPOSITO', estado='CONFIRMADA',
            monto=Decimal('1160.00'), resumen='Registrar la devolución del depósito en garantía ' * 3,
            resultado='Listo: registré la devolución. ' * 4)
        problemas = []
        for ruta in (reverse('admin:comercial_accionwhatsapp_changelist'),
                     reverse('admin:comercial_accionwhatsapp_change', args=[orden.pk])):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES) if '/change/' in ruta else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Órdenes desborda en móvil:\n' + '\n'.join(problemas))

    def test_hallazgos_y_aprobaciones_no_desbordan(self):
        from datetime import date
        from decimal import Decimal

        from comunicacion.models import Hallazgo
        from nomina.models import AprobacionNomina
        hallazgo = Hallazgo.objects.create(
            clave='movil:1', tipo='MARGEN', titulo='«Producto con un nombre bastante largo» se vende con margen negativo',
            detalle='Precio base $50.00 contra costo $100.00 (sin IVA). ' * 3)
        aprobacion = AprobacionNomina.objects.create(
            semana_inicio=date(2026, 10, 19), semana_fin=date(2026, 10, 25), total=Decimal('2300.75'), recibos=2)
        problemas = []
        for ruta in (reverse('admin:comunicacion_hallazgo_changelist'),
                     reverse('admin:comunicacion_hallazgo_change', args=[hallazgo.pk]),
                     reverse('admin:nomina_aprobacionnomina_changelist'),
                     reverse('admin:nomina_aprobacionnomina_change', args=[aprobacion.pk])):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_CULPABLES) if '/change/' in ruta else []
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        self.assertEqual(problemas, [], 'Hallazgos/Aprobaciones desbordan en móvil:\n' + '\n'.join(problemas))

    def test_ejecuciones_y_aviso_del_programador_no_desbordan(self):
        from django.utils import timezone

        from operaciones.models import EjecucionCron
        vieja = timezone.now() - timedelta(hours=2)
        ejec = EjecucionCron.objects.create(
            tarea='sincronizar_comisiones_openpay', programada_para=vieja, inicio=vieja,
            fin=vieja + timedelta(minutes=3), estado='ERROR', error='Error largo ' * 20, salida='línea ' * 40)
        problemas = []
        for ruta in (reverse('admin:operaciones_ejecucioncron_changelist'),
                     reverse('admin:operaciones_ejecucioncron_change', args=[ejec.pk]), '/admin/'):
            res = self.barrer(ruta)
            culpables = self.page.evaluate(JS_SOBRESALEN)
            if res['desborde_pagina'] > 0 or culpables:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {culpables}")
        # El aviso de salud se ve completo dentro de los 390 px.
        caja = self.page.locator('.qkt-aviso--error').first.bounding_box()
        self.assertIsNotNone(caja)
        self.assertLessEqual(caja['x'] + caja['width'], ANCHO_IPHONE + 1)
        self.assertEqual(problemas, [], 'Ejecuciones/aviso desborda en móvil:\n' + '\n'.join(problemas))

    def test_paginas_propias_no_desbordan(self):
        from datetime import time

        from nomina.models import Empleado
        from operaciones.models import TareaProgramada
        tarea = TareaProgramada.objects.create(
            titulo_propio='Limpieza profunda de la alberca y de los vestidores', fecha=date.today(), estado_operativo='FALLIDO',
            responsable=Empleado.objects.create(nombre='Colaborador de Nombre Largo', telefono='9991234568'),
            hora_entrada=time(8), hora_limite=time(12))
        tarea.copiar_puntos(['Un punto con una explicación larga ' * 4])
        rutas = [
            '/admin/', reverse('calendario_unificado'),
            reverse('indicadores:tablero'), reverse('indicadores:plan'),
            reverse('cumplimiento:tablero'), reverse('reportes:selector'),
            reverse('operaciones:tablero'), reverse('operaciones:nueva'), reverse('operaciones:desempeno'),
            reverse('operaciones:actividad', args=[tarea.pk]),
        ]
        problemas = []
        for ruta in rutas:
            res = self.barrer(ruta)
            sobresalen = self.page.evaluate(JS_SOBRESALEN)
            if res['desborde_pagina'] > 0 or sobresalen:
                problemas.append(f"{ruta}: +{res['desborde_pagina']}px {sobresalen}")
        self.assertEqual(problemas, [], 'Páginas propias que desbordan:\n' + '\n'.join(problemas))


class CapturasMovilTest(MovilBase):
    """Capturas de Cotizaciones (lista y formulario) para el PR; solo con
    MOVIL_CAPTURAS=<directorio> y el prefijo en MOVIL_PREFIJO."""

    def test_capturas_cotizaciones(self):
        destino = os.environ.get('MOVIL_CAPTURAS')
        if not destino:
            self.skipTest('MOVIL_CAPTURAS no definido')
        prefijo = os.environ.get('MOVIL_PREFIJO', 'captura')
        os.makedirs(destino, exist_ok=True)
        for nombre, ruta in (
            ('lista', reverse('admin:comercial_cotizacion_changelist')),
            ('formulario', reverse('admin:comercial_cotizacion_change', args=[self.cotizacion.pk])),
        ):
            self.barrer(ruta)
            self.page.screenshot(path=f'{destino}/{prefijo}_{nombre}.png', full_page=(nombre == 'formulario'))
            if nombre == 'lista':
                self.page.evaluate("document.querySelector('.table-responsive').scrollLeft = 9999")
                self.page.locator('#result_list').scroll_into_view_if_needed()
                self.page.screenshot(path=f'{destino}/{prefijo}_lista_derecha.png')
