"""
Tablero de Kooxi (Issue #366, fase B): WhatsApp, Messenger, Instagram y comentarios.

Mide, para un periodo: cuánta gente escribió, cuántas respuestas dio la IA y
cuánto costaron, cuántas veces se pasó a una persona y por qué, y si las
conversaciones terminaron en cotización y en pago. Solo lectura.
"""
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Avg, Count, Exists, F, OuterRef, Q, Sum
from django.utils import timezone

from .models import (
    ComentarioRed,
    ComunicacionCliente,
    ConversacionWhatsApp,
    MensajeWhatsApp,
    PaseAHumano,
    PreguntaSinRespuesta,
    RespuestaBloqueada,
)

# Precio de lista de Anthropic en USD por millón de tokens: entrada, salida,
# lectura de caché y escritura de caché (5 min). Un modelo que no esté aquí
# muestra tokens sin costo en vez de un costo inventado.
PRECIOS_USD_MTOK = {
    'claude-opus-5-5': (Decimal('4'), Decimal('20'), Decimal('0.20'), Decimal('5')),
    'claude-sonnet-5-5': (Decimal('2'), Decimal('10'), Decimal('0.20'), Decimal('2.50')),
}
# USD por minuto de audio. El de la voz que habla se cobra por token (US$64 por millón) y es aproximado:
# medido, un minuto son unos 1,200.
PRECIOS_USD_MINUTO_VOZ = {'gpt-transcribe': Decimal('0.0045'), 'gpt-audio-1.5': Decimal('0.08')}
PERIODOS = (7, 30, 90)
ESTADOS_PAGADOS = ('CONFIRMADA', 'EJECUTADA', 'CERRADA')


def _costo_usd(fila) -> Decimal | None:
    precios = PRECIOS_USD_MTOK.get(fila['modelo'])
    if precios is None:
        return None
    tokens = (fila['entrada'], fila['salida'], fila['cache_lectura'], fila['cache_escritura'])
    total = sum((Decimal(t or 0) * p for t, p in zip(tokens, precios)), Decimal('0'))
    return (total / Decimal('1000000')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _consumo(*consultas) -> dict:
    """Consumo del modelo sumado entre `consultas` (mensajes de chat y comentarios)."""
    juntas = {}
    for consulta in consultas:
        for fila in consulta.exclude(modelo='').values('modelo').annotate(
                respuestas=Count('id'), entrada=Sum('tokens_entrada'), salida=Sum('tokens_salida'),
                cache_lectura=Sum('tokens_cache_lectura'), cache_escritura=Sum('tokens_cache_escritura')).order_by():
            total = juntas.setdefault(fila['modelo'], {**dict.fromkeys(fila, 0), 'modelo': fila['modelo']})
            for campo in fila.keys() - {'modelo'}:
                total[campo] += fila[campo] or 0
    por_modelo, costo, sin_precio = [], Decimal('0.00'), False
    for _, fila in sorted(juntas.items()):
        fila['costo_usd'] = _costo_usd(fila)
        if fila['costo_usd'] is None:
            sin_precio = True
        else:
            costo += fila['costo_usd']
        por_modelo.append(fila)
    medidas = sum(f['respuestas'] for f in por_modelo)
    return {
        'por_modelo': por_modelo,
        'costo_usd': costo,
        'costo_completo': not sin_precio,
        'costo_por_respuesta_usd': (
            (costo / medidas).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
            if medidas and not sin_precio else None),
    }


def _canales(mensajes, respuestas_ia, comentarios) -> list:
    """Actividad y costo de cada canal; solo los que tuvieron movimiento (WhatsApp siempre)."""
    def fila(nombre, recibidos, ia, equipo, consumo):
        return {'nombre': nombre, 'recibidos': recibidos, 'respuestas_ia': ia, 'respuestas_equipo': equipo,
                'costo_usd': consumo['costo_usd'] if consumo['costo_completo'] else None,
                'costo_por_respuesta_usd': consumo['costo_por_respuesta_usd']}

    filas = []
    for canal, nombre in ConversacionWhatsApp.CANAL_CHOICES:
        suyos = mensajes.filter(conversacion__canal=canal)
        ia = respuestas_ia.filter(conversacion__canal=canal)
        if canal == 'WHATSAPP' or suyos.exists():
            filas.append(fila(nombre, suyos.filter(direccion='ENTRADA').count(), ia.count(),
                              suyos.filter(direccion='HUMANO').count(), _consumo(ia)))
    for red, nombre in ComentarioRed.PLATAFORMA_CHOICES:
        suyos = comentarios.filter(plataforma=red)
        if suyos.exists():
            filas.append(fila(f'Comentarios de {nombre}', suyos.count(), suyos.filter(estado='RESPONDIDO').count(),
                              suyos.filter(estado='ATENDIDO').count(), _consumo(suyos)))
    return filas


def _comentarios(comentarios) -> dict:
    """Qué tanto se contesta en público, con qué tipo de respuesta y en cuánto tiempo."""
    datos = comentarios.aggregate(
        recibidos=Count('id'),
        contestados=Count('id', filter=Q(estado__in=('RESPONDIDO', 'ATENDIDO'))),
        especificas=Count('id', filter=Q(estado='RESPONDIDO', tipo_respuesta='ESPECIFICA')),
        genericas=Count('id', filter=Q(estado='RESPONDIDO', tipo_respuesta='GENERICA')),
        quejas=Count('id', filter=Q(estado='RESPONDIDO', tipo_respuesta='QUEJA')),
        omitidos=Count('id', filter=Q(estado='OMITIDO')),
        sin_contestar=Count('id', filter=Q(estado__in=('PENDIENTE', 'PROCESANDO', 'BORRADOR', 'ERROR'))),
        espera=Avg(F('respondido_en') - F('publicado_en'), filter=Q(estado='RESPONDIDO')),
    )
    espera = datos.pop('espera')
    por_contestar = datos['recibidos'] - datos['omitidos']
    return {**datos, 'tasa': round(datos['contestados'] * 100 / por_contestar) if por_contestar else 0,
            'minutos': None if espera is None else max(0, round(espera.total_seconds() / 60))}


def _voz(mensajes) -> dict:
    """Notas de voz recibidas y enviadas y su costo, aparte del costo del modelo."""
    from .services_voz import SIN_TRANSCRIBIR

    notas = mensajes.filter(direccion='ENTRADA', es_voz=True)
    costo = Decimal('0')
    for fila in mensajes.exclude(voz_modelo='').values('voz_modelo').annotate(segundos=Sum('voz_segundos')).order_by():
        precio = PRECIOS_USD_MINUTO_VOZ.get(fila['voz_modelo'])
        if precio is None:
            costo = None
            break
        costo += Decimal(fila['segundos']) / 60 * precio
    return {
        'notas': notas.count(),
        'habladas': mensajes.filter(direccion='AGENTE', es_voz=True).count(),
        'sin_transcribir': notas.filter(texto=SIN_TRANSCRIBIR).count(),
        'costo_usd': None if costo is None else costo.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
    }


def _resultados(conversaciones) -> dict:
    """{id: si pagó} de las conversaciones que acabaron en cotización, en una sola consulta.

    Liga por los últimos 10 dígitos del teléfono (mismo criterio que
    `herramientas_agente.cotizaciones_del_telefono`) y solo cuenta
    cotizaciones creadas después del primer mensaje: la que ya existía no la
    trajo el agente.
    """
    from comercial.models import Cotizacion, Pago

    if not conversaciones:
        return {}
    por_telefono = {}
    for telefono, creada, estado, con_pagos in Cotizacion.objects.filter(
            created_at__gte=min(c.created_at for c in conversaciones)).values_list(
            'cliente__telefono', 'created_at', 'estado', Exists(Pago.objects.filter(cotizacion=OuterRef('pk')))):
        por_telefono.setdefault((telefono or '')[-10:], []).append((creada, estado in ESTADOS_PAGADOS or con_pagos))
    resultados = {}
    for conv in conversaciones:
        pagadas = [pagada for creada, pagada in por_telefono.get(
            (conv.telefono_verificado or conv.telefono)[-10:], ()) if creada >= conv.created_at]
        if pagadas:
            resultados[conv.pk] = any(pagadas)
    return resultados


def _conversion(conversaciones, resultados) -> dict:
    """Conversaciones nuevas del periodo que acabaron en cotización y en pago (`_resultados`)."""
    suyos = [resultados[c.pk] for c in conversaciones if c.pk in resultados]
    con_cotizacion, con_pago = len(suyos), sum(suyos)
    total = len(conversaciones)
    return {
        'nuevas': total,
        'con_cotizacion': con_cotizacion,
        'con_pago': con_pago,
        'tasa_cotizacion': round(con_cotizacion * 100 / total) if total else 0,
        'tasa_pago': round(con_pago * 100 / total) if total else 0,
    }


def _origenes(conversaciones, resultados) -> list:
    """Conversaciones nuevas por canal y por cómo llegó la persona, con o sin anuncio."""
    canales, origenes = dict(ConversacionWhatsApp.CANAL_CHOICES), dict(ConversacionWhatsApp.ORIGEN_CHOICES)
    grupos = {}
    for conv in conversaciones:
        grupos.setdefault((conv.canal, conv.llego_por), []).append(conv)
    filas = []
    for (canal, origen), convs in grupos.items():
        conversion = _conversion(convs, resultados)
        filas.append({
            'canal': canales[canal], 'origen': origenes[origen], 'conversaciones': len(convs),
            'con_telefono': sum(1 for c in convs if c.telefono_verificado),
            'con_cotizacion': conversion['con_cotizacion'], 'con_pago': conversion['con_pago'],
        })
    return sorted(filas, key=lambda f: (-f['conversaciones'], f['canal'], f['origen']))


def _por_anuncio(conversaciones, resultados) -> list:
    """Conversaciones nuevas agrupadas por el anuncio de Meta que las trajo,
    con cuántas acabaron en cotización y en pago. Las que no vienen de un
    anuncio (`referral` vacío) no entran: son el resto del tablero."""
    grupos = {}
    for conv in conversaciones:
        if conv.anuncio_id or conv.anuncio_url:
            grupos.setdefault(conv.anuncio_id or conv.anuncio_url, []).append(conv)
    filas = []
    for clave, convs in grupos.items():
        conversion = _conversion(convs, resultados)
        filas.append({
            'anuncio_id': clave,
            'titulo': next((c.anuncio_titulo for c in convs if c.anuncio_titulo), ''),
            'url': next((c.anuncio_url for c in convs if c.anuncio_url), ''),
            'conversaciones': len(convs),
            'con_cotizacion': conversion['con_cotizacion'],
            'con_pago': conversion['con_pago'],
        })
    return sorted(filas, key=lambda f: (-f['conversaciones'], f['anuncio_id']))


def metricas_agente(dias: int = 30) -> dict:
    """Tablero del admin: los últimos 7, 30 o 90 días hasta hoy."""
    if dias not in PERIODOS:
        dias = 30
    hoy = timezone.localdate()
    return {**metricas_periodo(hoy - timedelta(days=dias - 1), hoy), 'dias': dias, 'periodos': PERIODOS}


def metricas_periodo(desde_fecha, hasta_fecha) -> dict:
    """Métricas entre dos fechas locales, ambas incluidas (también las usa el reporte de Kooxi)."""
    desde = timezone.make_aware(datetime.combine(desde_fecha, time.min))
    hasta = timezone.make_aware(datetime.combine(hasta_fecha + timedelta(days=1), time.min))

    mensajes = MensajeWhatsApp.objects.filter(created_at__gte=desde, created_at__lt=hasta)
    respuestas_ia = mensajes.filter(direccion='AGENTE', automatico=False).exclude(modelo='')
    pases = PaseAHumano.objects.filter(created_at__gte=desde, created_at__lt=hasta)
    # Un WhatsApp que nació del enlace de Messenger o Instagram es la misma persona: cuenta en la red que la trajo.
    nuevas = list(ConversacionWhatsApp.objects.filter(created_at__gte=desde, created_at__lt=hasta)
                  .exclude(origen='RED', redes__isnull=False).select_related('vinculada_a').distinct())
    resultados = _resultados(nuevas)
    comentarios = ComentarioRed.objects.filter(created_at__gte=desde, created_at__lt=hasta)
    activas = mensajes.filter(direccion='ENTRADA').values('conversacion').distinct().count()
    bloqueadas = RespuestaBloqueada.objects.filter(created_at__gte=desde, created_at__lt=hasta)

    return {
        'desde': desde_fecha,
        'hasta': hasta_fecha,
        'conversaciones_activas': activas,
        'mensajes_clientes': mensajes.filter(direccion='ENTRADA').count(),
        'respuestas_ia': respuestas_ia.count(),
        'respuestas_equipo': mensajes.filter(direccion='HUMANO').count(),
        'pases_a_humano': pases.count(),
        'conversaciones_a_humano': pases.values('conversacion').distinct().count(),
        'motivos': list(pases.values('motivo').annotate(veces=Count('id')).order_by('-veces', 'motivo')[:10]),
        'ultimos_pases': list(pases.select_related('conversacion')[:15]),
        'consumo': _consumo(respuestas_ia, comentarios),
        'canales': _canales(mensajes, respuestas_ia, comentarios),
        'comentarios': _comentarios(comentarios),
        'voz': _voz(mensajes),
        'conversion': _conversion(nuevas, resultados),
        'por_anuncio': _por_anuncio(nuevas, resultados),
        'origenes': _origenes(nuevas, resultados),
        'seguimientos': ComunicacionCliente.objects.filter(
            tipo='SEGUIMIENTO', estado__in=('ENVIADO', 'ENTREGADO', 'ABIERTO'),
            fecha_envio__gte=desde, fecha_envio__lt=hasta).count(),
        'autorizaciones': ConversacionWhatsApp.objects.filter(
            consentimiento_en__gte=desde, consentimiento_en__lt=hasta).count(),
        # Lo que el agente no supo: lo que más se repite es lo primero que hay
        # que capturar en preguntas frecuentes o en la descripción del producto.
        'sin_respuesta': list(PreguntaSinRespuesta.objects.filter(created_at__gte=desde, created_at__lt=hasta)
                              .values('pregunta').annotate(veces=Count('id'))
                              .order_by('-veces', 'pregunta')[:20]),
        'bloqueadas': bloqueadas.count(),
        'ultimas_bloqueadas': list(bloqueadas.select_related('conversacion')[:15]),
    }
