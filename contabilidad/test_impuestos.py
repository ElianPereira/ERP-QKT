"""Declaraciones de impuestos: lectura del acuse, avisos, vencimientos, línea nueva, pago y póliza."""
import base64
import io
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from comunicacion.models import Pendiente, Responsable
from core_erp.test_utils import login_superuser_con_totp
from facturacion.models import ConfiguracionContador

from . import services_acuses, services_impuestos
from .models import (
    ConfiguracionContable,
    CuentaBancaria,
    CuentaContable,
    DeclaracionImpuesto,
    EstadoCuentaBancario,
    LineaCaptura,
    MovimientoEstadoCuenta,
    Poliza,
)

D = Decimal
TEL_DIRECCION = '525511112222'
TEL_AJENO = '525533334444'
RFC = 'PECE010202IA0'
LINEA = '04268YQV660051976282'
STORAGES = {'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
            'privado': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}


def _png_codigo(texto):
    import numpy as np
    import zxingcpp
    from PIL import Image
    imagen = Image.fromarray(np.array(zxingcpp.create_barcode(texto, zxingcpp.BarcodeFormat.Code128).to_image(scale=3)))
    salida = io.BytesIO()
    imagen.save(salida, format='PNG')
    return salida.getvalue()


def _grupos(linea):
    return ' '.join(linea[i:i + 4] for i in range(0, 20, 4))


def pdf_acuse(*, rfc=RFC, linea=LINEA, importe=42, codigo=None, operacion='262490318003', tipo='Normal',
              mes='Noviembre', vencimiento='18/12/2026', vigencia='21/12/2026', isr=42, iva_favor=2383,
              documento='acuse'):
    """Acuse sintético con texto (como el PDF que descarga el SAT) y su código de barras."""
    from weasyprint import HTML
    codigo = codigo if codigo is not None else f'{linea} {importe}'
    png = base64.b64encode(_png_codigo(codigo)).decode()
    if documento == 'acuse':
        cuerpo = f"""
        <p>ACUSE DE RECIBO</p><p>DECLARACIÓN PROVISIONAL O DEFINITIVA DE IMPUESTOS FEDERALES</p>
        <p>RFC: {rfc}</p><p>Tipo de declaración: {tipo}</p><p>Periodicidad: Mensual</p>
        <p>Período de la declaración: {mes}</p><p>Ejercicio: 2026</p>
        <p>Fecha y hora de presentación: 15/12/2026 17:39</p><p>Vencimiento Obligación: {vencimiento}</p>
        <p>Número de operación: {operacion}</p>
        <p>Concepto de pago 1: ISR simplificado de confianza. Personas físicas</p>
        <p>A cargo: {isr}</p><p>Cantidad a cargo: {isr}</p><p>Cantidad a pagar: {isr}</p>
        <p>Concepto de pago 2: IVA simplificado de confianza</p>
        <p>A favor: {iva_favor:,}</p><p>Cantidad a cargo: 0</p><p>Cantidad a pagar: 0</p>"""
    else:
        cuerpo = f"""<p>FORMATO PARA PAGO DE CONTRIBUCIONES FEDERALES</p><p>RFC: {rfc}</p>
        <p>Período de la declaración: {mes}</p><p>Ejercicio: 2026</p>"""
    html = f"""<html><body>{cuerpo}
        <p>Línea de Captura: {_grupos(linea)}</p><p>Importe total a pagar: ${importe}</p>
        <p>Vigente hasta: {vigencia}</p><img src="data:image/png;base64,{png}" style="width:12cm"></body></html>"""
    return HTML(string=html).write_pdf()


def pdf_imagen(codigo=f'{LINEA} 42'):
    """Acuse impreso como imagen («Microsoft Print to PDF»): sin texto, solo el código de barras."""
    from PIL import Image
    imagen = Image.open(io.BytesIO(_png_codigo(codigo))).convert('RGB')
    lienzo = Image.new('RGB', (1700, 2200), 'white')
    lienzo.paste(imagen, (100, 1200))
    salida = io.BytesIO()
    lienzo.save(salida, format='PDF')
    return salida.getvalue()


DATOS_IA = {
    'tipo_documento': 'ACUSE', 'rfc': RFC, 'ejercicio': '2026', 'periodo': 'Noviembre', 'periodicidad': 'Mensual',
    'tipo_declaracion': 'NORMAL', 'numero_operacion': '262490318003', 'fecha_presentacion': '2026-12-15 17:39',
    'vencimiento_obligacion': '2026-12-18', 'linea_captura': '0426 8YQV 6600 5197 6282',
    'importe_total_a_pagar': '42', 'vigente_hasta': '2026-12-21',
    'conceptos': [
        {'concepto': 'ISR simplificado de confianza. Personas físicas', 'a_cargo': '42', 'a_favor': '',
         'cantidad_a_pagar': '42'},
        {'concepto': 'IVA simplificado de confianza', 'a_cargo': '', 'a_favor': '2,383', 'cantidad_a_pagar': '0'},
    ],
}


@override_settings(STORAGES=STORAGES, ERP_PORTAL_URL='https://erp.test')
class ImpuestosBase(TestCase):
    def setUp(self):
        Responsable.objects.create(rol='DIRECCION', nombre='Dir', telefono_wa=TEL_DIRECCION)
        self.banco = CuentaContable.objects.get(codigo_sat='102.02.01')
        from .models import UnidadNegocio
        self.cuenta = CuentaBancaria.objects.create(nombre='BBVA', banco='BBVA', clabe='012345678901234569',
                                                    cuenta_contable=self.banco,
                                                    unidad_negocio=UnidadNegocio.objects.get(clave='QUINTA'))
        p = patch('comunicacion.services_pendientes._enviar_aviso')
        self.enviar_aviso = p.start()
        self.addCleanup(p.stop)
        p2 = patch('comunicacion.services.enviar_whatsapp')
        p2.start()
        self.addCleanup(p2.stop)

    def registrar(self, contenido=None, **kwargs):
        return services_impuestos.registrar_documento(contenido or pdf_acuse(), **kwargs)


class LecturaTest(ImpuestosBase):
    def test_acuse_con_texto_queda_por_pagar(self):
        r = self.registrar()
        decl = r.declaracion
        self.assertTrue(r.nueva)
        self.assertEqual(decl.estado, 'POR_PAGAR', decl.motivo_revision)
        self.assertEqual((decl.ejercicio, decl.mes, decl.tipo), (2026, 11, 'NORMAL'))
        self.assertEqual(decl.vencimiento, date(2026, 12, 18))
        self.assertEqual(decl.importe_a_pagar, D('42.00'))
        self.assertEqual(decl.lectura['fuente'], 'TEXTO')
        conceptos = {c.impuesto: c for c in decl.conceptos.all()}
        self.assertEqual(conceptos['ISR_RESICO'].a_pagar, D('42.00'))
        self.assertEqual(conceptos['IVA'].a_favor, D('2383.00'))
        linea = decl.linea_vigente
        self.assertEqual((linea.linea, linea.importe, linea.vigencia), (LINEA, D('42.00'), date(2026, 12, 21)))
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia__startswith=f'impuesto:{decl.pk}:pagar').exists())
        aviso = self.enviar_aviso.call_args.args[1]
        self.assertIn('0426 8YQV 6600 5197 6282', aviso.texto())
        self.assertEqual(self.enviar_aviso.call_args.kwargs['botones'], [(f'imp:{decl.pk}:ok', 'Ya la pagué')])

    def test_el_mismo_acuse_no_se_registra_dos_veces(self):
        primero = self.registrar().declaracion
        segundo = self.registrar()
        self.assertFalse(segundo.nueva)
        self.assertEqual(segundo.declaracion, primero)
        self.assertEqual(DeclaracionImpuesto.objects.count(), 1)

    def test_codigo_de_barras_distinto_deja_por_revisar(self):
        decl = self.registrar(pdf_acuse(codigo='04268YQV660051976283 42')).declaracion
        self.assertEqual(decl.estado, 'POR_REVISAR')
        self.assertIn('código de barras', decl.motivo_revision)
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia=f'impuesto:{decl.pk}:revisar').exists())
        # El pendiente urgente avisa el motivo, nunca la línea dudosa ni el botón de pago.
        for llamada in self.enviar_aviso.call_args_list:
            self.assertNotIn('0426 8YQV', llamada.args[1].texto())
            self.assertNotIn('imp:', str(llamada.kwargs.get('botones')))

    def test_rfc_ajeno_deja_por_revisar(self):
        decl = self.registrar(pdf_acuse(rfc='XAXX010101000')).declaracion
        self.assertEqual(decl.estado, 'POR_REVISAR')
        self.assertIn('RFC', decl.motivo_revision)

    @override_settings(ANTHROPIC_API_KEY_KOOXI='llave')
    def test_pdf_de_imagen_se_lee_con_ia_y_se_valida_con_el_codigo(self):
        with patch.object(services_acuses, 'leer_con_ia', return_value=services_acuses.desde_ia(DATOS_IA)):
            decl = self.registrar(pdf_imagen()).declaracion
        self.assertEqual(decl.estado, 'POR_PAGAR', decl.motivo_revision)
        self.assertEqual(decl.lectura['fuente'], 'IA')
        self.assertEqual(decl.linea_vigente.linea, LINEA)

    def test_ia_que_lee_mal_un_digito_queda_por_revisar(self):
        datos = {**DATOS_IA, 'linea_captura': '0426 8YQV 6600 5197 6288'}
        with patch.object(services_acuses, 'leer_con_ia', return_value=services_acuses.desde_ia(datos)):
            decl = self.registrar(pdf_imagen()).declaracion
        self.assertEqual(decl.estado, 'POR_REVISAR')

    @override_settings(ANTHROPIC_API_KEY_KOOXI='')
    def test_pdf_de_imagen_sin_llave_no_registra_nada(self):
        r = services_impuestos.procesar_pdf_seguro(pdf_imagen())
        self.assertIsNone(r.declaracion)
        self.assertEqual(DeclaracionImpuesto.objects.count(), 0)

    def test_sin_pago_no_crea_linea_ni_pendiente(self):
        html = pdf_acuse(isr=0, importe=0, codigo=f'{LINEA} 0')
        decl = self.registrar(html).declaracion
        # Un acuse en ceros puede traer línea en ceros; el estado manda.
        self.assertIn(decl.estado, ('SIN_PAGO', 'POR_REVISAR'))
        self.assertFalse(Pendiente.objects.filter(clave_idempotencia__startswith=f'impuesto:{decl.pk}:pagar').exists())

    def test_complementaria_sustituye_a_la_normal_sin_pagar(self):
        normal = self.registrar().declaracion
        comp = self.registrar(pdf_acuse(operacion='262490318999', tipo='Complementaria', linea='04268YQV660051970000',
                                        importe=50, isr=50)).declaracion
        normal.refresh_from_db()
        self.assertEqual(comp.tipo, 'COMPLEMENTARIA')
        self.assertEqual((normal.estado, normal.sustituida_por), ('SUSTITUIDA', comp))
        self.assertEqual(normal.lineas.get().estado, 'SUSTITUIDA')

    def test_comparacion_con_el_erp(self):
        decl = self.registrar().declaracion
        filas = {f['concepto']: f for f in decl.comparacion['filas']}
        self.assertEqual(filas['ISR RESICO a pagar']['declarado'], '42.00')
        self.assertTrue(decl.comparacion['diferencias'])  # el ERP de la prueba no tiene ingresos


class VencimientosTest(ImpuestosBase):
    def setUp(self):
        super().setUp()
        self.decl = self.registrar().declaracion
        self.enviar_aviso.reset_mock()

    def _recibida_el(self, dia):
        from datetime import datetime, time
        self.decl.lineas.update(created_at=timezone.make_aware(datetime.combine(dia, time(10, 0))))

    def test_seguimiento_a_los_3_dias_y_ultimo_aviso_un_dia_antes(self):
        self._recibida_el(date(2026, 12, 10))  # la obligación vence el 18/12
        for dia, esperado in ((date(2026, 12, 12), 0), (date(2026, 12, 13), 1), (date(2026, 12, 13), 0),
                              (date(2026, 12, 15), 0), (date(2026, 12, 17), 1), (date(2026, 12, 17), 0),
                              (date(2026, 12, 18), 0)):
            self.assertEqual(services_impuestos.revisar_vencimientos(dia)['recordatorios'], esperado, dia)

    def test_llegada_tardia_solo_recibe_el_ultimo_aviso(self):
        self._recibida_el(date(2026, 12, 15))
        self.assertEqual(services_impuestos.revisar_vencimientos(date(2026, 12, 16))['recordatorios'], 0)
        self.assertEqual(services_impuestos.revisar_vencimientos(date(2026, 12, 17))['recordatorios'], 1)
        self.assertEqual(services_impuestos.revisar_vencimientos(date(2026, 12, 18))['recordatorios'], 0)

    def test_obligacion_vencida_con_linea_vigente_avisa_recargos(self):
        conteo = services_impuestos.revisar_vencimientos(date(2026, 12, 20))
        self.assertEqual(conteo['recargos'], 1)
        self.assertTrue(self.enviar_aviso.call_args.args[1].urgente)
        self.assertEqual(services_impuestos.revisar_vencimientos(date(2026, 12, 20))['recargos'], 0)

    def test_ultimo_dia_de_la_linea_avisa_una_vez(self):
        services_impuestos.revisar_vencimientos(date(2026, 12, 20))  # aviso de recargos
        self.enviar_aviso.reset_mock()
        self.assertEqual(services_impuestos.revisar_vencimientos(date(2026, 12, 21))['recordatorios'], 1)
        self.assertIn('último día', self.enviar_aviso.call_args.args[1].titulo)
        self.assertEqual(services_impuestos.revisar_vencimientos(date(2026, 12, 21))['recordatorios'], 0)

    def test_lista_muestra_la_vigencia_de_la_linea_como_fecha_de_pago(self):
        from unittest import mock

        from django.contrib.admin.sites import site
        from django.utils import timezone as tz

        from contabilidad.models import DeclaracionImpuesto
        admin_decl = site._registry[DeclaracionImpuesto]
        with mock.patch.object(tz, 'localdate', return_value=date(2026, 12, 20)):
            html = str(admin_decl.vencimiento_display(self.decl))
        self.assertIn('21/12/2026', html)
        self.assertIn('línea vence mañana', html)
        self.assertIn('Obligación venció el 18/12/2026', html)

    def test_linea_vencida_pide_una_nueva_al_contador(self):
        ConfiguracionContador.objects.create(nombre='Contador', email='contador@ejemplo.mx', telefono_whatsapp='5299')
        conteo = services_impuestos.revisar_vencimientos(date(2026, 12, 22))
        self.decl.refresh_from_db()
        self.assertEqual((conteo['vencidas'], self.decl.estado), (1, 'VENCIDA'))
        self.assertEqual(self.decl.lineas.get().estado, 'VENCIDA')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Línea de captura nueva', mail.outbox[0].subject)
        self.assertIn('0426 8YQV 6600 5197 6282', mail.outbox[0].body)
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia__startswith=f'impuesto:{self.decl.pk}:vencida').exists())
        services_impuestos.revisar_vencimientos(date(2026, 12, 23))
        self.assertEqual(len(mail.outbox), 1)

    def test_linea_nueva_reemplaza_a_la_vencida(self):
        services_impuestos.revisar_vencimientos(date(2026, 12, 22))
        nueva = '04268YQV660051971111'
        r = self.registrar(pdf_acuse(documento='linea', linea=nueva, importe=44, vigencia='31/12/2026'))
        self.decl.refresh_from_db()
        self.assertEqual(r.declaracion, self.decl)
        self.assertEqual(self.decl.estado, 'POR_PAGAR')
        self.assertEqual(self.decl.linea_vigente.linea, nueva)
        self.assertEqual(LineaCaptura.objects.get(linea=LINEA).estado, 'SUSTITUIDA')
        abiertos = Pendiente.objects.filter(estado='ABIERTO', clave_idempotencia__startswith=f'impuesto:{self.decl.pk}:pagar')
        self.assertEqual(abiertos.count(), 1)  # el de la línea nueva


class PagoTest(ImpuestosBase):
    def setUp(self):
        super().setUp()
        self.decl = self.registrar().declaracion

    def _renglones(self, poliza):
        return {m.cuenta.codigo_sat: m for m in poliza.movimientos.select_related('cuenta')}

    def test_pago_genera_poliza_con_isr_a_pagos_provisionales(self):
        decl = services_impuestos.registrar_pago(self.decl, fecha=date(2026, 12, 17), cuenta_bancaria=self.cuenta)
        self.assertEqual((decl.estado, decl.importe_pagado), ('PAGADA', D('42.00')))
        poliza = decl.poliza_pago
        self.assertEqual((poliza.estado, poliza.origen, poliza.tipo), ('APLICADA', 'IMPUESTOS', 'E'))
        renglones = self._renglones(poliza)
        self.assertEqual(renglones['114.01'].debe, D('42.00'))
        self.assertEqual(renglones['102.02.01'].haber, D('42.00'))
        self.assertEqual(decl.lineas.get().estado, 'PAGADA')
        self.assertFalse(Pendiente.objects.filter(object_id=decl.pk, estado='ABIERTO',
                                                  clave_idempotencia__startswith='impuesto:').exists())

    def test_el_pago_es_idempotente(self):
        services_impuestos.registrar_pago(self.decl, cuenta_bancaria=self.cuenta)
        services_impuestos.registrar_pago(self.decl, cuenta_bancaria=self.cuenta)
        self.assertEqual(Poliza.objects.filter(origen='IMPUESTOS').count(), 1)

    def test_linea_con_recargos_va_a_no_deducible(self):
        services_impuestos.revisar_vencimientos(date(2026, 12, 22))
        self.registrar(pdf_acuse(documento='linea', linea='04268YQV660051971111', importe=44, vigencia='31/12/2026'))
        decl = services_impuestos.registrar_pago(self.decl, cuenta_bancaria=self.cuenta)
        renglones = self._renglones(decl.poliza_pago)
        recargos = ConfiguracionContable.obtener_cuenta('NO_DEDUCIBLE_FINANCIERO')
        if recargos is None:
            self.assertEqual(decl.poliza_pago.estado, 'BORRADOR')
        else:
            self.assertEqual(decl.poliza_pago.estado, 'APLICADA')
            self.assertEqual(renglones[recargos.codigo_sat].debe, D('2.00'))
            self.assertEqual(renglones['102.02.01'].haber, D('44.00'))

    def test_sin_cuenta_configurada_queda_en_borrador_con_pendiente(self):
        ConfiguracionContable.objects.filter(operacion='PAGOS_PROVISIONALES_ISR').delete()
        decl = services_impuestos.registrar_pago(self.decl, cuenta_bancaria=self.cuenta)
        self.assertEqual(decl.poliza_pago.estado, 'BORRADOR')
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia=f'impuesto:{decl.pk}:poliza').exists())

    def test_boton_ya_la_pague_solo_desde_direccion(self):
        self.assertIsNone(services_impuestos.atender_boton(TEL_AJENO, f'imp:{self.decl.pk}:ok'))
        respuesta = services_impuestos.atender_boton(TEL_DIRECCION, f'imp:{self.decl.pk}:ok')
        self.assertIn('pagados', respuesta)
        self.decl.refresh_from_db()
        self.assertEqual(self.decl.estado, 'PAGADA')
        self.assertIn('ya estaba', services_impuestos.atender_boton(TEL_DIRECCION, f'imp:{self.decl.pk}:ok'))

    def _estado_con_cargo(self, descripcion, importe='42.00', dia=17):
        estado = EstadoCuentaBancario.objects.create(
            cuenta_bancaria=self.cuenta, banco='BBVA', periodo_mes=12, periodo_anio=2026, formato='PDF',
            estado='PROCESADO', fecha_corte_real=date(2026, 12, 31), saldo_inicial_estado=D('0.00'),
            saldo_final_estado=D('0.00'))
        mov = MovimientoEstadoCuenta.objects.create(estado_cuenta=estado, fecha=date(2026, 12, dia),
                                                    descripcion=descripcion, cargo=D(importe), abono=D('0'))
        return estado, mov

    def test_cargo_del_sat_en_el_estado_de_cuenta_registra_el_pago(self):
        estado, mov = self._estado_con_cargo('PAGO SAT LINEA DE CAPTURA')
        self.assertEqual(services_impuestos.asentar_pagos_desde_estado(estado), 1)
        self.decl.refresh_from_db()
        mov.refresh_from_db()
        self.assertEqual((self.decl.estado, self.decl.fecha_pago), ('PAGADA', date(2026, 12, 17)))
        self.assertEqual(mov.movimiento_contable.poliza, self.decl.poliza_pago)

    def test_cargo_sin_texto_del_sat_no_se_toma(self):
        estado, _ = self._estado_con_cargo('OXXO TIENDA 123')
        self.assertEqual(services_impuestos.asentar_pagos_desde_estado(estado), 0)

    def test_pago_por_boton_y_luego_estado_de_cuenta_no_duplica(self):
        services_impuestos.registrar_pago(self.decl, fecha=date(2026, 12, 17), cuenta_bancaria=self.cuenta)
        estado, mov = self._estado_con_cargo('PAGO SAT IMPUESTOS FEDERALES')
        from .services_estados_cuenta import emparejar_y_asentar
        emparejar_y_asentar(estado)
        mov.refresh_from_db()
        self.decl.refresh_from_db()
        self.assertEqual(mov.movimiento_contable.poliza, self.decl.poliza_pago)
        self.assertEqual(Poliza.objects.exclude(estado='CANCELADA').filter(origen__in=('IMPUESTOS', 'BANCO')).count(), 1)


@override_settings(STORAGES=STORAGES, ERP_PORTAL_URL='https://erp.test')
class AdminImpuestosTest(ImpuestosBase):
    def setUp(self):
        super().setUp()
        self.usuario = User.objects.create_superuser('dir', 'dir@ejemplo.mx', 'x')
        login_superuser_con_totp(self.client, self.usuario)

    def test_subir_acuse_y_registrar_pago(self):
        url = reverse('admin:contabilidad_declaracionimpuesto_subir')
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {'acuse': SimpleUploadedFile('acuse.pdf', pdf_acuse(), 'application/pdf')})
        decl = DeclaracionImpuesto.objects.get()
        self.assertRedirects(r, reverse('admin:contabilidad_declaracionimpuesto_change', args=[decl.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('admin:contabilidad_declaracionimpuesto_changelist')).status_code, 200)
        ficha = self.client.get(reverse('admin:contabilidad_declaracionimpuesto_change', args=[decl.pk]))
        self.assertContains(ficha, 'Registrar pago')
        pagar = reverse('admin:contabilidad_declaracionimpuesto_pagar', args=[decl.pk])
        self.assertEqual(self.client.get(pagar).status_code, 200)
        self.client.post(pagar, {'fecha': timezone.localdate().isoformat(), 'cuenta_bancaria': self.cuenta.pk})
        decl.refresh_from_db()
        self.assertEqual(decl.estado, 'PAGADA')

    def test_subir_algo_que_no_es_pdf(self):
        url = reverse('admin:contabilidad_declaracionimpuesto_subir')
        self.client.post(url, {'acuse': SimpleUploadedFile('x.pdf', b'hola', 'application/pdf')})
        self.assertEqual(DeclaracionImpuesto.objects.count(), 0)

    def test_sin_permiso_no_sube(self):
        self.client.logout()
        staff = User.objects.create_user('staff', password='x', is_staff=True)
        self.client.force_login(staff)
        r = self.client.get(reverse('admin:contabilidad_declaracionimpuesto_subir'))
        self.assertEqual(r.status_code, 403)


class ConfiguracionTest(TestCase):
    def test_migracion_crea_pagos_provisionales(self):
        cuenta = ConfiguracionContable.obtener_cuenta('PAGOS_PROVISIONALES_ISR')
        self.assertEqual((cuenta.codigo_sat, cuenta.tipo, cuenta.naturaleza), ('114.01', 'ACTIVO', 'D'))

    def test_validacion_suma_de_conceptos(self):
        lectura = services_acuses.desde_ia({**DATOS_IA, 'importe_total_a_pagar': '50'})
        lectura.codigo_barras = (LINEA, D('50'))
        self.assertTrue(any('suman' in p for p in services_acuses.validar(lectura)))

    def test_fechas_y_montos(self):
        self.assertEqual(services_acuses.monto('2,383'), D('2383.00'))
        self.assertIsNone(services_acuses.monto(''))
        self.assertEqual(services_acuses.mes_de('Noviembre'), 11)
        self.assertEqual(services_acuses.fecha('18/12/2026'), date(2026, 12, 18))
        self.assertIsInstance(services_acuses.fecha_hora('2026-12-15 17:39'), datetime)
        self.assertEqual(services_acuses.clasificar_concepto('IVA retenciones'), 'RET_IVA')
        self.assertEqual(services_acuses.clasificar_concepto('ISR retenciones por servicios profesionales'), 'RET_ISR')


def _eml(remitente='contador@ejemplo.mx', adjuntos=(('acuse.pdf', None),), message_id='<a1@ejemplo.mx>'):
    from email.message import EmailMessage
    msg = EmailMessage()
    msg['From'] = remitente
    msg['To'] = 'impuestos@quintakooxtanil.com'
    msg['Subject'] = 'Acuse IVA e ISR noviembre'
    msg['Message-ID'] = message_id
    msg.set_content('Te comparto el acuse.')
    for nombre, contenido in adjuntos:
        msg.add_attachment(contenido or pdf_acuse(), maintype='application', subtype='pdf', filename=nombre)
    return msg.as_bytes()


@override_settings(STORAGES=STORAGES, ERP_PORTAL_URL='https://erp.test', ERP_ESTADOS_CORREO_SECRET='secreto')
class CorreoBase(ImpuestosBase):
    def setUp(self):
        super().setUp()
        ConfiguracionContador.objects.create(nombre='Contador', email='contador@ejemplo.mx', telefono_whatsapp='5299')
        p = patch('contabilidad.services_impuestos_correo.verificar_firma_dkim')
        self.dkim = p.start()
        self.addCleanup(p.stop)

    def _procesar(self, raw):
        from . import services_impuestos_correo as correo
        return correo.procesar_correo(correo.registrar_correo(raw))


class CorreoImpuestosTest(CorreoBase):
    def test_correo_del_contador_registra_la_declaracion(self):
        bitacora = self._procesar(_eml())
        self.assertEqual(bitacora.resultado, 'PROCESADO', bitacora.detalle)
        decl = bitacora.declaraciones.get()
        self.assertEqual((decl.origen, decl.estado), ('CORREO', 'POR_PAGAR'))
        self.dkim.assert_called_once()

    def test_remitente_no_autorizado_se_ignora_sin_pendiente(self):
        bitacora = self._procesar(_eml(remitente='extrano@otro.mx'))
        self.assertEqual(bitacora.resultado, 'IGNORADO')
        self.assertEqual(DeclaracionImpuesto.objects.count(), 0)
        self.assertFalse(Pendiente.objects.filter(clave_idempotencia__startswith='impuesto_correo').exists())

    def test_firma_dkim_invalida_se_ignora(self):
        from .services_estados_correo import CorreoIgnorado
        self.dkim.side_effect = CorreoIgnorado("sin firma")
        bitacora = self._procesar(_eml())
        self.assertEqual(bitacora.resultado, 'IGNORADO')
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia=f'impuesto_correo:{bitacora.pk}').exists())

    def test_correo_sin_pdf(self):
        from email.message import EmailMessage
        msg = EmailMessage()
        msg['From'], msg['Subject'], msg['Message-ID'] = 'contador@ejemplo.mx', 'Hola', '<b2@ejemplo.mx>'
        msg.set_content('sin adjunto')
        self.assertEqual(self._procesar(msg.as_bytes()).resultado, 'IGNORADO')

    def test_duplicado(self):
        from . import services_impuestos_correo as correo
        self._procesar(_eml())
        self.assertEqual(correo.registrar_correo(_eml()).resultado, 'DUPLICADO')

    def test_webhook_firma(self):
        import hashlib
        import hmac
        import time
        url = reverse('impuestos_correo_webhook')
        cuerpo = _eml(message_id='<c3@ejemplo.mx>')
        self.assertEqual(self.client.post(url, cuerpo, content_type='message/rfc822').status_code, 403)
        ts = str(int(time.time()))
        firma = hmac.new(b'secreto', ts.encode() + b'.' + cuerpo, hashlib.sha256).hexdigest()
        with patch('contabilidad.services_impuestos_correo.lanzar_procesamiento') as lanzar:
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post(url, cuerpo, content_type='message/rfc822',
                                     HTTP_X_QKT_TIMESTAMP=ts, HTTP_X_QKT_FIRMA=firma)
        self.assertEqual(r.status_code, 202)
        lanzar.assert_called_once()


@override_settings(STORAGES=STORAGES, ERP_PORTAL_URL='https://erp.test')
class CorreoFacturasTest(CorreoBase):
    """Paquete mensual del contador: acuse, ZIP de facturas de ingreso y factura de sus honorarios."""
    U1 = 'AAAAAAAA-0000-4000-8000-000000000001'
    U2 = 'AAAAAAAA-0000-4000-8000-000000000002'
    CLIENTE = 'XAXX010101000'

    def _zip(self, **archivos):
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for nombre, contenido in archivos.items():
                z.writestr(nombre.replace('__', '.'), contenido)
        return buf.getvalue()

    def _solicitud(self):
        from comercial.models import Cliente, Cotizacion
        from facturacion.models import SolicitudFactura
        cliente = Cliente.objects.create(nombre='Cliente')
        cot = Cotizacion.objects.create(cliente=cliente, nombre_evento='Boda', fecha_evento=date(2027, 3, 1))
        s = SolicitudFactura.objects.create(cliente=cliente, cotizacion=cot, monto=D('1160.00'), rfc=self.CLIENTE,
                                            razon_social='PUBLICO EN GENERAL', concepto='Evento')
        SolicitudFactura.objects.filter(pk=s.pk).update(
            fecha_solicitud=timezone.make_aware(datetime(2026, 10, 5, 9)))
        return s

    def _cfdi_ingreso(self):
        from .test_sat import cfdi
        return cfdi(self.U1, RFC, self.CLIENTE)

    def _cfdi_gasto(self):
        from .test_sat import cfdi
        return cfdi(self.U2, 'CON010101AB1', RFC, total='580.00')

    def _correo(self, *adjuntos, message_id='<m1@ejemplo.mx>'):
        return self._procesar(_eml(adjuntos=adjuntos, message_id=message_id))

    def _avisos(self):
        return Pendiente.objects.filter(clave_idempotencia__startswith='impuesto_correo')

    def test_paquete_mensual_completo(self):
        from comercial.models import Compra
        solicitud = self._solicitud()
        bitacora = self._correo(
            ('acuse.pdf', None), ('ingresos.zip', self._zip(f1__xml=self._cfdi_ingreso(), f1__pdf=b'%PDF-1.4 x')),
            ('honorarios.xml', self._cfdi_gasto()), ('honorarios.pdf', b'%PDF-1.4 x'))
        self.assertEqual(bitacora.resultado, 'PROCESADO', bitacora.detalle)
        self.assertEqual(bitacora.declaraciones.count(), 1)
        solicitud.refresh_from_db()
        self.assertEqual((solicitud.estado, solicitud.uuid_factura), ('FACTURADA', self.U1))
        self.assertEqual(Compra.objects.filter(uuid=self.U2).count(), 1)
        self.assertFalse(self._avisos().exists())

    def test_solo_facturas_no_consulta_ia_ni_avisa(self):
        with patch('contabilidad.services_impuestos_correo.registrar_documento') as leer:
            bitacora = self._correo(('honorarios.xml', self._cfdi_gasto()), ('honorarios.pdf', b'%PDF-1.4 x'))
        leer.assert_not_called()
        self.assertEqual(bitacora.resultado, 'PROCESADO', bitacora.detalle)
        self.assertFalse(self._avisos().exists())

    def test_repetir_facturas_no_duplica(self):
        from comercial.models import Compra
        self._correo(('h.xml', self._cfdi_gasto()))
        bitacora = self._correo(('h.xml', self._cfdi_gasto()), message_id='<m2@ejemplo.mx>')
        self.assertEqual(bitacora.resultado, 'PROCESADO')
        self.assertIn('ya estaban', bitacora.detalle)
        self.assertEqual(Compra.objects.count(), 1)

    def test_ingreso_sin_solicitud_queda_en_comprobantes(self):
        from .models import CfdiSAT
        bitacora = self._correo(('ingresos.zip', self._zip(f1__xml=self._cfdi_ingreso())))
        self.assertEqual(bitacora.resultado, 'PROCESADO')
        registro = CfdiSAT.objects.get()
        self.assertEqual((registro.resultado, registro.descarga), ('SIN_VINCULAR', None))

    def test_factura_en_pdf_sin_xml_pide_el_xml(self):
        from weasyprint import HTML
        pdf = HTML(string=f'<p>Folio fiscal</p><p>{self.U2}</p>').write_pdf()
        bitacora = self._correo(('acuse.pdf', None), ('honorarios.pdf', pdf))
        self.assertEqual(bitacora.resultado, 'PROCESADO')
        self.assertIn('hace falta el XML', self._avisos().get().detalle)

    def test_zip_malo_no_detiene_el_acuse(self):
        bitacora = self._correo(('ingresos.zip', b'PK\x03\x04basura'), ('acuse.pdf', None))
        self.assertEqual((bitacora.resultado, bitacora.declaraciones.count()), ('PROCESADO', 1))
        self.assertEqual(self._avisos().get().severidad, 'NORMAL')

    def test_zip_dentro_de_zip_se_avisa(self):
        interno = self._zip(f1__xml=self._cfdi_ingreso())
        bitacora = self._correo(('todo.zip', self._zip(ingresos__zip=interno, h__xml=self._cfdi_gasto())))
        self.assertEqual(bitacora.resultado, 'PROCESADO')
        self.assertIn('dentro de otro ZIP', self._avisos().get().detalle)

    def test_factura_ajena_no_se_registra(self):
        from .models import CfdiSAT
        from .test_sat import cfdi
        bitacora = self._correo(('x.xml', cfdi(self.U1, 'CON010101AB1', self.CLIENTE)))
        self.assertEqual((bitacora.resultado, CfdiSAT.objects.count()), ('IGNORADO', 0))

    def test_acuse_ilegible_se_reintenta_sin_perder_facturas(self):
        from comercial.models import Compra
        bitacora = self._correo(('h.xml', self._cfdi_gasto()), ('acuse.pdf', pdf_imagen()))
        self.assertEqual((bitacora.resultado, Compra.objects.count()), ('ERROR', 1))
