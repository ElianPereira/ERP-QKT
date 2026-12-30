"""
Recibos semanales de nómina desde la asistencia de Jibble.

`generar_semana()` corre sola cada mañana sobre la semana cerrada (lunes a
domingo) y se puede repetir: quien ya tiene un recibo de esa semana, aunque esté
cancelado o se haya capturado a mano, no recibe otro. Lo que no se puede pagar
con certeza no se adivina: queda como pendiente para Dirección.
"""
import unicodedata
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from core_erp.documentos import nombre_archivo, render_pdf

from .models import Empleado, ReciboNomina
from .services_jibble import MINIMO_SEGUNDOS, JibbleService

DIAS = ('Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom')
CENTAVO = Decimal('0.01')
FRACCION_COMPLETA = 54 * 60  # regla del 90 %: la hora se completa desde 54 minutos


def _centavos(valor) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def horas_a_pagar(segundos: int) -> int:
    """Horas enteras: la fracción cuenta solo si llega a 54 minutos."""
    horas, resto = divmod(segundos, 3600)
    return horas + (resto >= FRACCION_COMPLETA)


def calcular_recibo(tarifa, dias) -> dict:
    """Totales del recibo, sin guardar nada."""
    filas = []
    for d in dias:
        horas, resto = divmod(d['segundos'], 3600)
        a_pagar = horas_a_pagar(d['segundos'])
        filas.append({
            **d, 'dia': DIAS[d['fecha'].weekday()],
            'horas_fmt': f'{horas}:{resto // 60:02d}:{resto % 60:02d}', 'horas_a_pagar_fmt': f'{a_pagar}:00',
            'horas_a_pagar': a_pagar, 'fue_recortado': a_pagar * 3600 < d['segundos'],
        })
    reales = _centavos(Decimal(sum(d['segundos'] for d in dias)) / 3600)
    pagadas = Decimal(sum(f['horas_a_pagar'] for f in filas))
    total, sin_redondeo = _centavos(pagadas * tarifa), _centavos(reales * tarifa)
    return {
        'filas': filas, 'tarifa': tarifa, 'horas_reales': reales, 'horas_a_pagar': pagadas,
        'ajuste_horas': reales - pagadas, 'total': total, 'sin_redondeo': sin_redondeo,
        'ajuste_dinero': sin_redondeo - total,
    }


@transaction.atomic
def generar_recibo(empleado, dias, inicio, fin) -> ReciboNomina:
    """Recibo con su PDF, todo o nada: sin PDF no queda recibo."""
    calculo = calcular_recibo(empleado.tarifa_base, dias)
    recibo = ReciboNomina.objects.create(
        empleado=empleado, periodo=f'{inicio:%Y-%m-%d} al {fin:%Y-%m-%d}',
        horas_trabajadas=calculo['horas_a_pagar'], tarifa_aplicada=calculo['tarifa'],
        total_pagado=calculo['total'],
    )
    pdf = render_pdf('nomina/recibo_nomina.html', {
        'titulo': 'Recibo de nómina', 'empleado': empleado, 'folio': f'NOM-{recibo.pk:03d}',
        'inicio': inicio, 'fin': fin, 'fecha_emision': timezone.localtime(), **calculo,
    })
    recibo.archivo_pdf.save(nombre_archivo('Nomina', empleado.nombre, inicio), ContentFile(pdf))
    return recibo


def _clave(nombre) -> str:
    """Nombre sin acentos, mayúsculas ni espacios de más, para comparar Jibble con el ERP."""
    plano = unicodedata.normalize('NFKD', nombre or '').encode('ascii', 'ignore').decode()
    return ' '.join(plano.upper().split())


def semana_cerrada(hoy=None):
    """(lunes, domingo) de la semana anterior a `hoy`."""
    from .services_aprobacion import semana_de

    return semana_de((hoy or timezone.localdate()) - timedelta(days=7))


def _con_recibo(inicio, fin) -> set:
    from reportes.services.operacion import inicio_del_recibo

    return {r.empleado_id for r in ReciboNomina.objects.all() if inicio <= inicio_del_recibo(r) <= fin}


def generar_semana(inicio, fin, *, simular=False) -> dict:
    """Genera los recibos que falten. Lee toda la asistencia antes de escribir el primero."""
    jibble = JibbleService()
    jibble.autenticar()
    asistencia = jibble.asistencia(inicio, fin)

    empleados = {}
    for e in Empleado.objects.filter(activo=True):
        empleados.setdefault(_clave(e.nombre), []).append(e)
    ya_tienen = _con_recibo(inicio, fin)
    resumen = {'personas': len(asistencia), 'generados': 0, 'ya_estaban': 0, 'total': Decimal('0'), 'revisar': []}

    por_empleado = {}
    for persona in asistencia.values():
        nombre = persona['nombre']
        dias = [d for d in persona['dias'] if d['segundos'] > MINIMO_SEGUNDOS]
        abiertos = [d['fecha'] for d in persona['dias'] if d['entrada'] != '-' and d['salida'] == '-']
        if abiertos:
            resumen['revisar'].append(
                f'{nombre}: sin checada de salida el {", ".join(f"{f:%d/%m}" for f in abiertos)}; revisa sus horas')
        if not dias:
            continue
        iguales = empleados.get(_clave(nombre), [])
        if len(iguales) != 1:
            motivo = 'hay más de un empleado activo con ese nombre' if iguales else 'no está entre los empleados activos'
            resumen['revisar'].append(f'{nombre}: {motivo}; no se generó su recibo')
            continue
        if iguales[0].contratacion == 'EVENTUAL':
            continue  # se le paga por evento en Nómina → Eventuales: un recibo semanal le pagaría doble
        por_empleado.setdefault(iguales[0].pk, (iguales[0], []))[1].append((nombre, dias))

    for pk, (empleado, hojas) in por_empleado.items():
        if len(hojas) > 1:
            resumen['revisar'].append(f'{empleado.nombre}: aparece dos veces en Jibble; no se generó su recibo')
        elif pk in ya_tienen:
            resumen['ya_estaban'] += 1
        else:
            dias = hojas[0][1]
            resumen['total'] += calcular_recibo(empleado.tarifa_base, dias)['total']
            if not simular:
                generar_recibo(empleado, dias, inicio, fin)
            resumen['generados'] += 1

    if resumen['revisar'] and not simular:
        _avisar(inicio, fin, resumen['revisar'])
    return resumen


def _avisar(inicio, fin, renglones):
    from comunicacion.services_pendientes import registrar_pendiente

    registrar_pendiente(
        titulo=f'Nómina del {inicio:%d/%m} al {fin:%d/%m}: {len(renglones)} por revisar',
        detalle='\n'.join(renglones), rol='DIRECCION', clave_idempotencia=f'nomina_jibble:{inicio}',
    )
