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


# Texto tal como sale del acuse real del SAT (complementaria de noviembre 2026): la línea de captura queda
# entre «Importe total» y el monto.
TEXTO_REAL = """ACUSE DE RECIBO
DECLARACIÓN PROVISIONAL O DEFINITIVA DE IMPUESTOS FEDERALES
RFC: PECE010202IA0 Hoja 1 de 3
Tipo de declaración: Complementaria Tipo de Complementaria: Modificación de Obligaciones
Periodicidad: Mensual Período de la declaración: Noviembre
Ejercicio: 2026 Fecha y hora de presentación:21/12/2026 15:11
Medio de presentación: Internet Vencimiento Obligación: 18/12/2026
Versión: 24.0.0 Número de operación: 262930323347
Concepto de pago 1: ISR simplificado de confianza. Personas físicas
A cargo: 42
Recargos: 1
Cantidad a cargo: 43
Cantidad a pagar: 43
Concepto de pago 2: IVA simplificado de confianza
A favor: 2,383
Cantidad a cargo: 0
Cantidad a pagar: 0
SECCIÓN LÍNEA DE CAPTURA
Línea de Importe total
0426 9628 5400 5214 3239 $43
Captura: a pagar:
Vigente hasta: 07/01/2027
"""
LINEA_REAL = '04269628540052143239'


class ImporteCorrectoTest(ImpuestosBase):
    """El importe de la línea nunca puede ser distinto al que cobra el banco."""
    def _registrar_real(self, texto=TEXTO_REAL, codigo=(LINEA_REAL, D('43.00'))):
        with patch.object(services_acuses, '_texto', return_value=texto), \
                patch.object(services_acuses, 'leer_codigo_barras', return_value=codigo):
            return self.registrar(b'%PDF-').declaracion

    def _con_importe_viejo(self, estado):
        """Como quedó en producción: línea por $426, declaración corregida a $43."""
        decl = self._registrar_real()
        decl.lineas.update(importe=D('426.00'))
        DeclaracionImpuesto.objects.filter(pk=decl.pk).update(estado=estado)
        decl.refresh_from_db()
        return decl

    def _admin(self):
        usuario = User.objects.create_superuser('dir', 'dir@ejemplo.mx', 'x')
        login_superuser_con_totp(self.client, usuario)
        return usuario

    def test_los_digitos_de_la_linea_no_pasan_por_importe(self):
        self.assertEqual(services_acuses.leer_texto(TEXTO_REAL).importe, D('43.00'))
        self.assertIsNone(services_acuses.leer_texto(TEXTO_REAL.replace(' $43', '')).importe)
        decl = self._registrar_real()
        self.assertEqual((decl.estado, decl.importe_a_pagar), ('POR_PAGAR', D('43.00')), decl.motivo_revision)
        self.assertEqual(decl.linea_vigente.importe, D('43.00'))

    def test_si_el_texto_difiere_se_registra_el_del_codigo_y_queda_por_revisar(self):
        decl = self._registrar_real(TEXTO_REAL.replace('$43', '$426'))
        self.assertEqual((decl.estado, decl.importe_a_pagar), ('POR_REVISAR', D('43.00')))
        self.assertEqual(decl.linea_vigente.importe, D('43.00'))
        self.assertIn('$426.00', decl.motivo_revision)

    def test_recargos_del_concepto_van_a_no_deducible(self):
        poliza = services_impuestos.registrar_pago(self._registrar_real(), cuenta_bancaria=self.cuenta).poliza_pago
        recargos = ConfiguracionContable.obtener_cuenta('NO_DEDUCIBLE_FINANCIERO')
        importes = {m.cuenta.codigo_sat: (m.debe, m.haber) for m in poliza.movimientos.all()}
        self.assertEqual(poliza.estado, 'APLICADA')
        self.assertEqual(importes, {'114.01': (D('42.00'), D('0.00')), recargos.codigo_sat: (D('1.00'), D('0.00')),
                                    '102.02.01': (D('0.00'), D('43.00'))})

    def test_no_se_confirma_ni_se_paga_con_importes_distintos(self):
        decl = self._con_importe_viejo('POR_REVISAR')
        self.assertIn('$426.00', services_impuestos.confirmar_revision(decl))
        self.assertEqual(decl.estado, 'POR_REVISAR')
        decl = DeclaracionImpuesto.objects.get()
        decl.estado = 'POR_PAGAR'
        decl.save()
        with self.assertRaises(services_impuestos.PagoRechazado):
            services_impuestos.registrar_pago(decl, cuenta_bancaria=self.cuenta)
        self.assertIn('No pude', services_impuestos.atender_boton(TEL_DIRECCION, f'imp:{decl.pk}:ok'))
        self.assertFalse(Poliza.objects.filter(origen='IMPUESTOS').exists())

    def _guardar_ficha(self, decl, **cambios):
        url = reverse('admin:contabilidad_declaracionimpuesto_change', args=[decl.pk])
        contexto = self.client.get(url).context
        datos = {}
        formularios = [contexto['adminform'].form]
        for fs in contexto['inline_admin_formsets']:
            formularios += [fs.formset.management_form, *fs.formset.forms]
        for form in formularios:
            for campo in form:
                valor = campo.value()
                if campo.name == 'fecha_presentacion':
                    datos[f'{campo.html_name}_0'], datos[f'{campo.html_name}_1'] = '21/12/2026', '15:11:00'
                else:
                    datos[campo.html_name] = '' if valor is None else (
                        valor.strftime('%d/%m/%Y') if isinstance(valor, date) else str(valor))
        datos.update(cambios)
        r = self.client.post(url, datos)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['errors'])
        decl.refresh_from_db()

    def test_corregir_el_importe_en_la_ficha_corrige_la_linea(self):
        self._admin()
        decl = self._con_importe_viejo('POR_REVISAR')
        DeclaracionImpuesto.objects.update(importe_a_pagar=D('426.00'))
        self._guardar_ficha(decl, importe_a_pagar='43.00')
        self.assertEqual((decl.importe_a_pagar, decl.linea_vigente.importe), (D('43.00'), D('43.00')))
        self.client.post(reverse('admin:contabilidad_declaracionimpuesto_changelist'),
                         {'action': 'confirmar_revision', '_selected_action': [decl.pk]})
        decl.refresh_from_db()
        self.assertEqual(decl.estado, 'POR_PAGAR')

    def test_corregir_el_importe_en_la_linea_corrige_la_declaracion(self):
        self._admin()
        decl = self._con_importe_viejo('POR_REVISAR')
        DeclaracionImpuesto.objects.update(importe_a_pagar=D('426.00'))
        self._guardar_ficha(decl, **{'lineas-0-importe': '43.00'})
        self.assertEqual((decl.importe_a_pagar, decl.linea_vigente.importe), (D('43.00'), D('43.00')))

    def test_registrar_pago_exige_el_importe_de_la_linea(self):
        self._admin()
        decl = self._registrar_real()
        url = reverse('admin:contabilidad_declaracionimpuesto_pagar', args=[decl.pk])
        datos = {'fecha': timezone.localdate().isoformat(), 'cuenta_bancaria': self.cuenta.pk, 'importe': '426'}
        self.assertContains(self.client.post(url, datos), 'La línea está registrada por $43.00')
        decl.refresh_from_db()
        self.assertEqual(decl.estado, 'POR_PAGAR')
        self.client.post(url, {**datos, 'importe': '43'})
        decl.refresh_from_db()
        self.assertEqual((decl.estado, decl.importe_pagado), ('PAGADA', D('43.00')))

    def test_regresar_a_revision(self):
        decl = self._registrar_real()
        services_impuestos.regresar_a_revision(decl)
        self.assertEqual(decl.estado, 'POR_REVISAR')
        services_impuestos.confirmar_revision(decl)
        services_impuestos.registrar_pago(decl, cuenta_bancaria=self.cuenta)
        decl.refresh_from_db()
        services_impuestos.regresar_a_revision(decl)
        self.assertEqual(decl.estado, 'PAGADA')

    def _pagada_por_426(self):
        decl = self._con_importe_viejo('POR_PAGAR')
        with patch.object(services_impuestos, 'incongruencias', return_value=[]):
            return services_impuestos.registrar_pago(decl, fecha=date(2026, 12, 22), cuenta_bancaria=self.cuenta)

    def test_corregir_un_pago_ya_registrado_reemite_la_poliza(self):
        self._admin()
        decl = self._pagada_por_426()
        vieja = decl.poliza_pago
        self.assertEqual((decl.importe_pagado, vieja.total_haber), (D('426.00'), D('426.00')))
        datos = {'action': 'corregir_importe_pagado', '_selected_action': [decl.pk]}
        lista = reverse('admin:contabilidad_declaracionimpuesto_changelist')
        self.client.post(lista, datos)
        decl.refresh_from_db()
        self.assertEqual(decl.importe_pagado, D('426.00'))  # sin confirmar no hace nada
        self.client.post(lista, {**datos, 'confirmar': 'si'})
        decl.refresh_from_db()
        vieja.refresh_from_db()
        self.assertEqual((decl.importe_pagado, decl.importe_a_pagar, decl.lineas.get().importe), (D('43.00'),) * 3)
        self.assertEqual((vieja.estado, decl.poliza_pago.estado), ('CANCELADA', 'APLICADA'))
        self.assertEqual((decl.poliza_pago.fecha, decl.poliza_pago.total_haber), (date(2026, 12, 22), D('43.00')))
        with self.assertRaises(services_impuestos.PagoRechazado):
            services_impuestos.corregir_importe_pagado(decl, User.objects.get(username='dir'))
        self.assertEqual(Poliza.objects.filter(origen='IMPUESTOS').count(), 2)

    def test_no_corrige_un_pago_ya_conciliado(self):
        decl = self._pagada_por_426()
        estado = EstadoCuentaBancario.objects.create(
            cuenta_bancaria=self.cuenta, banco='BBVA', periodo_mes=12, periodo_anio=2026, formato='PDF',
            estado='PROCESADO', saldo_inicial_estado=D('0'), saldo_final_estado=D('0'))
        MovimientoEstadoCuenta.objects.create(
            estado_cuenta=estado, fecha=date(2026, 12, 22), descripcion='SAT', cargo=D('426'), abono=D('0'),
            movimiento_contable=decl.poliza_pago.movimientos.get(haber__gt=0))
        with self.assertRaises(services_impuestos.PagoRechazado):
            services_impuestos.corregir_importe_pagado(decl, User.objects.create_user('u'))
        decl.poliza_pago.refresh_from_db()
        self.assertEqual(decl.poliza_pago.estado, 'APLICADA')


def pdf_comprobante(*, linea=LINEA, importe='42', fecha='17/12/2026', cuenta='0123456789'):
    """Mismo texto que el recibo «Pago Referenciado SAT» de BBVA (22/12/2026), con datos inventados."""
    from weasyprint import HTML
    return HTML(string=f"""<p>Recibo Bancario de Pago de Contribuciones, Productos y Aprovechamientos Federales</p>
        <p>Línea de Captura: {_grupos(linea)}</p><p>Importe Pagado: ${importe}</p>
        <p>Fecha y Hora de Pago: {fecha} 12:04 Hrs.</p><p>Cuenta de Cargo: {cuenta}</p>
        <p>Número de Operación: 123456789012</p>""").write_pdf()


class ComprobanteTest(ImpuestosBase):
    def setUp(self):
        super().setUp()
        CuentaBancaria.objects.filter(pk=self.cuenta.pk).update(clabe='012910001234567890')
        self.cuenta.refresh_from_db()  # cuenta de cargo: 0123456789
        self.decl = self.registrar().declaracion

    def _pagar(self, comprobante, **datos):
        login_superuser_con_totp(self.client, User.objects.create_superuser('dir', 'dir@ejemplo.mx', 'x'))
        with patch.object(timezone, 'localdate', return_value=date(2026, 12, 18)):
            r = self.client.post(
                reverse('admin:contabilidad_declaracionimpuesto_pagar', args=[self.decl.pk]),
                {'fecha': '2026-12-17', 'cuenta_bancaria': self.cuenta.pk,
                 'comprobante': SimpleUploadedFile('p.pdf', comprobante, 'application/pdf'), **datos})
        self.decl.refresh_from_db()
        return r

    def test_lectura(self):
        c = services_acuses.leer_comprobante(pdf_comprobante(importe='1,042'))
        self.assertEqual((c.linea, c.importe, c.fecha, c.cuenta),
                         (LINEA, D('1042.00'), date(2026, 12, 17), '0123456789'))
        self.assertIsNone(services_acuses.leer_comprobante(b'\xff\xd8foto'))
        self.assertIsNone(services_acuses.leer_comprobante(pdf_acuse()))

    def test_comprobante_que_coincide_registra_sin_teclear_el_importe(self):
        self._pagar(pdf_comprobante())
        self.assertEqual((self.decl.estado, self.decl.importe_pagado), ('PAGADA', D('42.00')))
        with self.decl.comprobante_pago.open('rb') as f:
            self.assertEqual(f.read(5), b'%PDF-')

    def test_cada_diferencia_detiene_el_registro(self):
        login = self._pagar(pdf_comprobante(importe='426', fecha='16/12/2026', cuenta='0999999999'))
        self.assertContains(login, 'El comprobante dice $426.00 y aquí $42.00')
        self.assertContains(login, '16/12/2026')
        self.assertContains(login, 'terminada en 9999')
        self.assertEqual(self.decl.estado, 'POR_PAGAR')

    def test_comprobante_de_otra_linea(self):
        self.assertContains(self._pagar(pdf_comprobante(linea=LINEA_REAL)), 'otra línea de captura')
        self.assertEqual(self.decl.estado, 'POR_PAGAR')

    def test_si_no_se_puede_leer_se_pide_el_importe(self):
        self.assertContains(self._pagar(b'\xff\xd8foto'), 'Escribe el importe que pagaste')
        self.assertEqual(self.decl.estado, 'POR_PAGAR')

    def _whatsapp(self, contenido):
        services_impuestos.registrar_pago(self.decl, fecha=date(2026, 12, 17), cuenta_bancaria=self.cuenta)
        with patch.object(timezone, 'localdate', return_value=date(2026, 12, 18)), \
                patch('comunicacion.services.descargar_media_wa', return_value=(contenido, '', '.pdf')):
            atendido, respuesta = services_impuestos.recibir_comprobante(TEL_DIRECCION, 'm1', 'comprobante sat')
        self.assertTrue(atendido)
        self.decl.refresh_from_db()
        return respuesta

    def test_whatsapp_coincide(self):
        self.assertIn('Coincide', self._whatsapp(pdf_comprobante()))
        self.assertTrue(self.decl.comprobante_pago)

    def test_whatsapp_con_otro_importe_avisa_y_deja_pendiente(self):
        self.assertIn('$426.00', self._whatsapp(pdf_comprobante(importe='426')))
        self.assertTrue(self.decl.comprobante_pago)
        self.assertTrue(Pendiente.objects.filter(clave_idempotencia=f'impuesto:{self.decl.pk}:comprobante').exists())

    def test_whatsapp_de_otra_linea_no_se_guarda(self):
        self.assertIn('No lo guardé', self._whatsapp(pdf_comprobante(linea=LINEA_REAL)))
        self.assertFalse(self.decl.comprobante_pago)

    def test_whatsapp_ilegible_pide_revisar(self):
        self.assertIn('No pude leer', self._whatsapp(b'\xff\xd8foto'))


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
        self.client.post(pagar, {'fecha': timezone.localdate().isoformat(), 'cuenta_bancaria': self.cuenta.pk,
                                 'importe': '42.00'})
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
class CorreoImpuestosTest(ImpuestosBase):
    def setUp(self):
        super().setUp()
        ConfiguracionContador.objects.create(nombre='Contador', email='contador@ejemplo.mx', telefono_whatsapp='5299')
        p = patch('contabilidad.services_impuestos_correo.verificar_firma_dkim')
        self.dkim = p.start()
        self.addCleanup(p.stop)

    def _procesar(self, raw):
        from . import services_impuestos_correo as correo
        return correo.procesar_correo(correo.registrar_correo(raw))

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
