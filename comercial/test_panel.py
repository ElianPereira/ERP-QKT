"""Panel de inicio (`/admin/`): qué muestra, a quién y con qué cifras."""
from datetime import date, datetime, timedelta
from datetime import timezone as tz_utc
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from comercial import services_panel as sp
from comercial.models import BloqueoFecha, Cliente, Compra, Cotizacion, Pago
from comunicacion.models import ConversacionWhatsApp, Pendiente, Visita
from core_erp.test_utils import login_superuser_con_totp

HOY = date(2027, 3, 17)   # miércoles


def cotizacion(cliente, fecha, estado='CONFIRMADA', precio='11600.00', **campos):
    cot = Cotizacion.objects.create(
        cliente=cliente, nombre_evento='Evento', fecha_evento=fecha, incluye_refrescos=False, incluye_cerveza=False,
        incluye_licor_nacional=False, incluye_licor_premium=False, incluye_cocteleria_basica=False,
        incluye_cocteleria_premium=False)
    precio = Decimal(precio)
    Cotizacion.objects.filter(pk=cot.pk).update(
        estado=estado, precio_final=precio, subtotal=(precio / Decimal('1.16')).quantize(Decimal('0.01')), **campos)
    cot.refresh_from_db()
    return cot


def pago(cot, monto, fecha, **campos):
    """Sin señales: aquí solo importa la lectura."""
    datos = {'tipo': 'INGRESO', 'concepto': 'VENTA', 'metodo': 'TRANSFERENCIA', **campos}
    return Pago.objects.bulk_create([Pago(cotizacion=cot, monto=Decimal(monto), fecha_pago=fecha, **datos)])[0]


class PanelServiciosTest(TestCase):
    def setUp(self):
        self.cliente = Cliente.objects.create(nombre='Cliente Panel')

    def test_por_cobrar_separa_lo_vencido(self):
        vencida = cotizacion(self.cliente, HOY + timedelta(days=5))
        pago(vencida, '1600', HOY)
        al_dia = cotizacion(self.cliente, HOY + timedelta(days=60))
        liquidada = cotizacion(self.cliente, HOY + timedelta(days=61))
        pago(liquidada, '11600', HOY)
        cotizacion(self.cliente, HOY + timedelta(days=62), estado='COTIZADA')
        cotizacion(self.cliente, HOY - timedelta(days=62), es_historica=True)
        r = sp.por_cobrar(HOY)
        self.assertEqual((r['total'], r['vencido'], r['ventas'], r['n_vencidas']),
                         (Decimal('21600.00'), Decimal('10000.00'), 2, 1))
        self.assertEqual(set(r['por_id']), {vencida.pk, al_dia.pk})

    def test_cobrado_neto_contra_el_mes_pasado_a_la_misma_fecha(self):
        cot = cotizacion(self.cliente, HOY + timedelta(days=60))
        pago(cot, '5000', date(2027, 3, 2))
        pago(cot, '500', date(2027, 3, 3), tipo='REEMBOLSO')
        pago(cot, '900', date(2027, 3, 4), metodo='CONDONACION')
        pago(cot, '1000', date(2027, 2, 17))
        pago(cot, '7000', date(2027, 2, 18))   # después de la misma fecha: no cuenta
        r = sp.cobrado(HOY)
        self.assertEqual((r['neto'], r['anterior'], r['diferencia']),
                         (Decimal('4500'), Decimal('1000'), Decimal('3500')))

    def test_corte_del_mes_anterior_mas_corto(self):
        self.assertEqual(sp._mismo_corte_mes_anterior(date(2027, 3, 31)), (date(2027, 2, 1), date(2027, 2, 28)))
        self.assertEqual(sp._mismo_corte_mes_anterior(date(2027, 1, 5)), (date(2026, 12, 1), date(2026, 12, 5)))

    def test_embudo_cuenta_la_contratacion_el_dia_del_primer_pago(self):
        nueva = cotizacion(self.cliente, HOY + timedelta(days=60))
        pago(nueva, '100', date(2027, 3, 5))
        anterior = cotizacion(self.cliente, HOY + timedelta(days=61))
        pago(anterior, '100', date(2027, 2, 5))
        pago(anterior, '100', date(2027, 3, 5))
        filas = {f['etiqueta']: f for f in sp.embudo(HOY, True)}
        self.assertEqual((filas['Contrataciones']['valor'], filas['Contrataciones']['anterior']), (1, 1))
        self.assertIn('Prospectos nuevos', filas)
        self.assertNotIn('Prospectos nuevos', {f['etiqueta'] for f in sp.embudo(HOY, False)})

    def test_vendido_por_mes_cruza_de_anio_y_va_sin_iva(self):
        cotizacion(self.cliente, date(2027, 11, 10))
        cotizacion(self.cliente, date(2028, 1, 10), precio='23200.00')
        filas = sp.vendido_por_mes(date(2027, 11, 5), Decimal('15000'))
        self.assertEqual([f['etiqueta'] for f in filas][:3], ['nov 2027', 'dic 2027', 'ene 2028'])
        self.assertEqual([f['monto'] for f in filas][:3], [Decimal('10000.00'), 0, Decimal('20000.00')])
        self.assertEqual([f['cubre'] for f in filas][:3], [False, False, True])
        self.assertEqual(filas[0]['ancho'], 50)

    def test_calendario(self):
        sabado = date(2027, 3, 20)
        cotizacion(self.cliente, sabado)
        cotizacion(self.cliente, sabado + timedelta(days=1), estado='COTIZADA')
        BloqueoFecha.objects.create(fecha_inicio=sabado + timedelta(days=7), fecha_fin=sabado + timedelta(days=8),
                                    motivo=BloqueoFecha._meta.get_field('motivo').choices[0][0])
        c = sp.calendario(HOY)
        dias = {d['fecha']: d for s in c['semanas'] for d in s}
        self.assertEqual(len(dias), 56)
        self.assertEqual(dias[sabado]['tono'], 'evento')
        self.assertEqual((dias[sabado + timedelta(days=1)]['tono'], dias[sabado + timedelta(days=1)]['interes']),
                         ('libre', 1))
        self.assertEqual(dias[sabado + timedelta(days=7)]['tono'], 'cerrado')
        self.assertEqual((c['vendidos'], c['libres']), (1, 13))
        self.assertEqual(c['sabado_libre'], sabado + timedelta(days=14))

    def test_este_mes_dice_lo_mismo_que_indicadores(self):
        from indicadores.services.tablero import TableroService
        cotizacion(self.cliente, date(2027, 3, 25))
        inicio = sp.mes_contra_meta(HOY)
        equilibrio = inicio.pop('equilibrio')
        completo = TableroService.generar(2027, 3, hoy=HOY)
        self.assertEqual(inicio, completo['mes'])
        self.assertEqual(equilibrio, completo['equilibrio_pesos'])
        self.assertEqual(inicio['venta'], Decimal('10000.00'))

    def test_un_bloque_que_falla_no_tumba_el_panel(self):
        su = User(is_superuser=True, is_active=True, username='x')
        with patch.object(sp, 'cobrado', side_effect=ValueError, __name__='cobrado'), \
             self.assertLogs('comercial.services_panel', 'ERROR'):
            panel = sp.armar_panel(su, HOY)
        self.assertIsNone(panel['cobrado'])
        self.assertIsNotNone(panel['por_cobrar'])


class PanelVistaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('crear_grupos_permisos', verbosity=0)
        cls.cliente = Cliente.objects.create(nombre='<b>Cliente</b> Panel')
        cls.hoy = timezone.localdate()
        cotizacion(cls.cliente, cls.hoy + timedelta(days=5))
        ConversacionWhatsApp.objects.create(telefono='529990000001', requiere_humano=True)
        Pendiente.objects.create(titulo='Algo', rol='DIRECCION', severidad='URGENTE',
                                 vence_en=timezone.now() + timedelta(hours=2))
        Visita.objects.create(nombre='Visitante', telefono='529990000002', inicio=timezone.now() + timedelta(days=3))
        Compra.objects.create(fecha_emision=cls.hoy, total=Decimal('250.00'))

    def _entrar(self, grupo=None):
        if grupo == 'DIRECCION':
            su = User.objects.create_superuser('dir', 'd@x.mx', 'clave-larga-1')
            login_superuser_con_totp(self.client, su)
        else:
            u = User.objects.create_user('u', password='clave-larga-1', is_staff=True)
            if grupo:
                u.groups.add(Group.objects.get(name=grupo))
            self.client.force_login(u)
        with self.assertNoLogs('comercial.services_panel', 'ERROR'):
            r = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(r.status_code, 200)
        return r, {a['titulo'] for a in r.context['panel']['atencion']}

    def test_direccion_ve_todo(self):
        r, avisos = self._entrar('DIRECCION')
        for bloque in ('mes', 'cobrado', 'por_cobrar', 'disponible', 'embudo', 'agenda', 'calendario', 'adelante'):
            self.assertIsNotNone(r.context['panel'][bloque], bloque)
        self.assertLessEqual({'Pendientes en la bandeja', 'Chats que esperan a una persona', 'Visitas por confirmar',
                              'Saldos con la fecha límite vencida', 'Compras sin clasificar'}, avisos)
        self.assertContains(r, '&lt;b&gt;Cliente&lt;/b&gt;')
        self.assertContains(r, 'Debe $11,600.00')
        tonos = [a['tono'] for a in r.context['panel']['atencion']]
        self.assertEqual(tonos, sorted(tonos, key=sp.ORDEN_TONO.get))

    def test_cada_enlace_de_por_atender_abre(self):
        r, _ = self._entrar('DIRECCION')
        panel = r.context['panel']
        urls = {a['url'] for a in panel['atencion']} | {f['url'] for f in panel['embudo']}
        urls |= {d['url'] for s in panel['calendario']['semanas'] for d in s if d['url']}
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_vendedor_sin_dinero(self):
        r, avisos = self._entrar('Ventas')
        for bloque in ('mes', 'cobrado', 'por_cobrar', 'disponible', 'embudo', 'adelante'):
            self.assertIsNone(r.context['panel'][bloque], bloque)
        self.assertEqual(avisos, {'Chats que esperan a una persona', 'Visitas por confirmar'})
        self.assertNotContains(r, '$')
        self.assertContains(r, 'Agenda')

    def test_encargado_ve_cobranza_pero_no_utilidad_ni_bancos(self):
        r, avisos = self._entrar('Encargado')
        panel = r.context['panel']
        self.assertIsNotNone(panel['por_cobrar'])
        self.assertIsNone(panel['mes'])
        self.assertIsNone(panel['disponible'])
        self.assertIn('Saldos con la fecha límite vencida', avisos)

    def test_contador_ve_bancos_y_no_agenda(self):
        r, _ = self._entrar('Contabilidad')
        self.assertIsNotNone(r.context['panel']['disponible'])
        self.assertIsNone(r.context['panel']['agenda'])

    def test_sin_permisos_no_ve_datos(self):
        r, avisos = self._entrar()
        self.assertEqual(avisos, set())
        self.assertFalse(r.context['panel']['con_indicadores'])
        self.assertContains(r, 'Todo al día')

    def test_usa_la_fecha_de_merida(self):
        """A las 00:30 UTC del 1 de agosto en Mérida sigue siendo 31 de julio."""
        with patch('django.utils.timezone.now', return_value=datetime(2026, 8, 1, 0, 30, tzinfo=tz_utc.utc)):
            self.assertEqual(sp.armar_panel(User(username='x', is_superuser=True))['hoy'], date(2026, 7, 31))

    def test_la_solicitud_manual_de_factura_se_retiro(self):
        with self.assertRaises(NoReverseMatch):
            reverse('crear_solicitud')
