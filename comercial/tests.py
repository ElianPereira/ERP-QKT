"""
Tests del módulo Comercial
==========================
Ejecutar: python manage.py test comercial --verbosity=2
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from comercial.models import (
    AsignacionEspacio,
    AsignacionPersonal,
    Cliente,
    Compra,
    Cotizacion,
    Espacio,
    Insumo,
    ItemCotizacion,
    MovimientoInventario,
    Pago,
    ParcialidadPago,
    PlanPago,
    Producto,
)
from comercial.services import PlanPagosService
from core_erp.test_utils import login_superuser_con_totp
from nomina.models import Empleado


class CotizacionTotalesTest(TestCase):
    """Verifica que los totales se calculen correctamente."""

    def setUp(self):
        self.user = User.objects.create_user('test', password='test')
        self.cliente = Cliente.objects.create(nombre='Cliente Test', tipo_persona='FISICA')

    def _crear_cotizacion_limpia(self, **kwargs):
        """Crea cotización sin disparar auto-cálculo de barra."""
        defaults = {
            'cliente': self.cliente,
            'nombre_evento': 'Test',
            'fecha_evento': date.today() + timedelta(days=90),
            'num_personas': 100,
            'incluye_refrescos': False,
            'incluye_cerveza': False,
            'incluye_licor_nacional': False,
            'incluye_licor_premium': False,
            'incluye_cocteleria_basica': False,
            'incluye_cocteleria_premium': False,
        }
        defaults.update(kwargs)
        return Cotizacion.objects.create(**defaults)

    def test_cotizacion_sin_items_precio_cero(self):
        cot = self._crear_cotizacion_limpia()
        cot.calcular_totales()
        self.assertEqual(cot.precio_final, Decimal('0.00'))

    def test_cotizacion_con_items_calcula_subtotal(self):
        cot = self._crear_cotizacion_limpia()
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Renta de salón',
            cantidad=1, precio_unitario=Decimal('15000.00')
        )
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Barra',
            cantidad=1, precio_unitario=Decimal('8000.00')
        )
        cot.calcular_totales()
        self.assertEqual(cot.subtotal, Decimal('23000.00'))

    def test_cotizacion_siempre_tiene_iva(self):
        """Todo ingreso aplica IVA 16% sin excepción."""
        cot = self._crear_cotizacion_limpia(requiere_factura=False)
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Renta',
            cantidad=1, precio_unitario=Decimal('10000.00')
        )
        cot.calcular_totales()
        self.assertEqual(cot.iva, Decimal('1600.00'))
        self.assertEqual(cot.precio_final, Decimal('11600.00'))

    def test_cotizacion_con_factura_persona_fisica(self):
        self.cliente.tipo_persona = 'FISICA'
        self.cliente.save()
        cot = self._crear_cotizacion_limpia(requiere_factura=True)
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Servicio',
            cantidad=1, precio_unitario=Decimal('10000.00')
        )
        cot.calcular_totales()
        self.assertEqual(cot.iva, Decimal('1600.00'))
        self.assertEqual(cot.retencion_isr, Decimal('0.00'))
        self.assertEqual(cot.precio_final, Decimal('11600.00'))

    def test_cotizacion_con_factura_persona_moral(self):
        self.cliente.tipo_persona = 'MORAL'
        self.cliente.save()
        cot = self._crear_cotizacion_limpia(requiere_factura=True)
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Servicio',
            cantidad=1, precio_unitario=Decimal('10000.00')
        )
        cot.calcular_totales()
        self.assertEqual(cot.iva, Decimal('1600.00'))
        self.assertEqual(cot.retencion_isr, Decimal('125.00'))
        self.assertEqual(cot.precio_final, Decimal('11475.00'))

    def test_cotizacion_con_descuento(self):
        cot = self._crear_cotizacion_limpia(requiere_factura=True, descuento=Decimal('2000.00'))
        ItemCotizacion.objects.create(
            cotizacion=cot, descripcion='Servicio',
            cantidad=1, precio_unitario=Decimal('10000.00')
        )
        cot.calcular_totales()
        # Base = 10000 - 2000 = 8000, IVA = 1280
        self.assertEqual(cot.iva, Decimal('1280.00'))
        self.assertEqual(cot.precio_final, Decimal('9280.00'))


class LicoresNoExcluyentesTest(TestCase):
    """Licores Nacionales y Premium ya NO son mutuamente excluyentes (pedido
    del propietario: el negocio sí permite cotizar ambos a la vez, costeo
    ponderado entre los dos) — antes `Cotizacion.clean()` rechazaba tenerlos
    juntos en la misma cotización."""

    def setUp(self):
        self.cliente = Cliente.objects.create(nombre='Cliente Test', tipo_persona='FISICA')

    def test_ambos_licores_en_la_misma_cotizacion_no_revienta_clean(self):
        # `clean()` directo, no `full_clean()`: aísla la regla de negocio que
        # se está probando de la validación genérica de todos los campos
        # (que no es parte de lo que este test verifica).
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Test',
            fecha_evento=date.today() + timedelta(days=90), num_personas=100,
        )
        nacional = Producto.objects.create(nombre='Licores Nacionales', precio_venta_fijo=Decimal('400.00'))
        premium = Producto.objects.create(nombre='Licores Premium', precio_venta_fijo=Decimal('700.00'))
        ItemCotizacion.objects.create(cotizacion=cot, producto=nacional, cantidad=1, precio_unitario=nacional.precio_venta_fijo)
        ItemCotizacion.objects.create(cotizacion=cot, producto=premium, cantidad=1, precio_unitario=premium.precio_venta_fijo)
        cot.clean()  # no lanza

    def test_requiere_licor_sigue_exigiendo_al_menos_uno(self):
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Test',
            fecha_evento=date.today() + timedelta(days=90), num_personas=100,
        )
        cocteleria = Producto.objects.create(
            nombre='Coctelería De Autor Y Clásicos Por 3 Horas',
            precio_venta_fijo=Decimal('3000.00'), requiere_licor=True,
        )
        ItemCotizacion.objects.create(cotizacion=cot, producto=cocteleria, cantidad=1,
                                       precio_unitario=cocteleria.precio_venta_fijo)
        with self.assertRaises(ValidationError):
            cot.clean()


class PagoValidacionTest(TestCase):
    """Verifica la validación de sobrepago."""

    def setUp(self):
        self.user = User.objects.create_user('test', password='test')
        self.cliente = Cliente.objects.create(nombre='Cliente Test')
        # Usar update() para fijar precio_final sin que save() lo recalcule
        self.cot = Cotizacion.objects.create(
            cliente=self.cliente,
            nombre_evento='Evento Test',
            fecha_evento=date.today() + timedelta(days=60),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        # Forzar precio_final directo en DB
        Cotizacion.objects.filter(pk=self.cot.pk).update(precio_final=Decimal('20000.00'))
        self.cot.refresh_from_db()

    def test_pago_dentro_del_saldo(self):
        pago = Pago(cotizacion=self.cot, monto=Decimal('5000.00'), metodo='EFECTIVO')
        pago.clean()

    def test_pago_exacto_al_saldo(self):
        pago = Pago(cotizacion=self.cot, monto=Decimal('20000.00'), metodo='EFECTIVO')
        pago.clean()

    def test_sobrepago_rechazado(self):
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('15000.00'),
            metodo='EFECTIVO', usuario=self.user
        )
        pago2 = Pago(cotizacion=self.cot, monto=Decimal('6000.00'), metodo='EFECTIVO')
        with self.assertRaises(ValidationError):
            pago2.clean()

    def test_tolerancia_50_centavos(self):
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('19999.80'),
            metodo='EFECTIVO', usuario=self.user
        )
        pago2 = Pago(cotizacion=self.cot, monto=Decimal('0.50'), metodo='EFECTIVO')
        pago2.clean()  # Diferencia = 0.30, dentro de tolerancia

    def test_ingreso_extra_no_cuenta_para_saldo(self):
        """Un pago concepto=EXTRA no debe validarse contra el saldo de la venta."""
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('20000.00'),
            metodo='EFECTIVO', usuario=self.user,
        )
        # La venta ya está saldada; un ingreso EXTRA por encima no debe rechazarse.
        extra = Pago(
            cotizacion=self.cot, monto=Decimal('500.00'),
            metodo='EFECTIVO', concepto='EXTRA',
        )
        extra.clean()

    def test_ingreso_extra_no_se_suma_al_total_pagado(self):
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('15000.00'),
            metodo='EFECTIVO', usuario=self.user,
        )
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('500.00'),
            metodo='EFECTIVO', usuario=self.user, concepto='EXTRA',
        )
        self.assertEqual(self.cot.total_pagado(), Decimal('15000.00'))
        self.assertEqual(self.cot.saldo_pendiente(), Decimal('5000.00'))


class TransicionEstadosTest(TestCase):
    """Verifica la máquina de estados de cotización."""

    def setUp(self):
        self.user = User.objects.create_user('test', password='test')
        self.cliente = Cliente.objects.create(nombre='Cliente Test')
        self.cot = Cotizacion.objects.create(
            cliente=self.cliente,
            nombre_evento='Evento',
            fecha_evento=date.today() + timedelta(days=90),
            estado='BORRADOR',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=self.cot.pk).update(precio_final=Decimal('10000.00'))
        self.cot.refresh_from_db()
        ItemCotizacion.objects.create(
            cotizacion=self.cot, descripcion='Item',
            cantidad=1, precio_unitario=Decimal('10000.00')
        )

    def _con_anticipo(self):
        # `bulk_create` no dispara la confirmación automática por pago.
        Pago.objects.bulk_create([Pago(cotizacion=self.cot, monto=self.cot.precio_final / 2, metodo='EFECTIVO')])

    def test_borrador_a_cotizada(self):
        ok, msg = self.cot.cambiar_estado('COTIZADA', self.user)
        self.assertTrue(ok)
        self.assertEqual(self.cot.estado, 'COTIZADA')

    def test_borrador_a_confirmada_directo_permitido(self):
        # Una solicitud web nace en BORRADOR y se paga desde el portal sin
        # pasar por COTIZADA: confirmarla no debe exigir el paso intermedio.
        self._con_anticipo()
        ok, msg = self.cot.cambiar_estado('CONFIRMADA', self.user)
        self.assertTrue(ok, msg)
        self.assertEqual(self.cot.estado, 'CONFIRMADA')

    def test_confirmar_con_fecha_ya_apartada_bloqueado(self):
        otra = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Otra', fecha_evento=self.cot.fecha_evento,
            incluye_refrescos=False,
        )
        Cotizacion.objects.filter(pk=otra.pk).update(estado='CONFIRMADA')
        self._con_anticipo()
        ok, msg = self.cot.cambiar_estado('CONFIRMADA', self.user)
        self.assertFalse(ok)
        self.assertIn('no disponibles', msg)
        self.assertEqual(self.cot.estado, 'BORRADOR')

    def test_cancelacion_requiere_motivo(self):
        ok, msg = self.cot.cambiar_estado('CANCELADA', self.user, motivo='')
        self.assertFalse(ok)

    def test_cancelacion_con_motivo(self):
        ok, msg = self.cot.cambiar_estado('CANCELADA', self.user, motivo='Cliente desistió')
        self.assertTrue(ok)
        self.assertEqual(self.cot.motivo_cancelacion, 'Cliente desistió')

    def test_cerrada_requiere_pago_completo(self):
        self.cot.estado = 'EJECUTADA'
        self.cot.save(update_fields=['estado'])
        ok, msg = self.cot.cambiar_estado('CERRADA', self.user)
        self.assertFalse(ok)
        self.assertIn('saldo pendiente', msg.lower())

    def test_ingreso_extra_no_bloquea_cierre(self):
        """Reproduce el caso real: la suma de pagos VENTA cuadra exacto con el
        total, y un ingreso EXTRA (propina) encima no debe impedir cerrar."""
        self.cot.refresh_from_db()  # el item creado en setUp recalcula precio_final (con IVA)
        Pago.objects.create(
            cotizacion=self.cot, monto=self.cot.precio_final,
            metodo='EFECTIVO', usuario=self.user,
        )
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('14.00'),
            metodo='EFECTIVO', usuario=self.user, concepto='EXTRA',
        )
        self.cot.estado = 'EJECUTADA'
        self.cot.save(update_fields=['estado'])
        ok, msg = self.cot.cambiar_estado('CERRADA', self.user)
        self.assertTrue(ok, msg)

    def test_anticipo_minimo_para_confirmar(self):
        self.cot.estado = 'COTIZADA'
        self.cot.save(update_fields=['estado'])
        ok, msg = self.cot.cambiar_estado('CONFIRMADA', self.user)
        self.assertFalse(ok)
        self.assertIn('anticipo', msg.lower())


class PlanPagosTest(TestCase):
    """Verifica la generación de planes de pago."""

    def setUp(self):
        self.user = User.objects.create_user('test', password='test')
        self.cliente = Cliente.objects.create(nombre='Cliente Test')

    def _crear_cotizacion(self, dias_anticipacion, precio=Decimal('20000.00')):
        cot = Cotizacion.objects.create(
            cliente=self.cliente,
            nombre_evento='Evento',
            fecha_evento=date.today() + timedelta(days=dias_anticipacion),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(precio_final=precio)
        cot.refresh_from_db()
        return cot

    def test_plan_largo_4_parcialidades(self):
        cot = self._crear_cotizacion(150)
        plan = PlanPagosService(cot).generar(usuario=self.user)
        self.assertEqual(plan.parcialidades.count(), 4)

    def test_plan_medio_3_parcialidades(self):
        cot = self._crear_cotizacion(90)
        plan = PlanPagosService(cot).generar(usuario=self.user)
        self.assertEqual(plan.parcialidades.count(), 3)

    def test_plan_corto_2_parcialidades(self):
        cot = self._crear_cotizacion(45)
        plan = PlanPagosService(cot).generar(usuario=self.user)
        self.assertEqual(plan.parcialidades.count(), 2)

    def test_plan_urgente_2_parcialidades(self):
        cot = self._crear_cotizacion(20)
        plan = PlanPagosService(cot).generar(usuario=self.user)
        self.assertEqual(plan.parcialidades.count(), 2)

    def test_suma_parcialidades_igual_precio_final(self):
        cot = self._crear_cotizacion(150, Decimal('25208.63'))
        plan = PlanPagosService(cot).generar(usuario=self.user)
        total = sum(p.monto for p in plan.parcialidades.all())
        self.assertEqual(total, cot.precio_final)

    def test_parcialidades_personalizadas(self):
        cot = self._crear_cotizacion(150)
        plan = PlanPagosService(cot).generar(usuario=self.user, num_parcialidades=6)
        self.assertEqual(plan.parcialidades.count(), 6)

    def test_suma_personalizada_exacta(self):
        cot = self._crear_cotizacion(150, Decimal('19042.25'))
        plan = PlanPagosService(cot).generar(usuario=self.user, num_parcialidades=5)
        total = sum(p.monto for p in plan.parcialidades.all())
        self.assertEqual(total, cot.precio_final)

    def test_regenerar_desactiva_anterior(self):
        """Generar un nuevo plan elimina el anterior (OneToOne)."""
        cot = self._crear_cotizacion(90)
        servicio = PlanPagosService(cot)
        plan1 = servicio.generar(usuario=self.user)
        plan1_id = plan1.id
        plan2 = servicio.generar(usuario=self.user, num_parcialidades=4)

        # plan1 ya no debe existir (fue eliminado por el OneToOne)
        self.assertFalse(PlanPago.objects.filter(id=plan1_id, activo=True).exists())
        self.assertTrue(plan2.activo)

    def test_ultimo_pago_antes_del_evento(self):
        cot = self._crear_cotizacion(90)
        plan = PlanPagosService(cot).generar(usuario=self.user)
        ultima = plan.parcialidades.last()
        dias_antes = (cot.fecha_evento - ultima.fecha_limite).days
        self.assertGreaterEqual(dias_antes, 15)


class MovimientoInventarioTest(TestCase):
    """Verifica movimientos de inventario."""

    def setUp(self):
        self.user = User.objects.create_user('test', password='test')
        self.insumo = Insumo.objects.create(
            nombre='Hielo 20kg', unidad_medida='Bolsa',
            costo_unitario=Decimal('90.00'), cantidad_stock=Decimal('10.00')
        )

    def test_entrada_suma_stock(self):
        mov = MovimientoInventario(
            insumo=self.insumo, tipo='ENTRADA', cantidad=Decimal('5.00'),
            created_by=self.user
        )
        mov.save()
        self.insumo.refresh_from_db()
        self.assertEqual(self.insumo.cantidad_stock, Decimal('15.00'))

    def test_salida_resta_stock(self):
        mov = MovimientoInventario(
            insumo=self.insumo, tipo='SALIDA', cantidad=Decimal('3.00'),
            created_by=self.user
        )
        mov.save()
        self.insumo.refresh_from_db()
        self.assertEqual(self.insumo.cantidad_stock, Decimal('7.00'))

    def test_salida_excesiva_rechazada(self):
        mov = MovimientoInventario(
            insumo=self.insumo, tipo='SALIDA', cantidad=Decimal('50.00'),
            created_by=self.user
        )
        with self.assertRaises(ValidationError):
            mov.clean()

    def test_auditoria_stock_anterior_posterior(self):
        mov = MovimientoInventario(
            insumo=self.insumo, tipo='ENTRADA', cantidad=Decimal('5.00'),
            created_by=self.user
        )
        mov.save()
        self.assertEqual(mov.stock_anterior, Decimal('10.00'))
        self.assertEqual(mov.stock_posterior, Decimal('15.00'))

class AsignacionEspacioTest(TestCase):
    """Verifica detección de conflictos de asignación de espacios."""

    def setUp(self):
        self.user = User.objects.create_user('u', password='x')
        self.cliente = Cliente.objects.create(nombre='C')
        self.espacio = Espacio.objects.create(nombre='Jardín Principal', tipo='JARDIN', capacidad_max=100)
        self.cot1 = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='E1',
            fecha_evento=date.today() + timedelta(days=10),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        self.cot2 = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='E2',
            fecha_evento=date.today() + timedelta(days=10),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )

    def test_asignacion_simple_ok(self):
        from datetime import time
        AsignacionEspacio.objects.create(
            cotizacion=self.cot1, espacio=self.espacio,
            fecha=self.cot1.fecha_evento,
            hora_inicio=time(14, 0), hora_fin=time(22, 0),
        )
        self.assertEqual(self.espacio.asignaciones.count(), 1)

    def test_conflicto_solapamiento_rechazado(self):
        from datetime import time
        AsignacionEspacio.objects.create(
            cotizacion=self.cot1, espacio=self.espacio,
            fecha=self.cot1.fecha_evento,
            hora_inicio=time(14, 0), hora_fin=time(22, 0),
        )
        with self.assertRaises(ValidationError):
            AsignacionEspacio.objects.create(
                cotizacion=self.cot2, espacio=self.espacio,
                fecha=self.cot2.fecha_evento,
                hora_inicio=time(20, 0), hora_fin=time(23, 0),
            )

    def test_overnight_no_solapado_ok(self):
        from datetime import time
        AsignacionEspacio.objects.create(
            cotizacion=self.cot1, espacio=self.espacio,
            fecha=self.cot1.fecha_evento,
            hora_inicio=time(20, 0), hora_fin=time(2, 0),  # cruza medianoche
        )
        # Otra al día siguiente desde 8am no conflicta
        AsignacionEspacio.objects.create(
            cotizacion=self.cot2, espacio=self.espacio,
            fecha=self.cot2.fecha_evento + timedelta(days=1),
            hora_inicio=time(8, 0), hora_fin=time(14, 0),
        )

    def test_overnight_si_solapado_rechazado(self):
        from datetime import time
        AsignacionEspacio.objects.create(
            cotizacion=self.cot1, espacio=self.espacio,
            fecha=self.cot1.fecha_evento,
            hora_inicio=time(20, 0), hora_fin=time(5, 0),  # cruza medianoche
        )
        with self.assertRaises(ValidationError):
            AsignacionEspacio.objects.create(
                cotizacion=self.cot2, espacio=self.espacio,
                fecha=self.cot2.fecha_evento + timedelta(days=1),
                hora_inicio=time(3, 0), hora_fin=time(9, 0),
            )


class AsignacionPersonalTest(TestCase):

    def setUp(self):
        self.user = User.objects.create_user('u', password='x')
        self.cliente = Cliente.objects.create(nombre='C')
        self.empleado = Empleado.objects.create(nombre='Juan', puesto='MESERO')
        self.cot1 = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='E1',
            fecha_evento=date.today() + timedelta(days=10),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        self.cot2 = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='E2',
            fecha_evento=date.today() + timedelta(days=10),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )

    def test_doble_asignacion_rechazada(self):
        from datetime import time
        AsignacionPersonal.objects.create(
            cotizacion=self.cot1, empleado=self.empleado, rol='MESERO',
            fecha=self.cot1.fecha_evento,
            hora_inicio=time(15, 0), hora_fin=time(23, 0),
        )
        with self.assertRaises(ValidationError):
            AsignacionPersonal.objects.create(
                cotizacion=self.cot2, empleado=self.empleado, rol='MESERO',
                fecha=self.cot2.fecha_evento,
                hora_inicio=time(18, 0), hora_fin=time(22, 0),
            )


class VentasMesIncluyeEventosCerradosTest(TestCase):
    """Regresión: un evento CERRADA y 100% pagado debe contar en Ventas Mes."""

    def test_evento_cerrada_cuenta_en_ventas_mes(self):
        from django.db.models import Sum

        from comercial.views import ESTADOS_VENTA_REAL

        cliente = Cliente.objects.create(nombre='Cliente Test')
        cot = Cotizacion.objects.create(
            cliente=cliente, nombre_evento='Evento Cerrado Test',
            fecha_evento=date.today().replace(day=15),
            estado='CERRADA',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(precio_final=Decimal('4000.00'))

        total = Cotizacion.objects.filter(
            estado__in=ESTADOS_VENTA_REAL,
            fecha_evento__year=date.today().year,
            fecha_evento__month=date.today().month,
        ).aggregate(total=Sum('precio_final'))['total']

        self.assertEqual(total, Decimal('4000.00'))

    def test_cancelada_borrador_cotizada_no_cuentan(self):
        from django.db.models import Sum

        from comercial.views import ESTADOS_VENTA_REAL

        cliente = Cliente.objects.create(nombre='Cliente Test 2')
        for estado in ('BORRADOR', 'COTIZADA', 'CANCELADA'):
            cot = Cotizacion.objects.create(
                cliente=cliente, nombre_evento=f'Evento {estado}',
                fecha_evento=date.today().replace(day=15),
                estado='BORRADOR',
                incluye_refrescos=False, incluye_cerveza=False,
                incluye_licor_nacional=False, incluye_licor_premium=False,
                incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
            )
            Cotizacion.objects.filter(pk=cot.pk).update(precio_final=Decimal('9999.00'), estado=estado)

        total = Cotizacion.objects.filter(
            estado__in=ESTADOS_VENTA_REAL,
            fecha_evento__year=date.today().year,
            fecha_evento__month=date.today().month,
        ).aggregate(total=Sum('precio_final'))['total']

        self.assertIsNone(total)


class DashboardGraficaFinanzasSoloAnioActualTest(TestCase):
    """Regresión: la gráfica 'Finanzas (ventas vs gastos)' debe mostrar solo
    los meses del año en curso, no el historial completo de años anteriores."""

    def setUp(self):
        self.staff = User.objects.create_user('staff_dash', password='test', is_staff=True)
        self.client.force_login(self.staff)
        self.cliente = Cliente.objects.create(nombre='Cliente Test')

    def _crear_cotizacion(self, fecha_evento, estado='CONFIRMADA'):
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento=f'Evento {fecha_evento}',
            fecha_evento=fecha_evento,
            estado='BORRADOR',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(precio_final=Decimal('1000.00'), estado=estado)
        return cot

    def test_grafica_excluye_meses_de_anios_anteriores(self):
        hoy = date.today()
        anio_pasado = hoy.replace(year=hoy.year - 1, day=1)
        self._crear_cotizacion(anio_pasado)
        self._crear_cotizacion(hoy.replace(day=1))

        response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 200)
        anio_pasado_str = anio_pasado.strftime('%B %Y')
        anio_actual_str = hoy.replace(day=1).strftime('%B %Y')
        self.assertNotIn(anio_pasado_str, response.context['chart_labels'])
        self.assertIn(anio_actual_str, response.context['chart_labels'])

    def test_grafica_respeta_orden_cronologico_con_meses_solo_de_gastos(self):
        """Regresión: un mes que solo tuvo gastos (sin ventas) debe aparecer
        en su lugar cronológico, no al final de la lista."""
        from comercial.models import Compra
        from contabilidad.models import UnidadNegocio

        unidad_quinta, _ = UnidadNegocio.objects.get_or_create(
            clave='QUINTA', defaults={'nombre': "Quinta Ko'ox Tanil - Eventos"}
        )

        hoy = date.today()
        anio = hoy.year
        # Ventas en enero y abril; gastos (sin ventas) en julio y noviembre.
        self._crear_cotizacion(date(anio, 1, 5))
        self._crear_cotizacion(date(anio, 4, 5))
        Compra.objects.create(fecha_emision=date(anio, 7, 5), total=Decimal('100.00'), unidad_negocio=unidad_quinta)
        Compra.objects.create(fecha_emision=date(anio, 11, 5), total=Decimal('200.00'), unidad_negocio=unidad_quinta)

        response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 200)
        labels = response.context['chart_labels']
        esperado = [
            date(anio, 1, 1).strftime('%B %Y'),
            date(anio, 4, 1).strftime('%B %Y'),
            date(anio, 7, 1).strftime('%B %Y'),
            date(anio, 11, 1).strftime('%B %Y'),
        ]
        self.assertEqual(labels, esperado)


class DashboardKpisQuintaTest(TestCase):
    """Regresión: los KPIs del dashboard solo cuentan la unidad QUINTA; un
    gasto cargado a otra unidad de negocio no se mezcla."""

    def setUp(self):
        from contabilidad.models import UnidadNegocio
        self.staff = User.objects.create_user('staff_split', password='test', is_staff=True)
        self.client.force_login(self.staff)
        self.cliente = Cliente.objects.create(nombre='Cliente Test')
        self.unidad_quinta, _ = UnidadNegocio.objects.get_or_create(
            clave='QUINTA', defaults={'nombre': "Quinta Ko'ox Tanil - Eventos"}
        )
        self.unidad_otros, _ = UnidadNegocio.objects.get_or_create(
            clave='OTROS', defaults={'nombre': 'Otros'}
        )

    def test_gasto_de_otra_unidad_no_afecta_kpis_de_quinta(self):
        from comercial.models import Compra

        hoy = date.today()
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Evento Quinta',
            fecha_evento=hoy.replace(day=15),
            estado='BORRADOR',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(precio_final=Decimal('4000.00'), estado='CONFIRMADA')
        Compra.objects.create(
            fecha_emision=hoy.replace(day=10), total=Decimal('500.00'),
            unidad_negocio=self.unidad_quinta,
        )
        Compra.objects.create(
            fecha_emision=hoy.replace(day=12), total=Decimal('300.00'),
            unidad_negocio=self.unidad_otros,
        )

        response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['ventas_mes_quinta'], Decimal('4000.00'))
        self.assertEqual(response.context['gastos_mes_quinta'], Decimal('500.00'))
        self.assertEqual(response.context['utilidad_mes_quinta'], Decimal('3500.00'))

    def test_mes_actual_se_calcula_en_hora_local_no_utc(self):
        """Regresión: el KPI del "mes actual" debe usar la fecha de Mérida.

        Con `timezone.now()` (UTC) el dashboard cambiaba de mes a las 18:00
        del último día del mes: a las 00:30 UTC del 1 de agosto ya reportaba
        agosto, cuando en Mérida (UTC-6) seguían siendo las 18:30 del 31 de
        julio y el mes en curso era julio.
        """
        from datetime import datetime
        from datetime import timezone as tz_utc
        from unittest.mock import patch

        # 2026-08-01 00:30 UTC == 2026-07-31 18:30 en America/Merida.
        instante = datetime(2026, 8, 1, 0, 30, tzinfo=tz_utc.utc)

        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Evento de julio',
            fecha_evento=date(2026, 7, 20), estado='BORRADOR',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(
            precio_final=Decimal('4000.00'), estado='CONFIRMADA')

        with patch('django.utils.timezone.now', return_value=instante):
            response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['ventas_mes_quinta'], Decimal('4000.00'))

    def test_grafica_comparte_eje_de_meses_entre_ventas_y_gastos(self):
        """Regresión: ventas y gastos se alinean sobre el mismo eje de meses.
        Un mes con solo gastos sigue apareciendo en su lugar cronológico, con
        0 en ventas (no debe faltarle el mes ni desalinearse)."""
        from comercial.models import Compra

        anio = date.today().year
        # Enero: ventas + gastos. Marzo: solo gastos.
        cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Evento Enero',
            fecha_evento=date(anio, 1, 10), estado='BORRADOR',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=cot.pk).update(precio_final=Decimal('1000.00'), estado='CONFIRMADA')
        Compra.objects.create(fecha_emision=date(anio, 1, 12), total=Decimal('200.00'), unidad_negocio=self.unidad_quinta)
        Compra.objects.create(fecha_emision=date(anio, 3, 8), total=Decimal('100.00'), unidad_negocio=self.unidad_quinta)

        response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 200)
        labels = response.context['chart_labels']
        esperado = [date(anio, 1, 1).strftime('%B %Y'), date(anio, 3, 1).strftime('%B %Y')]
        self.assertEqual(labels, esperado)
        self.assertEqual(response.context['chart_ventas_quinta'], [1000.0, 0])
        self.assertEqual(response.context['chart_gastos_quinta'], [200.0, 100.0])


def _construir_cfdi(tipo='I', rfc_receptor='PECE010202IA0', uso_cfdi='G03', uuid='',
                     rfc_emisor='PRV010101ABC', nombre_emisor='Proveedor Test', regimen_receptor=''):
    """CFDI 4.0 mínimo (solo lo que analizar_xml_compra/Compra.save() necesitan leer)."""
    complemento = ''
    if uuid:
        complemento = (
            '<cfdi:Complemento>'
            '<tfd:TimbreFiscalDigital xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" '
            f'UUID="{uuid}"/>'
            '</cfdi:Complemento>'
        )
    regimen = f' RegimenFiscalReceptor="{regimen_receptor}"' if regimen_receptor else ''
    return (
        '<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" '
        f'Version="4.0" TipoDeComprobante="{tipo}" Total="1160.00" SubTotal="1000.00">'
        f'<cfdi:Emisor Rfc="{rfc_emisor}" Nombre="{nombre_emisor}"/>'
        f'<cfdi:Receptor Rfc="{rfc_receptor}" UsoCFDI="{uso_cfdi}"{regimen}/>'
        f'{complemento}'
        '</cfdi:Comprobante>'
    ).encode('utf-8')


class AnalizarXmlCompraTest(TestCase):
    """La carga masiva de XML debe distinguir qué CFDIs son compras válidas
    del negocio, y por qué se excluye o se omite cada uno que no lo es."""

    def test_cfdi_valido_del_negocio(self):
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(rfc_receptor='PECE010202IA0', uso_cfdi='G03')
        )
        self.assertTrue(valido)
        self.assertIsNone(motivo)
        self.assertEqual(unidad_clave, 'QUINTA')
        self.assertFalse(es_duplicado)

    def test_cfdi_de_venta_propia_se_excluye_por_rfc_receptor(self):
        """Si el RFC receptor no es el del negocio (ej. es una factura que
        ELLOS emitieron a un cliente), no debe colarse como compra."""
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(rfc_receptor='XAXX010101000')
        )
        self.assertFalse(valido)
        self.assertFalse(es_duplicado)
        self.assertIn('no pertenece al negocio', motivo)

    def test_cfdi_a_nombre_del_rfc_retirado_ya_no_es_compra(self):
        """CERU580518QZ5 era el RFC de una línea de negocio retirada del
        portafolio (Issue #311): sus CFDI ya no entran como compra."""
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(rfc_receptor='CERU580518QZ5')
        )
        self.assertFalse(valido)
        self.assertIsNone(unidad_clave)
        self.assertIn('no pertenece al negocio', motivo)

    def test_factura_al_regimen_de_sueldos_se_excluye(self):
        """Mismo RFC, régimen 605: es personal, no compra del negocio."""
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, *_ = analizar_xml_compra(_construir_cfdi(regimen_receptor='605'))
        self.assertFalse(valido)
        self.assertIsNone(unidad_clave)
        self.assertIn('no es RESICO', motivo)

    def test_factura_al_regimen_resico_es_compra(self):
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, *_ = analizar_xml_compra(_construir_cfdi(regimen_receptor='626'))
        self.assertTrue(valido)
        self.assertEqual(unidad_clave, 'QUINTA')

    def test_nota_de_credito_se_excluye_por_tipo(self):
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(tipo='E')  # Egreso = nota de crédito
        )
        self.assertFalse(valido)
        self.assertIn('no es de Ingreso', motivo)

    def test_uso_cfdi_personal_se_excluye(self):
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(uso_cfdi='D01')  # honorarios médicos, deducción personal
        )
        self.assertFalse(valido)
        self.assertIn('deducción personal', motivo)

    def test_factura_duplicada_se_detecta_por_uuid(self):
        from comercial.services import analizar_xml_compra
        from contabilidad.models import UnidadNegocio

        unidad, _ = UnidadNegocio.objects.get_or_create(clave='QUINTA', defaults={'nombre': 'Quinta Test'})
        Compra.objects.create(unidad_negocio=unidad, uuid='AAAA-1111-BBBB-2222')

        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(uuid='AAAA-1111-BBBB-2222')
        )
        self.assertFalse(valido)
        self.assertTrue(es_duplicado)
        self.assertIn('duplicada', motivo)

    def test_factura_nueva_con_uuid_no_es_duplicada(self):
        from comercial.services import analizar_xml_compra
        valido, motivo, unidad_clave, rfc_r, tipo, uso, es_duplicado = analizar_xml_compra(
            _construir_cfdi(uuid='CCCC-3333-DDDD-4444')
        )
        self.assertTrue(valido)
        self.assertFalse(es_duplicado)


class CompraDeteccionAutomaticaTest(TestCase):
    """Regresión: subir un XML directo en 'Compras > Añadir' (sin pasar por
    la carga masiva) también debe detectar la unidad de negocio por el RFC
    receptor, y vincular/crear el Proveedor del catálogo — no solo la
    herramienta de carga masiva."""

    def setUp(self):
        from unittest.mock import patch
        # Compra.archivo_xml usa el storage default (Cloudflare R2 vía
        # django-storages), que intentaría subir de verdad al bucket
        # (requiere credenciales reales) — se simula el guardado para poder
        # probar el parseo del XML. exists() también se mockea: a diferencia
        # de RawMediaCloudinaryStorage, S3Storage.get_available_name() sí
        # llama exists() antes de guardar para evitar colisiones de nombre.
        parcheador_save = patch(
            'storages.backends.s3.S3Storage._save',
            side_effect=lambda name, content: name,
        )
        parcheador_save.start()
        self.addCleanup(parcheador_save.stop)
        parcheador_exists = patch(
            'storages.backends.s3.S3Storage.exists',
            return_value=False,
        )
        parcheador_exists.start()
        self.addCleanup(parcheador_exists.stop)

    def _crear_compra_con_xml(self, **kwargs_cfdi):
        from django.core.files.uploadedfile import SimpleUploadedFile
        xml = SimpleUploadedFile('factura.xml', _construir_cfdi(**kwargs_cfdi), content_type='application/xml')
        return Compra.objects.create(archivo_xml=xml)

    def test_detecta_unidad_negocio_por_rfc_receptor_sin_carga_masiva(self):
        from contabilidad.models import UnidadNegocio
        UnidadNegocio.objects.get_or_create(clave='QUINTA', defaults={'nombre': "Quinta Test"})

        compra = self._crear_compra_con_xml(rfc_receptor='PECE010202IA0')

        self.assertIsNotNone(compra.unidad_negocio)
        self.assertEqual(compra.unidad_negocio.clave, 'QUINTA')

    def test_no_sobreescribe_unidad_negocio_ya_asignada(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from contabilidad.models import UnidadNegocio

        UnidadNegocio.objects.get_or_create(clave='QUINTA', defaults={'nombre': "Quinta Test"})
        otros, _ = UnidadNegocio.objects.get_or_create(clave='OTROS', defaults={'nombre': 'Otros'})

        xml = SimpleUploadedFile(
            'factura.xml', _construir_cfdi(rfc_receptor='PECE010202IA0'), content_type='application/xml'
        )
        compra = Compra.objects.create(archivo_xml=xml, unidad_negocio=otros)

        self.assertEqual(compra.unidad_negocio.clave, 'OTROS')  # se respeta lo forzado manualmente

    def test_crea_proveedor_en_catalogo_si_no_existe(self):
        from comercial.models import Proveedor

        compra = self._crear_compra_con_xml(rfc_emisor='NUE010101XYZ', nombre_emisor='Proveedor Nuevo SA')

        self.assertIsNotNone(compra.proveedor)
        self.assertEqual(compra.proveedor.nombre, 'Proveedor Nuevo SA')
        self.assertEqual(compra.proveedor.rfc, 'NUE010101XYZ')
        self.assertTrue(Proveedor.objects.filter(nombre='Proveedor Nuevo SA').exists())

    def test_vincula_a_proveedor_existente_por_rfc(self):
        from comercial.models import Proveedor

        existente = Proveedor.objects.create(nombre='Nombre Distinto En Catálogo', rfc='EXI010101AAA')
        compra = self._crear_compra_con_xml(rfc_emisor='EXI010101AAA', nombre_emisor='Nombre Como Viene En El XML')

        self.assertEqual(compra.proveedor_id, existente.pk)
        # no debe crear un segundo Proveedor solo porque el nombre no coincide
        self.assertEqual(Proveedor.objects.filter(rfc='EXI010101AAA').count(), 1)

    def test_vincula_a_proveedor_existente_por_nombre_si_no_hay_rfc_match(self):
        from comercial.models import Proveedor

        existente = Proveedor.objects.create(nombre='Proveedor Sin Rfc Antes')
        compra = self._crear_compra_con_xml(rfc_emisor='NVO020202BBB', nombre_emisor='Proveedor Sin Rfc Antes')

        self.assertEqual(compra.proveedor_id, existente.pk)
        existente.refresh_from_db()
        self.assertEqual(existente.rfc, 'NVO020202BBB')  # se completa el RFC que faltaba

    def test_compra_manual_sin_xml_tambien_vincula_proveedor_por_nombre_capturado(self):
        """Aunque no haya XML, si se captura proveedor_nombre a mano, debe
        buscar/crear igual en el catálogo — no solo cuando viene de un CFDI."""
        compra = Compra.objects.create(proveedor_nombre='Ferretería Local')

        self.assertIsNotNone(compra.proveedor)
        self.assertEqual(compra.proveedor.nombre, 'Ferretería Local')


class CompraAdminEsDeducibleListEditableTest(TestCase):
    """es_deducible se puede editar en bloque desde el listado de Compras
    (list_editable), y el candado de Compra.save() —forzar No sin UUID—
    sigue aplicando sin importar qué formulario dispare el save()."""

    def test_es_deducible_es_editable_desde_el_listado(self):
        from comercial.admin import CompraAdmin

        self.assertIn('es_deducible', CompraAdmin.list_editable)

    def test_guardar_sin_uuid_no_persiste_deducible_true_sin_importar_el_llamador(self):
        """Mismo candado que CompraSinCFDINoDeducibleTest, pero disparado con
        el patrón real de un guardado desde list_editable: instanciar,
        forzar el campo y llamar a save() — no pasar por __init__/create()."""
        compra = Compra.objects.create(proveedor_nombre='Proveedor Sin Factura', total=Decimal('50.00'))
        self.assertFalse(compra.es_deducible)  # sin uuid, ya nace en No

        compra.es_deducible = True
        compra.save()
        compra.refresh_from_db()

        self.assertFalse(compra.es_deducible)


class BotonContratoNoGeneraDeInmediatoTest(TestCase):
    """Regresión: el botón 'Contrato' del listado de Cotizacion NO debe
    disparar la generación/subida de un PDF nuevo con solo hacer clic —
    antes apuntaba directo a generar_contrato, que crea un ContratoServicio
    y sube un PDF a Cloudinary en cada clic (sin verificar si ya existía
    uno, y sin borrar el anterior), inflando el consumo de storage."""

    def setUp(self):
        from django.contrib import admin

        from comercial.admin import CotizacionAdmin

        self.admin = CotizacionAdmin(Cotizacion, admin.site)
        self.cliente = Cliente.objects.create(nombre='Cliente Test')
        self.cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Evento Test',
            fecha_evento=date.today() + timedelta(days=30),
            estado='BORRADOR',
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=self.cot.pk).update(estado='CONFIRMADA')
        self.cot.refresh_from_db()

    def test_boton_apunta_al_formulario_no_a_generar_directo(self):
        html = str(self.admin.ver_contrato(self.cot))

        self.assertIn(f'/cotizacion/{self.cot.id}/contrato/"', html)
        self.assertNotIn('/contrato/generar/', html)

    def test_formulario_no_crea_contrato_en_un_get(self):
        """Visitar la pantalla intermedia (lo que hace el botón) no debe
        crear ningún ContratoServicio ni subir nada — solo lo hace un POST
        explícito desde ahí."""
        from comercial.models import ContratoServicio

        staff = User.objects.create_superuser('admin_test', password='x')
        login_superuser_con_totp(self.client, staff)

        response = self.client.get(f'/admin/comercial/cotizacion/{self.cot.id}/contrato/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(ContratoServicio.objects.filter(cotizacion=self.cot).count(), 0)


class SimuladorPagoTest(TestCase):
    """Simulador de pago (PagoAdmin): no debe crear ningún Pago, póliza ni
    solicitud de factura — solo calcula y muestra."""

    def setUp(self):
        self.staff = User.objects.create_superuser('simulador_admin', password='x')
        login_superuser_con_totp(self.client, self.staff)
        self.cliente = Cliente.objects.create(nombre='Cliente Simulador')
        self.cot = Cotizacion.objects.create(
            cliente=self.cliente, nombre_evento='Boda Simulada',
            fecha_evento=date.today() + timedelta(days=60),
            incluye_refrescos=False, incluye_cerveza=False,
            incluye_licor_nacional=False, incluye_licor_premium=False,
            incluye_cocteleria_basica=False, incluye_cocteleria_premium=False,
        )
        Cotizacion.objects.filter(pk=self.cot.pk).update(precio_final=Decimal('10000.00'))
        self.cot.refresh_from_db()
        self.url = '/admin/comercial/pago/simular/'

    def test_no_crea_nada_al_simular(self):
        respuesta = self.client.get(self.url, {
            'cotizacion_id': self.cot.pk, 'monto': '3000.00',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Pago.objects.count(), 0)
        from contabilidad.models import Poliza
        from facturacion.models import SolicitudFactura
        self.assertEqual(Poliza.objects.count(), 0)
        self.assertEqual(SolicitudFactura.objects.count(), 0)

    def test_calcula_saldo_y_desglose_correctos(self):
        respuesta = self.client.get(self.url, {
            'cotizacion_id': self.cot.pk, 'monto': '3000.00',
        })
        simulacion = respuesta.context['simulacion']
        self.assertEqual(simulacion['saldo_antes'], Decimal('10000.00'))
        self.assertEqual(simulacion['saldo_despues'], Decimal('7000.00'))
        self.assertEqual(simulacion['cerraria_cotizacion'], False)

    def test_monto_que_excede_el_saldo_da_error_sin_reventar(self):
        respuesta = self.client.get(self.url, {
            'cotizacion_id': self.cot.pk, 'monto': '999999.00',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertIsNone(respuesta.context['simulacion'])
        self.assertIsNotNone(respuesta.context['error_monto'])
        self.assertEqual(Pago.objects.count(), 0)

    def test_monto_que_cierra_la_cotizacion_lo_marca(self):
        respuesta = self.client.get(self.url, {
            'cotizacion_id': self.cot.pk, 'monto': '10000.00',
        })
        simulacion = respuesta.context['simulacion']
        self.assertTrue(simulacion['cerraria_cotizacion'])

    def test_busqueda_por_folio_encuentra_la_cotizacion(self):
        respuesta = self.client.get(self.url, {'q': f'COT-{self.cot.pk}'})
        encontradas = respuesta.context['cotizaciones_encontradas']
        self.assertIn(self.cot, encontradas)

    def test_busqueda_por_nombre_de_cliente(self):
        respuesta = self.client.get(self.url, {'q': 'Cliente Simulador'})
        encontradas = respuesta.context['cotizaciones_encontradas']
        self.assertIn(self.cot, encontradas)

    def test_un_pago_real_existente_no_se_ve_afectado_por_simular(self):
        """Simular no debe tocar el saldo real: un pago real ya registrado
        sigue contando igual antes y después de correr una simulación."""
        Pago.objects.create(
            cotizacion=self.cot, monto=Decimal('1000.00'),
            metodo='EFECTIVO', usuario=self.staff,
        )
        self.assertEqual(self.cot.saldo_pendiente(), Decimal('9000.00'))

        self.client.get(self.url, {'cotizacion_id': self.cot.pk, 'monto': '5000.00'})

        self.cot.refresh_from_db()
        self.assertEqual(self.cot.saldo_pendiente(), Decimal('9000.00'))
        self.assertEqual(Pago.objects.count(), 1)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ExcluirComprasSueldosTest(TestCase):
    """Las compras ya cargadas con CFDI al régimen de sueldos (605) salen de la
    contabilidad: su póliza se cancela y la compra se borra, salvo que esté
    ligada al banco."""

    def _compra_con_poliza(self, regimen, uuid):
        from django.contrib.contenttypes.models import ContentType
        from django.core.files.uploadedfile import SimpleUploadedFile

        from contabilidad.models import Poliza, UnidadNegocio
        from contabilidad.signals import get_usuario_sistema

        xml = SimpleUploadedFile('f.xml', _construir_cfdi(uuid=uuid, regimen_receptor=regimen))
        compra = Compra.objects.create(archivo_xml=xml)
        unidad, _ = UnidadNegocio.objects.get_or_create(clave='QUINTA', defaults={'nombre': 'Quinta'})
        Poliza.objects.filter(content_type=ContentType.objects.get_for_model(Compra), object_id=compra.pk).delete()
        poliza = Poliza.objects.create(
            tipo='E', folio=Poliza.siguiente_folio('E', date(2026, 9, 1)), fecha=date(2026, 9, 1),
            concepto='Compra', unidad_negocio=unidad, estado='APLICADA', origen='COMPRA',
            content_type=ContentType.objects.get_for_model(Compra), object_id=compra.pk,
            created_by=get_usuario_sistema(),
        )
        return compra, poliza

    def test_simula_por_defecto_y_cancela_solo_las_de_sueldos(self):
        from io import StringIO

        from django.core.management import call_command

        compra_sueldos, sueldos = self._compra_con_poliza('605', 'U-605')
        compra_resico, resico = self._compra_con_poliza('626', 'U-626')

        out = StringIO()
        call_command('excluir_compras_sueldos', stdout=out)
        sueldos.refresh_from_db()
        self.assertEqual(sueldos.estado, 'APLICADA')
        self.assertIn('régimen 605', out.getvalue())

        call_command('excluir_compras_sueldos', '--aplicar', stdout=StringIO())
        sueldos.refresh_from_db()
        resico.refresh_from_db()
        self.assertEqual(sueldos.estado, 'CANCELADA')
        self.assertEqual(resico.estado, 'APLICADA')
        self.assertFalse(Compra.objects.filter(pk=compra_sueldos.pk).exists())
        self.assertTrue(Compra.objects.filter(pk=compra_resico.pk).exists())

    def test_ids_excluye_compras_cuyo_xml_no_se_puede_leer(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        compra, poliza = self._compra_con_poliza('626', 'U-PERDIDO')
        compra.archivo_xml.storage.delete(compra.archivo_xml.name)

        out = StringIO()
        call_command('excluir_compras_sueldos', stdout=out)
        self.assertIn('XML ilegible', out.getvalue())

        call_command('excluir_compras_sueldos', '--ids', str(compra.pk), '--aplicar', stdout=StringIO())
        poliza.refresh_from_db()
        self.assertEqual(poliza.estado, 'CANCELADA')
        self.assertFalse(Compra.objects.filter(pk=compra.pk).exists())

        with self.assertRaises(CommandError):
            call_command('excluir_compras_sueldos', '--ids', '999999', stdout=StringIO())
