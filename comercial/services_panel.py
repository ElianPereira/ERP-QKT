"""
Panel de inicio del ERP (`/admin/`): qué atender hoy, cómo va el mes y qué viene.

SOLO LECTURA. Cada cifra sale del servicio que ya la define (Indicadores, cobranza, caja,
pagos recibidos, cumplimiento): aquí no se redefine ninguna, así el panel nunca dice algo distinto
que su pantalla de detalle, a la que siempre enlaza.

Quién ve qué: cada bloque pide el permiso de su área. Venta contra meta, utilidad, cobrado y venta por mes son
solo de Dirección (superusuario), igual que Indicadores. El personal de ventas (grupo Ventas) no ve
dinero: ni siquiera se calcula (Issue #505).

Un bloque que falle se registra en el log y no se pinta: el inicio del ERP nunca se cae por un dato.
"""
import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Min, Q, Sum
from django.urls import reverse
from django.utils import timezone

from ventas.permisos import es_vendedor

from .disponibilidad import bloqueos_activos, rango_traslapa
from .models import Compra, Cotizacion
from .services_cobranza import fecha_liquidacion

logger = logging.getLogger(__name__)

CERO = Decimal('0.00')
TOLERANCIA_SALDO = Decimal('0.50')   # la misma de Cartera y de `Pago.clean()`
VENTA_REAL = ('CONFIRMADA', 'EJECUTADA', 'CERRADA')
ABIERTAS = ('BORRADOR', 'COTIZADA')
SEMANAS_CALENDARIO = 8
SERVICIOS_AGENDA = 6
MESES_ADELANTE = 6
DIAS_FACTURA_ATRASADA = 3
MESES = ('ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic')


def _seguro(funcion, *args):
    try:
        return funcion(*args)
    except Exception:
        logger.exception('Panel de inicio: falló el bloque %s', funcion.__name__)
        return None


def _lista(modelo: str, filtros: str = '') -> str:
    return reverse(f'admin:{modelo}_changelist') + (f'?{filtros}' if filtros else '')


def _dias(n: int) -> str:
    if n == 0:
        return 'hoy'
    if n == 1:
        return 'mañana'
    if n < 0:
        return f'hace {-n} día' + ('s' if n != -1 else '')
    return f'en {n} días'


def _cuantos(n: int, singular: str, plural: str) -> str:
    return f'{n} {singular if n == 1 else plural}'


def _mismo_corte_mes_anterior(hoy):
    """(primer día, mismo día) del mes anterior, para comparar a la misma altura del mes."""
    fin_anterior = hoy.replace(day=1) - timedelta(days=1)
    return fin_anterior.replace(day=1), fin_anterior.replace(day=min(hoy.day, fin_anterior.day))


# ───────────────────────────── Indicadores del mes ─────────────────────────────

def mes_contra_meta(hoy) -> dict:
    from indicadores.services.tablero import TableroService
    return TableroService.este_mes(hoy.year, hoy.month, hoy)


def cobrado(hoy) -> dict:
    """Dinero que entró en el mes (neto de reembolsos, sin cortesías) contra el mes anterior a la misma fecha."""
    from reportes.services.comercial import PagosRecibidosService

    actual = PagosRecibidosService.generar(hoy.replace(day=1), hoy)
    anterior = PagosRecibidosService.generar(*_mismo_corte_mes_anterior(hoy))['neto']
    return {'neto': actual['neto'], 'pagos': actual['count'], 'anterior': anterior,
            'diferencia': actual['neto'] - anterior, 'diferencia_abs': abs(actual['neto'] - anterior)}


def por_cobrar(hoy) -> dict:
    """Saldo de las ventas confirmadas o ya realizadas. Vencido = pasó su fecha límite para liquidar."""
    filas, total, vencido = [], CERO, CERO
    ventas = Cotizacion.anotar_pagado_neto(
        Cotizacion.objects.filter(estado__in=('CONFIRMADA', 'EJECUTADA'), es_historica=False))
    for cot in ventas:
        saldo = cot.precio_final - cot.pagado_neto
        if saldo <= TOLERANCIA_SALDO:
            continue
        limite = fecha_liquidacion(cot)
        total += saldo
        if limite < hoy:
            vencido += saldo
        filas.append({'id': cot.pk, 'saldo': saldo, 'limite': limite, 'vencido': limite < hoy})
    return {'total': total, 'vencido': vencido, 'ventas': len(filas),
            'n_vencidas': sum(1 for f in filas if f['vencido']), 'por_id': {f['id']: f for f in filas}}


def disponible() -> dict:
    """Dinero según libros: cuentas bancarias activas más la caja."""
    from comunicacion.services_direccion import caja_segun_libros
    from contabilidad.services_caja import saldo_caja

    bancos, efectivo = caja_segun_libros(), saldo_caja()
    return {'bancos': bancos, 'efectivo': efectivo, 'total': bancos + efectivo}


def vendido_por_mes(hoy, equilibrio=None) -> list:
    """Venta neta (sin IVA) ya cerrada de este mes y los siguientes: cuánto del futuro está vendido."""
    from indicadores.services.base import mes_rango, venta_neta, ventas_reales

    meses, anio, mes = [], hoy.year, hoy.month
    for _ in range(MESES_ADELANTE):
        meses.append((anio, mes))
        anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)
    montos = {m: [CERO, 0] for m in meses}
    for cot in ventas_reales(mes_rango(*meses[0])[0], mes_rango(*meses[-1])[1]):
        fila = montos[(cot.fecha_evento.year, cot.fecha_evento.month)]
        fila[0] += venta_neta(cot)
        fila[1] += 1
    tope = max([m[0] for m in montos.values()] + [equilibrio or CERO])
    return [{
        'etiqueta': f'{MESES[m - 1]} {a}', 'monto': monto, 'ventas': _cuantos(n, 'servicio', 'servicios'),
        'ancho': int((monto * 100 / tope).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) if tope else 0,
        'cubre': bool(equilibrio) and monto >= equilibrio,
        'marca': int(equilibrio * 100 / tope) if equilibrio and tope else None,
    } for (a, m), (monto, n) in montos.items()]


def embudo(hoy, con_marketing: bool) -> list:
    """Lo que entró este mes en cada paso, contra el mes anterior a la misma fecha. No es una cohorte:
    una venta de hoy puede venir de una solicitud del mes pasado."""
    from comunicacion.models import Visita

    periodos = ((hoy.replace(day=1), hoy), _mismo_corte_mes_anterior(hoy))

    def fila(etiqueta, url, contar):
        actual, anterior = (contar(*p) for p in periodos)
        return {'etiqueta': etiqueta, 'url': url, 'valor': actual, 'anterior': anterior,
                'diferencia': actual - anterior}

    def contrataciones(desde, hasta):
        # No hay fecha de confirmación guardada: el primer pago es lo que aparta la fecha.
        return (Cotizacion.objects.filter(estado__in=VENTA_REAL, es_historica=False)
                .annotate(primer_pago=Min('pagos__fecha_pago', filter=Q(pagos__tipo='INGRESO')))
                .filter(primer_pago__range=(desde, hasta)).count())

    filas = []
    if con_marketing:
        from marketing.models import Lead
        filas.append(fila('Prospectos nuevos', reverse('marketing:tablero'), lambda d, h: Lead.objects.filter(
            fecha_primer_contacto__date__range=(d, h)).count()))
    filas += [
        fila('Cotizaciones', _lista('comercial_cotizacion'), lambda d, h: Cotizacion.objects.filter(
            created_at__date__range=(d, h), es_historica=False).count()),
        fila('Visitas a la Quinta', _lista('comunicacion_visita'), lambda d, h: Visita.objects.filter(
            estado='CONFIRMADA', inicio__date__range=(d, h)).exclude(resultado='NO_LLEGO').count()),
        fila('Contrataciones', _lista('comercial_cotizacion', 'estado__exact=CONFIRMADA'), contrataciones),
    ]
    tope = max(f['valor'] for f in filas) or 1
    for f in filas:
        f['ancho'] = f['valor'] * 100 // tope
    return filas


# ───────────────────────────── Por atender ─────────────────────────────

def _pendientes(usuario, hoy, cobranza):
    from comunicacion.models import Pendiente
    from comunicacion.services_pendientes import sin_los_de_direccion

    abiertos = Pendiente.objects.filter(estado='ABIERTO')
    if not usuario.is_superuser:
        abiertos = sin_los_de_direccion(abiertos)
    datos = abiertos.aggregate(n=Count('pk'), urgentes=Count('pk', filter=Q(severidad='URGENTE')),
                               vencidos=Count('pk', filter=Q(vence_en__lt=timezone.now())))
    if not datos['n']:
        return None
    partes = [_cuantos(datos['urgentes'], 'urgente', 'urgentes')] if datos['urgentes'] else []
    if datos['vencidos']:
        partes.append(_cuantos(datos['vencidos'], 'fuera de plazo', 'fuera de plazo'))
    return {'n': datos['n'], 'titulo': 'Pendientes en la bandeja', 'detalle': ' · '.join(partes) or 'Dentro de plazo',
            'tono': 'error' if datos['urgentes'] or datos['vencidos'] else 'alerta', 'icono': 'fa-clipboard-list',
            'url': _lista('comunicacion_pendiente', 'estado__exact=ABIERTO')}


def _chats(usuario, hoy, cobranza):
    from comunicacion.models import ConversacionWhatsApp

    n = ConversacionWhatsApp.objects.filter(requiere_humano=True).count()
    return n and {'n': n, 'titulo': 'Chats que esperan a una persona', 'detalle': 'Kooxi está en pausa en ellos',
                  'tono': 'error', 'icono': 'fa-comments', 'url': _lista('comunicacion_conversacionwhatsapp')}


def _visitas_por_confirmar(usuario, hoy, cobranza):
    from comunicacion.models import Visita

    datos = Visita.objects.filter(estado='POR_CONFIRMAR', inicio__gte=timezone.now()).aggregate(
        n=Count('pk'), primera=Min('inicio'))
    if not datos['n']:
        return None
    dias = (timezone.localdate(datos['primera']) - hoy).days
    return {'n': datos['n'], 'titulo': 'Visitas por confirmar', 'detalle': f'La más próxima es {_dias(dias)}',
            'tono': 'error' if dias <= 1 else 'alerta', 'icono': 'fa-map-marker-alt',
            'url': _lista('comunicacion_visita', 'estado__exact=POR_CONFIRMAR')}


def _saldos_vencidos(usuario, hoy, cobranza):
    if not cobranza or not cobranza['n_vencidas']:
        return None
    return {'n': cobranza['n_vencidas'], 'titulo': 'Saldos con la fecha límite vencida',
            'detalle': f'${cobranza["vencido"]:,.2f} por cobrar', 'tono': 'error', 'icono': 'fa-hand-holding-usd',
            'url': reverse('cartera_cxc')}


def _impuestos(usuario, hoy, cobranza):
    from contabilidad.models_impuestos import DeclaracionImpuesto

    datos = DeclaracionImpuesto.objects.filter(estado__in=('POR_REVISAR', *DeclaracionImpuesto.ABIERTAS)).aggregate(
        n=Count('pk'), total=Sum('importe_a_pagar'), vence=Min('vencimiento'))
    if not datos['n']:
        return None
    detalle, tono = f'${datos["total"] or CERO:,.2f}', 'alerta'
    if datos['vence']:
        dias = (datos['vence'] - hoy).days
        detalle += f' · {"venció" if dias < 0 else "vence"} {_dias(dias)}'
        tono = 'error' if dias <= 3 else 'alerta'
    return {'n': datos['n'], 'titulo': 'Declaraciones por pagar o revisar', 'detalle': detalle, 'tono': tono,
            'icono': 'fa-percent', 'url': _lista('contabilidad_declaracionimpuesto')}


def _facturas(usuario, hoy, cobranza):
    from facturacion.models import SolicitudFactura

    limite = timezone.now() - timedelta(days=DIAS_FACTURA_ATRASADA)
    datos = SolicitudFactura.objects.filter(estado__in=('PENDIENTE', 'ENVIADA'), fecha_solicitud__lt=limite).aggregate(
        n=Count('pk'), primera=Min('fecha_solicitud'))
    if not datos['n']:
        return None
    dias = (timezone.localdate(datos['primera']) - hoy).days
    return {'n': datos['n'], 'titulo': 'Facturas que el contador no ha entregado',
            'detalle': f'La más antigua se pidió {_dias(dias)}', 'tono': 'alerta', 'icono': 'fa-file-invoice',
            'url': _lista('facturacion_solicitudfactura')}


def _compras(usuario, hoy, cobranza):
    datos = Compra.objects.filter(categoria='SIN_CLASIFICAR').aggregate(n=Count('pk'), total=Sum('total'))
    return datos['n'] and {
        'n': datos['n'], 'titulo': 'Compras sin clasificar',
        'detalle': f'${datos["total"] or CERO:,.2f} sin categoría de gasto', 'tono': 'info', 'icono': 'fa-tags',
        'url': _lista('comercial_compra', 'categoria__exact=SIN_CLASIFICAR')}


def _tramites(usuario, hoy, cobranza):
    from cumplimiento.services import POR_VENCER, VENCIDO, resumen_tablero

    conteo = resumen_tablero(hoy)['conteo']
    n = conteo[VENCIDO] + conteo[POR_VENCER]
    return n and {
        'n': n, 'titulo': 'Trámites por renovar',
        'detalle': _cuantos(conteo[VENCIDO], 'vencido', 'vencidos') + f' · {conteo[POR_VENCER]} por vencer',
        'tono': 'error' if conteo[VENCIDO] else 'alerta', 'icono': 'fa-stamp',
        'url': reverse('cumplimiento:tablero')}


def _decisiones(usuario, hoy, cobranza):
    from marketing.models import Decision

    n = Decision.objects.filter(estado=Decision.PENDIENTE, expira_en__gt=timezone.now()).count()
    return n and {'n': n, 'titulo': 'Decisiones de pauta por aprobar', 'detalle': 'Propuestas con tus números',
                  'tono': 'info', 'icono': 'fa-bullhorn', 'url': reverse('marketing:tablero')}


def _actividades(usuario, hoy, cobranza):
    from operaciones.services_supervision import por_atender as actividades

    datos = actividades()
    n = datos['atrasadas'] + datos['por_revisar']
    return n and {
        'n': n, 'titulo': 'Actividades de la Quinta',
        'detalle': _cuantos(datos['atrasadas'], 'atrasada', 'atrasadas') + f' · {datos["por_revisar"]} por revisar',
        'tono': 'error' if datos['atrasadas'] else 'info', 'icono': 'fa-hard-hat', 'url': reverse('operaciones:tablero')}


# (bloque, permiso que lo muestra, si lo ve el personal de ventas)
ATENCION = (
    (_pendientes, 'comunicacion.view_pendiente', False),
    (_chats, 'comunicacion.view_conversacionwhatsapp', True),
    (_visitas_por_confirmar, 'comunicacion.view_visita', True),
    (_saldos_vencidos, 'comercial.view_pago', False),
    (_impuestos, 'contabilidad.view_declaracionimpuesto', False),
    (_facturas, 'facturacion.view_solicitudfactura', False),
    (_actividades, 'operaciones.view_tareaprogramada', False),
    (_tramites, 'cumplimiento.view_tramite', False),
    (_compras, 'comercial.change_compra', False),
    (_decisiones, 'marketing.view_decision', False),
)
ORDEN_TONO = {'error': 0, 'alerta': 1, 'info': 2}


def por_atender(usuario, hoy, cobranza=None) -> list:
    """Solo lo que tiene algo que hacer, lo más urgente primero."""
    vendedor = es_vendedor(usuario)
    filas = [_seguro(bloque, usuario, hoy, cobranza) for bloque, permiso, para_ventas in ATENCION
             if usuario.has_perm(permiso) and (para_ventas or not vendedor)]
    return sorted((f for f in filas if f), key=lambda f: ORDEN_TONO[f['tono']])


# ───────────────────────────── Agenda y calendario ─────────────────────────────

def agenda(hoy, cobranza=None) -> list:
    """Próximos servicios confirmados. Con `cobranza`, cada uno dice si está liquidado o cuánto debe."""
    filas = []
    proximos = (Cotizacion.objects.filter(estado='CONFIRMADA', fecha_evento__gte=hoy)
                .select_related('cliente').order_by('fecha_evento', 'hora_inicio', 'pk')[:SERVICIOS_AGENDA])
    for cot in proximos:
        dias = (cot.fecha_evento - hoy).days
        fila = {'cot': cot, 'cuando': _dias(dias), 'cerca': dias <= 7, 'saldo': None}
        if cobranza is not None:
            deuda = cobranza['por_id'].get(cot.pk)
            fila['saldo'] = deuda or {'saldo': CERO}
        filas.append(fila)
    return filas


def visitas_proximas(hoy) -> list:
    """Visitas confirmadas de hoy y mañana."""
    from comunicacion.models import Visita

    return [{'visita': v, 'cuando': _dias((timezone.localdate(v.inicio) - hoy).days)}
            for v in Visita.objects.filter(estado='CONFIRMADA', resultado='',
                                           inicio__date__range=(hoy, hoy + timedelta(days=1))).order_by('inicio')]


def calendario(hoy) -> dict:
    """Ocho semanas de lunes a domingo: qué está vendido, cerrado, con cotización abierta o libre."""
    inicio = hoy - timedelta(days=hoy.weekday())
    fin = inicio + timedelta(weeks=SEMANAS_CALENDARIO)   # exclusivo

    ocupados, cerrados = {}, set()
    for cot in rango_traslapa(Cotizacion.objects.filter(estado__in=VENTA_REAL), inicio, fin).order_by('pk'):
        desde, hasta = cot.rango_ocupado()
        for i in range((hasta - desde).days):
            ocupados.setdefault(desde + timedelta(days=i), cot)
    for bloqueo in bloqueos_activos(inicio, fin):
        desde, hasta = bloqueo.rango_ocupado()
        cerrados.update(desde + timedelta(days=i) for i in range((hasta - desde).days))
    interes = dict(Cotizacion.objects.filter(estado__in=ABIERTAS, fecha_evento__gte=hoy, fecha_evento__lt=fin)
                   .values_list('fecha_evento').annotate(n=Count('pk')))

    semanas, libres, vendidos = [], [], 0
    for s in range(SEMANAS_CALENDARIO):
        dias = []
        for d in range(7):
            dia = inicio + timedelta(days=7 * s + d)
            cot, url, n = ocupados.get(dia), '', interes.get(dia, 0)
            finde = d >= 5
            if cot:
                tono, texto = cot.tipo_servicio.lower(), f'{cot.get_tipo_servicio_display()} COT-{cot.pk:03d}'
                url = reverse('admin:comercial_cotizacion_change', args=[cot.pk])
                n = 0
            elif dia in cerrados:
                tono, texto = 'cerrado', 'Cerrado'
                n = 0
            else:
                tono, texto = 'libre', 'Libre'
                if n:
                    texto += ', ' + _cuantos(n, 'cotización abierta', 'cotizaciones abiertas')
                    url = _lista('comercial_cotizacion', f'fecha_evento__exact={dia:%Y-%m-%d}')
            if finde and dia >= hoy:
                vendidos += bool(cot)
                if tono == 'libre':
                    libres.append(dia)
            dias.append({'fecha': dia, 'tono': tono, 'texto': texto, 'url': url, 'interes': n, 'finde': finde,
                         'pasado': dia < hoy, 'hoy': dia == hoy, 'mes': MESES[dia.month - 1] if dia.day == 1 or
                         (s == 0 and d == 0) else ''})
        semanas.append(dias)
    return {'semanas': semanas, 'libres': len(libres), 'vendidos': vendidos,
            'sabado_libre': next((d for d in libres if d.weekday() == 5), None)}


# ───────────────────────────── Panel completo ─────────────────────────────

def armar_panel(usuario, hoy=None) -> dict:
    hoy = hoy or timezone.localdate()
    vendedor, direccion = es_vendedor(usuario), usuario.is_superuser
    ve_cotizaciones = usuario.has_perm('comercial.view_cotizacion')
    ve_cobros = usuario.has_perm('comercial.view_pago') and not vendedor

    cobranza = _seguro(por_cobrar, hoy) if ve_cobros else None
    panel = {
        'hoy': hoy,
        'atencion': por_atender(usuario, hoy, cobranza),
        'por_cobrar': cobranza,
        'cobrado': _seguro(cobrado, hoy) if direccion else None,
        'disponible': _seguro(disponible) if usuario.has_perm('contabilidad.view_cuentabancaria') else None,
        'mes': _seguro(mes_contra_meta, hoy) if direccion else None,
        'embudo': _seguro(embudo, hoy, direccion) if ve_cotizaciones and not vendedor else None,
        'agenda': _seguro(agenda, hoy, cobranza) if ve_cotizaciones else None,
        'visitas': _seguro(visitas_proximas, hoy) if usuario.has_perm('comunicacion.view_visita') else None,
        'calendario': _seguro(calendario, hoy) if ve_cotizaciones else None,
        'adelante': None,
    }
    if direccion:
        equilibrio = (panel['mes'] or {}).get('equilibrio')
        panel['equilibrio'] = equilibrio
        panel['adelante'] = _seguro(vendido_por_mes, hoy, equilibrio)
    panel['con_indicadores'] = any(panel[k] is not None for k in ('mes', 'cobrado', 'por_cobrar', 'disponible'))
    return panel
