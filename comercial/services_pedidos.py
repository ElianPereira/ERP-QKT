"""Pedidos a proveedor de una venta (Issue #587, fase 3).

Al confirmarse una venta con algo subcontratado nace un pedido por producto y un
pendiente «Pedir a proveedor» para Dirección. Después el pedido sigue a la venta:
si cambia la cantidad, la fecha o se cancela, avisa solo de lo que ya se había
pedido. La factura se liga por `Gasto.evento_relacionado`, que es de donde
Rentabilidad e Indicadores leen el costo real de cada venta.
"""
import hashlib
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal
from urllib.parse import quote

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.formats import date_format

from core_erp.horarios import formato_hora_ampm

from .models import Compra, Cotizacion, Gasto, PedidoProveedor

logger = logging.getLogger(__name__)

CERO = Decimal('0.00')
TOLERANCIA = Decimal('1.00')
# Con menos días el pendiente sale urgente; con más, vence `DIAS_PEDIR` días antes del evento.
DIAS_URGENTE = 7
DIAS_PEDIR = 15
DIAS_SIN_FACTURA = 5
ESTADOS_VENTA = ('CONFIRMADA', 'EJECUTADA', 'CERRADA')


def folio(cotizacion):
    return f'COT-{cotizacion.pk:03d}'


# ───────────────────────────── Qué necesita la venta ─────────────────────────

def necesidades(cotizacion):
    """{producto: cantidad} de lo subcontratado, suelto o dentro de un paquete."""
    total = defaultdict(lambda: CERO)
    items = list(cotizacion.items.select_related('producto').filter(producto__isnull=False))
    sueltos = {i.producto_id for i in items}

    def sumar(producto, cantidad, vistos=()):
        if producto.es_paquete:
            if producto.pk in vistos:
                return
            for pc in producto.productos_incluidos.select_related('producto_hijo'):
                if not pc.fijo_por_evento:
                    sumar(pc.producto_hijo, pc.cantidad * cantidad, (*vistos, producto.pk))
                elif pc.producto_hijo_id not in sueltos:
                    # Lo fijo se cobra en su propia línea; aquí solo si esa línea no está.
                    sumar(pc.producto_hijo, pc.cantidad, (*vistos, producto.pk))
        elif producto.origen == 'SUBCONTRATADO':
            total[producto] += cantidad

    for item in items:
        sumar(item.producto, item.cantidad)
    return {producto: cantidad for producto, cantidad in total.items() if cantidad > 0}


def _vigente(cotizacion):
    fin = cotizacion.fecha_salida or cotizacion.fecha_evento
    return bool(fin) and fin >= timezone.localdate()


def sincronizar(cotizacion_pk):
    """Deja los pedidos iguales a lo que la venta lleva hoy y avisa de lo que falta. Idempotente."""
    with transaction.atomic():
        cot = Cotizacion.objects.select_for_update().filter(pk=cotizacion_pk).first()
        if cot is None or cot.es_historica or not _vigente(cot):
            return
        actuales = {p.producto_id: p for p in cot.pedidos_proveedor.select_related('producto')}
        if cot.estado == 'CONFIRMADA':
            requeridos = {p.pk: (p, c) for p, c in necesidades(cot).items()}
        elif cot.estado in ESTADOS_VENTA:
            return
        else:
            requeridos = {}
        cancelados = []
        for producto_id, (producto, cantidad) in requeridos.items():
            pedido = actuales.get(producto_id)
            if pedido is None:
                PedidoProveedor.objects.create(cotizacion=cot, producto=producto, cantidad=cantidad)
                continue
            campos = {}
            if pedido.cantidad != cantidad:
                campos['cantidad'] = cantidad
            if pedido.estado == 'CANCELADO' and pedido.cancelado_por_venta:
                campos.update(estado='POR_PEDIR', cancelado_por_venta=False, cantidad_pedida=None,
                              fecha_pedida=None, hora_pedida=None, pedido_en=None, pedido_por=None)
            _guardar(pedido, campos)
        for producto_id, pedido in actuales.items():
            if producto_id not in requeridos and pedido.estado != 'CANCELADO':
                if pedido.estado == 'PEDIDO':
                    cancelados.append(pedido)
                _guardar(pedido, {'estado': 'CANCELADO', 'cancelado_por_venta': True})
    avisar(cot, cancelados)
    if cot.estado == 'CONFIRMADA':
        avisar_entregas_encimadas()


def _guardar(pedido, campos):
    if not campos:
        return
    for nombre, valor in campos.items():
        setattr(pedido, nombre, valor)
    pedido.save(update_fields=[*campos, 'updated_at'])


def programar(cotizacion_pk):
    """Sincroniza al terminar la transacción. Un error aquí nunca tumba la venta."""
    def correr():
        try:
            sincronizar(cotizacion_pk)
        except Exception:
            logger.exception('No se pudieron actualizar los pedidos a proveedor de COT-%s.', cotizacion_pk)
    transaction.on_commit(correr)


# ───────────────────────────── Pendientes ────────────────────────────────────

def _huella(*partes):
    return hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:10]


def _linea(pedido):
    costo = pedido.costo_actual
    return ' · '.join([
        pedido.describir(), str(pedido.proveedor_actual or 'falta elegir proveedor'),
        'falta el costo' if costo is None else f'${costo:,.2f}'])


def _pendientes(cotizacion, prefijo):
    from comunicacion.models import Pendiente
    return Pendiente.objects.filter(estado='ABIERTO', tipo='PROVEEDOR',
                                    clave_idempotencia__startswith=f'{prefijo}:{cotizacion.pk}:')


def _dejar_solo(cotizacion, prefijo, clave=None):
    """Cierra los pendientes de esa clase que ya no aplican."""
    from comunicacion.services_pendientes import resolver
    for pendiente in _pendientes(cotizacion, prefijo).exclude(clave_idempotencia=clave):
        resolver(pendiente)


def _registrar(cotizacion, clave, titulo, lineas, *, urgente, vence_en=None, boton='Resuelto'):
    from comunicacion.services_pendientes import registrar_pendiente
    registrar_pendiente(titulo=titulo, rol='DIRECCION', tipo='PROVEEDOR', severidad='URGENTE' if urgente else 'NORMAL',
                        detalle='\n'.join(lineas), objeto=cotizacion, clave_idempotencia=clave, vence_en=vence_en,
                        etiqueta_ok=boton)


def avisar(cotizacion, cancelados=()):
    """Pendientes de la venta: lo que falta pedir, lo que cambió y lo que hay que cancelar."""
    evento = f'{folio(cotizacion)} del {cotizacion.fecha_evento:%d/%m/%Y}'
    pedidos = list(cotizacion.pedidos_proveedor.select_related(
        'producto__proveedor', 'proveedor', 'cotizacion').order_by('id'))

    # Lo que Kooxi ya está tratando con el proveedor no se le pide también a Dirección.
    from .services_proveedores_wa import coordinar
    en_manos = coordinar(cotizacion, cancelados)
    pedidos = [p for p in pedidos if p.proveedor_actual is None or p.proveedor_actual.pk not in en_manos]
    cancelados = [p for p in cancelados if p.proveedor_actual is None or p.proveedor_actual.pk not in en_manos]

    faltan = [p for p in pedidos if p.estado == 'POR_PEDIR']
    clave = None
    if faltan:
        urgente = (cotizacion.fecha_evento - timezone.localdate()).days <= DIAS_URGENTE
        clave = f"pedir:{cotizacion.pk}:{'ya' if urgente else 'plan'}:{_huella(*[p.pk for p in faltan])}"
        limite = timezone.make_aware(datetime.combine(cotizacion.fecha_evento - timedelta(days=DIAS_PEDIR), time(9)))
        _registrar(cotizacion, clave, f'Pedir a proveedor para {evento}', [
            *map(_linea, faltan), 'Al pedirlo, márcalo en Eventos → Pedidos.'],
            urgente=urgente, boton='Ya lo pedí', vence_en=None if urgente else max(limite, timezone.now() + timedelta(days=1)))
    _dejar_solo(cotizacion, 'pedir', clave)

    cambiaron = [p for p in pedidos if p.desactualizado]
    clave = None
    if cambiaron:
        clave = (f'pedcambio:{cotizacion.pk}:'
                 f'{_huella(cotizacion.fecha_evento, *[f"{p.pk}={p.cantidad.normalize():f}@{p.pedido_en}" for p in cambiaron])}')
        _registrar(cotizacion, clave, f'Avisar cambio al proveedor de {evento}', [
            *(f'{p.proveedor_actual or "Proveedor"}: {describir_cambio(p)}' for p in cambiaron),
            'Al avisarle, márcalo otra vez como pedido en Eventos → Pedidos.'], urgente=True, boton='Ya le avisé')
    _dejar_solo(cotizacion, 'pedcambio', clave)

    if cancelados:
        clave = f'pedcancel:{cotizacion.pk}:{_huella(*[f"{p.pk}@{p.pedido_en}" for p in cancelados])}'
        _registrar(cotizacion, clave, f'Avisar al proveedor que ya no: {evento}', [
            f'{p.proveedor_actual or "Proveedor"}: {p.describir(p.cantidad_pedida)}' for p in cancelados], urgente=True)


def vispera_libre(cotizacion):
    """Si un proveedor puede entregar un día antes: que no haya pasado y no haya evento ni bloqueo."""
    from .disponibilidad import verificar_disponibilidad_fecha
    vispera = cotizacion.fecha_evento - timedelta(days=1)
    return vispera >= timezone.localdate() and verificar_disponibilidad_fecha(vispera, cotizacion.pk)[0]


def avisar_entregas_encimadas():
    """Se autorizó una entrega un día antes y después ese día se ocupó."""
    for pedido in (PedidoProveedor.objects.filter(entrega_autorizada__gte=timezone.localdate(), cotizacion__estado='CONFIRMADA')
                   .exclude(estado='CANCELADO').select_related('producto__proveedor', 'proveedor', 'cotizacion')):
        cot = pedido.cotizacion
        if pedido.entrega_antes and not vispera_libre(cot):
            _registrar(cot, f'pedentrega:{cot.pk}:{pedido.pk}:{pedido.entrega_antes}',
                       f'{pedido.proveedor_actual} iba a entregar un día que ya se ocupó: {folio(cot)}', [
                           f'{pedido.describir()}, autorizado para el {pedido.entrega_antes:%d/%m/%Y}',
                           'Avísale que llegue el día del evento y borra «Puede entregar desde» en su pedido.'], urgente=True)


def describir_cambio(pedido):
    """«Taquiza para 80 personas, ahora para 100 personas; era el 01/02/2027, ahora el 08/02/2027»."""
    partes = [pedido.describir(pedido.cantidad_pedida)]
    if pedido.cantidad_pedida != pedido.cantidad:
        partes[0] += f', ahora {pedido.describir()}'
    if pedido.fecha_pedida != pedido.cotizacion.fecha_evento and pedido.fecha_pedida:
        partes.append(f'era el {pedido.fecha_pedida:%d/%m/%Y}, ahora el {pedido.cotizacion.fecha_evento:%d/%m/%Y}')
    if pedido.cambio_la_hora:
        partes.append(f'listo a las {formato_hora_ampm(pedido.hora_pedida)}, ahora a las {formato_hora_ampm(pedido.hora_limite)}')
    return '; '.join(partes)


# ───────────────────────────── Lo que hace Dirección ─────────────────────────

def marcar_pedido(pedido, usuario=None, *, costo=None, avisar_despues=True):
    """Ya se le pidió (o ya se le avisó el cambio): guarda lo que se le dijo al proveedor.
    `costo` es lo que se acordó con él, si no es el que ya tenía el pedido."""
    if costo is not None:
        pedido.costo_pactado = costo
    elif pedido.costo_pactado is not None and pedido.cantidad_pedida not in (None, pedido.cantidad) \
            and pedido.costo_pactado == pedido.costo_calculado(pedido.cantidad_pedida):
        pedido.costo_pactado = None  # Era el calculado: que siga a la cantidad nueva.
    pedido.proveedor = pedido.proveedor_actual
    pedido.costo_pactado = pedido.costo_actual
    pedido.cantidad_pedida = pedido.cantidad
    pedido.fecha_pedida, pedido.hora_pedida = pedido.cotizacion.fecha_evento, pedido.hora_limite
    pedido.estado, pedido.cancelado_por_venta = 'PEDIDO', False
    pedido.pedido_en, pedido.pedido_por, pedido.updated_by = timezone.now(), usuario, usuario
    pedido.save()
    if avisar_despues and _vigente(pedido.cotizacion):
        avisar(pedido.cotizacion)


def atender_aviso(pendiente):
    """Botón del aviso de WhatsApp de Dirección: un toque marca todo lo que ese aviso pedía."""
    from comunicacion.services_pendientes import resolver

    if pendiente.estado != 'ABIERTO':
        return None
    clase, cot = (pendiente.clave_idempotencia or '').split(':')[0], pendiente.objeto
    sin_proveedor = []
    if cot is not None and clase in ('pedir', 'pedcambio'):
        for pedido in (cot.pedidos_proveedor.filter(estado='POR_PEDIR' if clase == 'pedir' else 'PEDIDO')
                       .select_related('producto__proveedor', 'proveedor', 'cotizacion')):
            if clase == 'pedcambio' and not pedido.desactualizado:
                continue
            if pedido.proveedor_actual is None:
                sin_proveedor.append(pedido.producto.nombre)
                continue
            marcar_pedido(pedido)
    if sin_proveedor:
        return f"Marqué lo demás. Falta elegir proveedor en Eventos → Pedidos para: {', '.join(sin_proveedor)}."
    resolver(pendiente)
    return f'✅ Listo: {pendiente.titulo}.'


def cambiar_estado(pedido, estado, usuario=None):
    """Por pedir o Cancelado, elegido por una persona (la venta no lo revive)."""
    pedido.estado, pedido.cancelado_por_venta, pedido.updated_by = estado, False, usuario
    if estado == 'POR_PEDIR':
        pedido.cantidad_pedida = pedido.fecha_pedida = pedido.hora_pedida = pedido.pedido_en = pedido.pedido_por = None
    pedido.save()
    if _vigente(pedido.cotizacion):
        avisar(pedido.cotizacion)


def grupo(pedido):
    """Los pedidos de la misma venta al mismo proveedor: comparten mensaje y factura."""
    if pedido.proveedor_actual is None:
        return [pedido]
    hermanos = (pedido.cotizacion.pedidos_proveedor.exclude(estado='CANCELADO')
                .select_related('producto__proveedor', 'proveedor', 'cotizacion').order_by('id'))
    juntos = [p for p in hermanos if p.proveedor_actual == pedido.proveedor_actual]
    return juntos if pedido.pk in {p.pk for p in juntos} else [pedido]


def a_mas_tardar(hora):
    return f', listo a más tardar a las {formato_hora_ampm(hora)}' if hora else ''


def mensaje_proveedor(pedido):
    """Texto para mandarle al proveedor. Sin datos del cliente ni precios."""
    from comunicacion.services_notificaciones import DOMICILIO_QKT, MAPS_URL_QKT

    cot, juntos = pedido.cotizacion, grupo(pedido)
    cambio = any(p.desactualizado for p in juntos)
    varias = len({p.hora_limite for p in juntos}) > 1
    lineas = ["Hola, te escribo de Quinta Ko'ox Tanil.",
              ('Cambió el pedido. Ahora queda' if cambio else 'Necesito')
              + f" para el {date_format(cot.fecha_evento, 'l j \\d\\e F \\d\\e Y').lower()}:",
              *(f'- {p.describir()}{a_mas_tardar(p.hora_limite) if varias else ""}' for p in juntos)]
    if not varias and juntos[0].hora_limite:
        lineas.append(a_mas_tardar(juntos[0].hora_limite)[2:].capitalize())
    return '\n'.join([*lineas, f'Lugar: {DOMICILIO_QKT}', MAPS_URL_QKT, '¿Me confirmas?'])


def enlace_whatsapp(pedido):
    from comunicacion.services import normalizar_telefono_wa
    proveedor = pedido.proveedor_actual
    numero = normalizar_telefono_wa(proveedor.telefono) if proveedor and proveedor.telefono else ''
    return f'https://wa.me/{numero}?text={quote(mensaje_proveedor(pedido))}' if numero else ''


# ───────────────────────────── Factura del proveedor ─────────────────────────

def compras_ligadas(pedido):
    return Compra.objects.filter(pedidos_proveedor__in=grupo(pedido)).distinct()


def _costo_grupo(pedidos):
    costos = [p.costo_actual for p in pedidos]
    return None if None in costos else sum(costos, CERO)


def compras_candidatas(pedido):
    """Facturas de ese proveedor (o por ese importe) que todavía no son de otra venta."""
    fecha, cot = pedido.cotizacion.fecha_evento, pedido.cotizacion
    parecidas = Q()
    if pedido.proveedor_actual:
        parecidas |= Q(proveedor=pedido.proveedor_actual)
    costo = _costo_grupo(grupo(pedido))
    if costo:
        parecidas |= Q(total=costo)
    ligadas = list(compras_ligadas(pedido).values_list('pk', flat=True))
    if not parecidas:
        return Compra.objects.filter(pk__in=ligadas)
    libres = (Compra.objects.filter(parecidas)
              .filter(Q(fecha_emision__isnull=True)
                      | Q(fecha_emision__range=(fecha - timedelta(days=180), fecha + timedelta(days=60))))
              .filter(Q(gastos__isnull=True) | Q(gastos__evento_relacionado__isnull=True)
                      | Q(gastos__evento_relacionado=cot))
              .distinct().order_by('-fecha_emision', '-pk').values_list('pk', flat=True)[:30])
    return (Compra.objects.filter(pk__in=[*libres, *ligadas]).select_related('proveedor')
            .order_by('-fecha_emision', '-pk'))


@transaction.atomic
def ligar_compras(pedido, compras, usuario=None):
    """Deja en esta venta exactamente esas facturas del proveedor. Una factura repartida entre
    varias ventas aporta aquí solo los renglones que nadie más tiene."""
    cot, juntos = pedido.cotizacion, grupo(pedido)
    antes, ahora = set(compras_ligadas(pedido)), set(compras)
    for compra in ahora - antes:
        if not compra.gastos.exists():
            # Capturada a mano, sin XML: no trae renglones y no contaría en Rentabilidad.
            Gasto.objects.create(
                compra=compra, descripcion=f'{pedido.producto.nombre} ({folio(cot)})'[:255],
                precio_unitario=compra.subtotal or compra.total, total_linea=compra.total,
                fecha_gasto=compra.fecha_emision, proveedor=compra.proveedor_nombre, categoria=compra.categoria,
                evento_relacionado=cot)
        else:
            compra.gastos.filter(evento_relacionado__isnull=True).update(evento_relacionado=cot)
    for compra in antes - ahora:
        for p in juntos:
            p.compras.remove(compra)
        if not compra.pedidos_proveedor.filter(cotizacion=cot).exists():
            compra.gastos.filter(evento_relacionado=cot).update(evento_relacionado=None)
    for p in juntos:
        p.compras.add(*ahora)
        p.updated_by = usuario
        p.save(update_fields=['updated_by', 'updated_at'])
    if ahora:
        cerrar_falta_factura(pedido)
        for compra in ahora - antes:
            _avisar_que_ya_se_paga(pedido, compra)
    return ahora != antes


def factura_completa(pedido):
    """Ya facturó lo acordado. Un anticipo facturado deja pendiente la factura del resto."""
    ligadas, costo = compras_ligadas(pedido), _costo_grupo(grupo(pedido))
    if costo is None or not ligadas.exists():
        return ligadas.exists()
    return resto_por_facturar(pedido) < costo / 10


def resto_por_facturar(pedido):
    facturado = Gasto.objects.filter(compra__in=compras_ligadas(pedido), evento_relacionado=pedido.cotizacion)
    costo = _costo_grupo(grupo(pedido))
    return None if costo is None else costo - sum((g.total_linea for g in facturado), CERO)


def _avisar_que_ya_se_paga(pedido, compra, hoy=None):
    """La factura llegó: se paga en el mismo mes de su fecha, para el cierre del contador."""
    hoy = hoy or timezone.localdate()
    fecha, cot = compra.fecha_emision, pedido.cotizacion
    if not compra.uuid or not fecha or compra.forma_pago != 'CUENTA' or hoy - fecha > timedelta(days=15):
        return
    mes, fin = date_format(fecha, 'F').lower(), (fecha.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    vencido = hoy > fin
    que_hacer = (f'La factura es de {mes} y ese mes ya cerró. Si le pagaste en {mes}, no hagas nada. Si no, pídele que la '
                 f'cancele y la emita con fecha de este mes.' if vencido else f'Págala a más tardar el {fin:%d/%m/%Y}: la factura es de {mes}.')
    _registrar(cot, f'pedpago:{cot.pk}:{compra.pk}', f'Ya puedes pagarle a {pedido.proveedor_actual}: {folio(cot)}', [
        f'Factura por ${compra.total:,.2f} del {fecha:%d/%m/%Y}', que_hacer], urgente=vencido or (fin - hoy).days < 3,
        boton='Ya le pagué', vence_en=None if vencido else timezone.make_aware(datetime.combine(fin, time(15))))


def cerrar_falta_factura(pedido):
    if pedido.proveedor_actual:
        _dejar_solo(pedido.cotizacion, f'pedfactura:{pedido.proveedor_actual.pk}')


def utilidad_venta(cotizacion):
    """Lo que de verdad deja la venta, sin IVA. Solo Dirección.

    Lo ya comprobado sale de los gastos ligados; lo que un proveedor todavía no
    factura cuenta con el costo pactado."""
    from indicadores.services.unitarios import costo_ligado
    from nomina.services_eventuales import costo_personal
    from reportes.services.comercial import _prorratear_iva

    venta = cotizacion.subtotal - cotizacion.descuento
    comprobado = costo_ligado(cotizacion)
    grupos = defaultdict(list)
    for p in (cotizacion.pedidos_proveedor.exclude(estado='CANCELADO')
              .select_related('producto__proveedor', 'proveedor').prefetch_related('compras')):
        prov = p.proveedor_actual
        grupos[prov.pk if prov else f'p{p.pk}'].append(p)
    por_facturar, sin_costo = CERO, []
    for juntos in grupos.values():
        compras = {c.pk for p in juntos for c in p.compras.all()}
        renglones = [g for g in cotizacion.gasto_set.select_related('compra') if g.compra_id in compras]
        facturado = sum((g.total_linea for g in renglones), CERO)
        costo = _costo_grupo(juntos)
        if costo is None:
            if not renglones:
                sin_costo += [p.producto.nombre for p in juntos if p.costo_actual is None]
                por_facturar += sum((p.costo_neto for p in juntos if p.costo_actual is not None), CERO)
        elif facturado < costo - TOLERANCIA:
            neto = sum((_prorratear_iva(g.total_linea, g.compra)[0] for g in renglones), CERO)
            por_facturar += max(CERO, sum((p.costo_neto for p in juntos), CERO) - neto)
    comision = getattr(cotizacion, 'comision_contratacion', None)
    comision = comision.total if comision else CERO
    personal = costo_personal(cotizacion)
    comprobado -= personal  # `costo_ligado` ya lo incluye; aquí se muestra en su propio renglón
    queda = venta - comprobado - por_facturar - comision - personal
    return {'venta': venta, 'comprobado': comprobado, 'por_facturar': por_facturar, 'comision': comision,
            'personal': personal,
            'queda': queda, 'porcentaje': round(queda / venta * 100) if venta > 0 else None, 'sin_costo': sin_costo}


# ───────────────────────────── Revisión diaria ───────────────────────────────

def _ligar_facturas_exactas(hoy):
    """Liga sola la factura cuyo proveedor e importe corresponden a una sola venta, y viceversa."""
    pares = defaultdict(list)
    vistos = set()
    for pedido in (PedidoProveedor.objects.filter(
            estado='PEDIDO', compras__isnull=True, cotizacion__estado__in=ESTADOS_VENTA,
            cotizacion__fecha_evento__gte=hoy - timedelta(days=60))
            .select_related('producto__proveedor', 'proveedor', 'cotizacion')):
        juntos = grupo(pedido)
        costo = _costo_grupo(juntos)
        llave = tuple(p.pk for p in juntos)
        if llave in vistos or not pedido.proveedor_actual or not costo or compras_ligadas(pedido).exists():
            continue
        vistos.add(llave)
        desde = min(timezone.localtime(p.pedido_en).date() for p in juntos if p.pedido_en) - timedelta(days=3)
        exactas = (Compra.objects.filter(
            proveedor=pedido.proveedor_actual, fecha_emision__gte=desde,
            fecha_emision__lte=pedido.cotizacion.fecha_evento + timedelta(days=60),
            total__range=(costo - TOLERANCIA, costo + TOLERANCIA), pedidos_proveedor__isnull=True)
            .exclude(gastos__evento_relacionado__isnull=False).distinct())
        pares[pedido] = list(exactas[:2])
    veces = defaultdict(int)
    for compras in pares.values():
        for compra in compras:
            veces[compra.pk] += 1
    ligadas = 0
    for pedido, compras in pares.items():
        if len(compras) == 1 and veces[compras[0].pk] == 1:
            ligar_compras(pedido, compras)
            ligadas += 1
    return ligadas


def _avisar_sin_factura(hoy):
    from .services_proveedores_wa import pide_la_factura

    avisos = set()
    for pedido in (PedidoProveedor.objects.filter(
            estado='PEDIDO', producto__costo_con_factura=True, sin_factura=False,
            cotizacion__estado__in=ESTADOS_VENTA,
            cotizacion__fecha_evento__range=(hoy - timedelta(days=60), hoy - timedelta(days=DIAS_SIN_FACTURA)))
            .select_related('producto__proveedor', 'proveedor', 'cotizacion')):
        proveedor, cot = pedido.proveedor_actual, pedido.cotizacion
        if proveedor is None or factura_completa(pedido) or pide_la_factura(cot, proveedor, hoy):
            continue
        clave = f'pedfactura:{proveedor.pk}:{cot.pk}:'
        avisos.add(clave)
        _registrar(cot, clave, f'Falta la factura de {proveedor} por {folio(cot)}', [
            *(_linea(p) for p in grupo(pedido)),
            'Pídesela antes de pagarle. Si ya llegó, lígala en Eventos → Pedidos.',
            'Si no la va a dar, marca «No va a facturar» en el pedido. Puedes reportarlo al SAT.'], urgente=False)
    return len(avisos)


def revisar(hoy=None):
    """Respaldo diario: ventas confirmadas por venir, facturas por ligar y pendientes que ya pasaron."""
    from comunicacion.models import Pendiente
    from comunicacion.services_pendientes import descartar

    hoy = hoy or timezone.localdate()
    ventas = Cotizacion.objects.filter(estado='CONFIRMADA', es_historica=False).filter(
        Q(fecha_evento__gte=hoy) | Q(fecha_salida__gte=hoy)).values_list('pk', flat=True)
    for pk in ventas:
        sincronizar(pk)
    for pendiente in Pendiente.objects.filter(estado='ABIERTO', tipo='PROVEEDOR').exclude(
            # Facturas, pagos y dudas del proveedor siguen vivos después del evento.
            clave_idempotencia__regex=r'^(pedfactura|pedpago):|^provkooxi:.*:(sinfactura|pago|duda):'):
        if pendiente.objeto is None or not _vigente(pendiente.objeto):
            descartar(pendiente)
    avisar_entregas_encimadas()
    return {'ventas': len(ventas), 'facturas': _ligar_facturas_exactas(hoy), 'sin_factura': _avisar_sin_factura(hoy)}
