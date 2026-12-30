"""
Datos de demostración del manual (Issue #507). TODO es inventado: nombres,
teléfonos, folios e importes. Las capturas nunca salen de datos reales.

Solo se corre dentro de la base temporal que levanta `generar_capturas_manual`.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.utils import timezone

CLAVE_DEMO = 'demo-manual-no-real'   # contraseña de los usuarios de demostración (base temporal)
USUARIOS = {   # rol -> (usuario, grupo, superusuario)
    'DIRECCION': ('demo_direccion', None, True),
    'ENCARGADO': ('demo_encargado', 'Encargado', False),
    'VENTAS': ('demo_vendedor', 'Ventas', False),
    'CONTADOR': ('demo_contador', 'Contabilidad', False),
    'TODOS': ('demo_equipo', None, False),
}
NOMBRES = {'DIRECCION': 'Dirección Demo', 'ENCARGADO': 'Encargado Demo', 'VENTAS': 'Vendedora Demo',
           'CONTADOR': 'Contador Demo', 'TODOS': 'Equipo Demo'}


def sembrar_usuarios():
    """Un usuario por rol, con los mismos grupos que usa el equipo real."""
    call_command('crear_grupos_permisos', verbosity=0)
    for rol, (nombre, grupo, superusuario) in USUARIOS.items():
        usuario, _ = User.objects.get_or_create(username=nombre, defaults={
            'first_name': NOMBRES[rol].split()[0], 'last_name': 'Demo',
            'is_staff': True, 'is_superuser': superusuario})
        usuario.set_password(CLAVE_DEMO)
        usuario.save()
        if grupo:
            usuario.groups.add(Group.objects.get_or_create(name=grupo)[0])


def sembrar_datos():
    """Clientes, cotizaciones, pagos, cuenta bancaria, estados de cuenta y correos inventados."""
    from comercial.models import Cliente, Cotizacion, ItemCotizacion, Pago
    from contabilidad.models import (
        CorreoEstadoCuenta,
        CuentaBancaria,
        CuentaContable,
        EstadoCuentaBancario,
        UnidadNegocio,
    )

    hoy = timezone.localdate()
    ficticios = [
        ('Cliente de Ejemplo Uno', '9990000001', 'Fiesta de ejemplo', 90, Decimal('18000.00')),
        ('Cliente de Ejemplo Dos', '9990000002', 'Pasadía de ejemplo', 45, Decimal('6000.00')),
        ('Cliente de Ejemplo Tres', '9990000003', 'Evento de prueba', 120, Decimal('25000.00')),
    ]
    for i, (nombre, telefono, evento, dias, precio) in enumerate(ficticios, start=1):
        cliente = Cliente.objects.create(nombre=nombre, tipo_persona='FISICA', telefono=telefono)
        cotizacion = Cotizacion.objects.create(
            cliente=cliente, nombre_evento=evento, fecha_evento=hoy + timedelta(days=dias),
            incluye_refrescos=False)
        ItemCotizacion.objects.create(cotizacion=cotizacion, descripcion='Servicio de ejemplo', cantidad=1,
                                      precio_unitario=precio)
        if i < 3:
            Pago.objects.create(cotizacion=cotizacion, tipo='INGRESO', concepto='VENTA',
                                monto=(precio / 2).quantize(Decimal('0.01')),
                                metodo='EFECTIVO' if i == 1 else 'TRANSFERENCIA',
                                referencia='' if i == 1 else 'EJEMPLO-0001',
                                fecha_pago=hoy - timedelta(days=3 * i))

    cuenta = CuentaBancaria.objects.create(
        nombre='Banco de ejemplo', banco='BBVA', clabe='000000000000000000',
        cuenta_contable=CuentaContable.objects.get(codigo_sat='102.02.01'),
        unidad_negocio=UnidadNegocio.objects.get(clave='QUINTA'))
    mes_pasado = (hoy.replace(day=1) - timedelta(days=1))
    estado = EstadoCuentaBancario.objects.create(
        cuenta_bancaria=cuenta, banco='BBVA', periodo_mes=mes_pasado.month, periodo_anio=mes_pasado.year,
        formato='PDF', estado='PROCESADO', origen='CORREO', fecha_corte_real=mes_pasado,
        saldo_inicial_estado=Decimal('10000.00'), saldo_final_estado=Decimal('24000.00'),
        archivo=ContentFile(b'%PDF-1.4 demostracion', name='estado-demo.pdf'))
    for dias, resultado in ((3, 'PROCESADO'), (4, 'ERROR'), (33, 'PROCESADO')):
        CorreoEstadoCuenta.objects.create(
            message_id=f'<demo-{dias}@ejemplo.invalid>', remitente='avisos@banco-ejemplo.invalid',
            asunto='Estado de cuenta de ejemplo', recibido_en=timezone.now() - timedelta(days=dias),
            resultado=resultado, estado_cuenta=estado if resultado == 'PROCESADO' else None,
            detalle='' if resultado == 'PROCESADO' else 'Ejemplo de error de lectura.',
            archivo_eml=ContentFile(b'From: avisos@banco-ejemplo.invalid\n', name='demo.eml'))

    sembrar_ventas(hoy)
    sembrar_operaciones(hoy)


def sembrar_ventas(hoy):
    """Una vendedora de ejemplo con condiciones, una venta con la mitad pagada y una visita atendida:
    lo que muestra «Mis comisiones» (datos inventados, nunca reales)."""
    from comercial.models import Cliente, Cotizacion, ItemCotizacion, Pago, Producto
    from comunicacion.models import Visita
    from nomina.models import CondicionesPago, Empleado, EscalonComision
    from nomina.services_expediente import aceptar_condiciones
    from ventas import services_comisiones

    vendedora = Empleado.objects.create(nombre='Vendedora Demo', puesto='VENTAS', telefono='9990000099')
    Empleado.objects.filter(pk=vendedora.pk).update(usuario=User.objects.get(username=USUARIOS['VENTAS'][0]))
    vendedora.refresh_from_db()
    condiciones = CondicionesPago.objects.create(
        empleado=vendedora, vigente_desde=hoy - timedelta(days=60), pago_visita=Decimal('100.00'),
        tope_visitas_semana=5, porcentaje_extras=Decimal('0.05'))
    for desde, monto in ((1, '350.00'), (13, '500.00')):
        EscalonComision.objects.create(condiciones=condiciones, desde_contratacion=desde, monto=Decimal(monto))
    aceptar_condiciones(condiciones)

    cliente = Cliente.objects.create(nombre='Cliente de Ejemplo Cuatro', tipo_persona='FISICA', telefono='9990000004')
    cot = Cotizacion.objects.create(cliente=cliente, nombre_evento='Boda de ejemplo',
                                    fecha_evento=hoy + timedelta(days=75), incluye_refrescos=False)
    renta = Producto.objects.create(nombre='Renta de ejemplo', precio_venta_fijo=Decimal('14000.00'),
                                    rol_cotizador='BASE_EVENTO')
    ItemCotizacion.objects.create(cotizacion=cot, producto=renta, cantidad=1, precio_unitario=Decimal('14000.00'))
    ItemCotizacion.objects.create(cotizacion=cot, descripcion='Extra de ejemplo', cantidad=1,
                                  precio_unitario=Decimal('3000.00'))
    Cotizacion.objects.filter(pk=cot.pk).update(vendedor=vendedora, vendedor_origen='COTIZO', estado='CONFIRMADA')
    cot.refresh_from_db()
    Pago.objects.bulk_create([Pago(cotizacion=cot, tipo='INGRESO', concepto='VENTA', metodo='TRANSFERENCIA',
                                   monto=(cot.precio_final / 2).quantize(Decimal('0.01')), fecha_pago=hoy,
                                   referencia='EJEMPLO-0002')])
    services_comisiones.sincronizar(cot)
    visita = Visita.objects.create(nombre='Visitante de ejemplo', telefono='9990000005', estado='CONFIRMADA',
                                   inicio=timezone.now() - timedelta(hours=2), vendedor=vendedora,
                                   resultado='ATENDIDA')
    services_comisiones.devengar_visita(visita)



def sembrar_operaciones(hoy):
    """Un día de actividades con todas las situaciones del tablero y tres semanas de historia (datos inventados)."""
    from datetime import datetime, time

    from nomina.models import Empleado
    from operaciones.models import ItemChecklist, PlantillaChecklist, TareaProgramada

    ana, luis, rosa = (Empleado.objects.create(nombre=f'{nombre} Demo', puesto='STAFF', telefono=f'99900001{n}0')
                       for n, nombre in enumerate(('Ana', 'Luis', 'Rosa'), start=1))
    alberca = PlantillaChecklist.objects.create(
        nombre='Limpieza profunda de la alberca', tipo='MANTENIMIENTO_RECURRENTE', area='ALBERCA', cadencia='QUINCENAL',
        dias_semana='0,3', fecha_inicio=hoy, responsable_default=ana, pide_foto=True, hora_limite_default=time(12))
    for orden, texto in enumerate(('Aspirar el fondo hasta que no quede tierra', 'Cepillar paredes y escalones, sin verdín',
                                   'Medir cloro y pH y anotarlos'), start=1):
        ItemChecklist.objects.create(plantilla=alberca, orden=orden, texto=texto)

    def tarea(titulo, area, quien, puntos, dia=hoy, limite=time(23, 30), termino=None, **extra):
        t = TareaProgramada.objects.create(
            titulo_propio=titulo, area=area, responsable=quien, fecha=dia, hora_entrada=time(0, 5), hora_limite=limite,
            estado_operativo='ENVIADO', completada_en=termino and timezone.make_aware(datetime.combine(dia, termino)), **extra)
        t.copiar_puntos(puntos)
        return t

    jardin = ('Pasto cortado y recogido', 'Setos parejos', 'Riego hecho')
    banos = ('Sanitarios y lavabos sin manchas', 'Piso seco y sin cabello', 'Papel y jabón completos')
    tarea('Limpieza de baños', 'BANOS', rosa, banos, termino=time(0, 10), pide_foto=True)
    tarea('Podar los jardines', 'JARDIN', luis, jardin)
    tarea('Lavar mesas y sillas', 'SALON', luis, ('Mesas sin manchas', 'Sillas apiladas'), termino=time(0, 8), revision='APROBADA')
    tarea('Revisar extintores', 'INSTALACIONES', ana, ('Manómetro en verde',), limite=time(0, 6))
    tarea('Acomodar la bodega', 'GENERAL', None, ('Pasillo libre',))
    for n in range(1, 22):
        dia = hoy - timedelta(days=n)
        revisada = {'revision': 'APROBADA', 'revisada_en': timezone.now()}
        tarea('Limpieza de baños', 'BANOS', rosa, banos, dia, time(12), time(11), **revisada)
        t = tarea('Podar los jardines', 'JARDIN', luis, jardin, dia, time(12), time(11 if n % 3 else 13),
                  correcciones=int(n % 4 == 0), **revisada)
        if n % 4 == 0:
            t.puntos.filter(orden=2).update(fallas=1)
        if n % 5:
            tarea('Limpieza de la alberca', 'ALBERCA', ana, ('Agua clara',), dia, time(12), time(10), **revisada)
        elif n > 14:
            tarea('Limpieza de la alberca', 'ALBERCA', ana, ('Agua clara',), dia, time(12))
