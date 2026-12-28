"""
Armado y envío de los tres mensajes del módulo de operaciones (Issue #257):

1. Aviso anticipado de horario especial (solo si `requiere_tiempo_extra`).
2. Mensaje operativo (checklist) al responsable, 2 h antes de su entrada.
3. Resumen de operaciones al encargado: ya no sale solo; va dentro del resumen
   diario de la bandeja de pendientes (`comunicacion.services_pendientes`).

El colaborador contesta LISTO y, si la actividad lo pide, manda una foto; la
revisión del encargado vive en `services_supervision`. El estado de cada envío vive en los tres campos
`estado_*` de `TareaProgramada`, no en `ComunicacionCliente` (que aquí solo
sirve de bitácora de auditoría, igual que en el resto del ERP, pero sin clave
de idempotencia: repetir el intento hasta que el campo `estado_*` quede en
ENVIADO es el comportamiento buscado, no un error a evitar).

Los colaboradores no necesariamente le han escrito al número del negocio en
las últimas 24 h, así que un mensaje de texto libre iniciado por el sistema
puede rechazarse (Meta 131047). El aviso de horario y el checklist operativo
salen primero como plantilla aprobada (`META_WA_PLANTILLA_OPERACIONES`) para abrir
paso, y el contenido real (con el detalle que Meta no deja meter en una
plantilla — listas con saltos de línea) sale justo después como texto libre.
Si `META_WA_PLANTILLA_OPERACIONES` no está configurada, se manda solo el texto
libre (funciona mientras la ventana esté abierta, mismo criterio que el resto
de mensajería interna del ERP sin plantilla).
"""
import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from comunicacion.formato_wa import Aviso
from comunicacion.services import (
    descargar_media_wa,
    enviar_whatsapp,
    enviar_whatsapp_template,
    normalizar_telefono_wa,
)
from comunicacion.services_bajas import _normalizar
from comunicacion.services_pendientes import _enviar_aviso, registrar_pendiente
from core_erp.horarios import formato_hora_ampm

from .constantes import HORA_ENTRADA_NORMAL, HORA_SALIDA_NORMAL, calcular_horario_turnover
from .models import FotoTarea, PlantillaChecklist, TareaProgramada

logger = logging.getLogger(__name__)

MAX_TAREAS_POR_MENSAJE = 8
# «Listo» del personal (Issue #428): el mensaje completo debe ser una de estas frases.
PALABRAS_LISTO = {'listo', 'ya', 'termine'}
MINUTOS_SIN_LISTO = 60
# Recordatorio al responsable antes de su hora límite, si aún no contesta «listo».
MINUTOS_RECORDATORIO = 45
MAX_FOTOS = 8
DIAS_PREPARACION = 45

_DIAS_SEMANA = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
_MESES = (
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
    'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
)


def _fecha_larga(fecha, con_anio=False) -> str:
    """`date` -> "jueves 27 de agosto" (con `con_anio`, "... de 2026"), sin depender del locale."""
    texto = f"{_DIAS_SEMANA[fecha.weekday()]} {fecha.day} de {_MESES[fecha.month - 1]}"
    return f"{texto} de {fecha.year}" if con_anio else texto


def _telefono_responsable(tarea: TareaProgramada) -> str:
    if not tarea.responsable:
        return ''
    return normalizar_telefono_wa(tarea.responsable.telefono)


def _plantilla_opener() -> str:
    return getattr(settings, 'META_WA_PLANTILLA_OPERACIONES', '') or ''


def _items_en_bloques(tarea: TareaProgramada):
    items = tarea.textos()
    return [items[i:i + MAX_TAREAS_POR_MENSAJE] for i in range(0, len(items), MAX_TAREAS_POR_MENSAJE)] or [[]]


# ─────────────────────────── Armado de mensajes ────────────────────────────

def construir_bloques_checklist(tarea: TareaProgramada) -> list:
    """
    Devuelve una lista de textos (uno por mensaje). Un solo bloque salvo que
    la plantilla tenga más de MAX_TAREAS_POR_MENSAJE tareas.
    """
    titulo = tarea.titulo
    fecha_texto = _fecha_larga(tarea.fecha).capitalize()
    hora_limite_texto = formato_hora_ampm(tarea.hora_limite)
    bloques_items = _items_en_bloques(tarea)
    mensajes = []
    total = len(bloques_items)
    cierre = ('Al terminar manda una foto y responde LISTO.' if tarea.pide_foto else 'Responde LISTO al terminar.')

    for i, items in enumerate(bloques_items, start=1):
        lineas = [fecha_texto]
        if i == 1:
            lineas.append(f"Termina antes de: *{hora_limite_texto}*")
            if tarea.requiere_tiempo_extra:
                lineas.append("Esto implica tiempo extra hoy (ya contemplado)")
        lineas.extend(items)
        aviso = Aviso(titulo=f"{titulo} ({i}/{total})" if total > 1 else titulo, categoria='Operación',
                      lineas=lineas, cierre=cierre if i == total else '')
        mensajes.append(aviso.texto())
    return mensajes


def construir_texto_aviso_horario(tarea: TareaProgramada) -> str:
    aviso = Aviso(
        titulo='Cambio de horario', categoria='Operación',
        lineas=[_fecha_larga(tarea.fecha).capitalize(),
                f'Entra a las *{formato_hora_ampm(tarea.hora_entrada)}* (en vez de tu horario normal)',
                f'Motivo: {tarea.titulo}'],
        cierre='Más tarde te mando el detalle de qué hacer.')
    return aviso.texto()


def resumen_operaciones(hoy) -> tuple:
    """Tareas de hoy y mañana aún sin resumir y su línea para el resumen diario
    del encargado (`(tareas, texto)`; texto vacío si no hay ninguna)."""
    tareas = list(
        TareaProgramada.objects.vigentes().filter(
            estado_resumen_propietario='PENDIENTE', fecha__gte=hoy, fecha__lte=hoy + timedelta(days=1))
        .select_related('plantilla', 'responsable').order_by('fecha', 'hora_entrada'))
    if not tareas:
        return [], ''
    lineas = [
        f"{'hoy' if t.fecha == hoy else 'mañana'} {t.responsable.nombre if t.responsable else 'sin asignar'}: "
        f"{t.titulo} (antes {formato_hora_ampm(t.hora_limite)})"
        for t in tareas[:3]
    ]
    if len(tareas) > 3:
        lineas.append(f'y {len(tareas) - 3} más')
    return tareas, '; '.join(lineas)


def marcar_resumen_enviado(tareas, estado: str) -> None:
    TareaProgramada.objects.filter(pk__in=[t.pk for t in tareas]).update(estado_resumen_propietario=estado)


# ─────────────────────────────── Envío ──────────────────────────────────────

def _abrir_conversacion(tarea: TareaProgramada, telefono: str) -> None:
    """Manda la plantilla opener si está configurada; ignora el resultado."""
    plantilla = _plantilla_opener()
    if not plantilla:
        return
    enviar_whatsapp_template(
        cotizacion=tarea.cotizacion,
        tipo='OTRO',
        telefono=telefono,
        template_name=plantilla,
        parametros=[tarea.titulo],
    )


def enviar_aviso_horario(tarea: TareaProgramada) -> str:
    """Envía (o reintenta) el aviso de horario especial. Devuelve el estado resultante."""
    if not tarea.requiere_tiempo_extra:
        if tarea.estado_aviso_horario != 'NO_APLICA':
            tarea.estado_aviso_horario = 'NO_APLICA'
            tarea.save(update_fields=['estado_aviso_horario'])
        return 'NO_APLICA'
    if tarea.estado_aviso_horario == 'ENVIADO':
        return 'ENVIADO'

    telefono = _telefono_responsable(tarea)
    if not telefono:
        logger.warning("Tarea #%s sin teléfono de responsable; no se manda el aviso de horario", tarea.pk)
        tarea.estado_aviso_horario = 'FALLIDO'
        tarea.save(update_fields=['estado_aviso_horario'])
        return 'FALLIDO'

    _abrir_conversacion(tarea, telefono)
    comm = enviar_whatsapp(
        cotizacion=tarea.cotizacion,
        tipo='OTRO',
        telefono=telefono,
        mensaje=construir_texto_aviso_horario(tarea),
    )
    tarea.estado_aviso_horario = 'ENVIADO' if comm and comm.estado == 'ENVIADO' else 'FALLIDO'
    tarea.save(update_fields=['estado_aviso_horario'])
    return tarea.estado_aviso_horario


def enviar_mensaje_operativo(tarea: TareaProgramada) -> str:
    """Envía (o reintenta) el checklist operativo. Devuelve el estado resultante."""
    if tarea.estado_operativo == 'ENVIADO':
        return 'ENVIADO'

    telefono = _telefono_responsable(tarea)
    if not telefono:
        logger.warning("Tarea #%s sin teléfono de responsable; no se manda el checklist", tarea.pk)
        tarea.estado_operativo = 'FALLIDO'
        tarea.save(update_fields=['estado_operativo'])
        return 'FALLIDO'

    _abrir_conversacion(tarea, telefono)
    bloques = construir_bloques_checklist(tarea)
    exito = True
    for bloque in bloques:
        comm = enviar_whatsapp(
            cotizacion=tarea.cotizacion,
            tipo='OTRO',
            telefono=telefono,
            mensaje=bloque,
        )
        if not comm or comm.estado != 'ENVIADO':
            exito = False
    tarea.estado_operativo = 'ENVIADO' if exito else 'FALLIDO'
    tarea.save(update_fields=['estado_operativo'])
    return tarea.estado_operativo


# ─────────────────────────────── Generación ─────────────────────────────────

def _responsable_de(plantilla: PlantillaChecklist):
    """El responsable de la plantilla, si sigue trabajando aquí."""
    empleado = plantilla.responsable_default
    return empleado if empleado and empleado.activo else None


def _asignar(plantilla: PlantillaChecklist, **campos) -> TareaProgramada:
    tarea = TareaProgramada.objects.create(
        plantilla=plantilla, responsable=_responsable_de(plantilla), area=plantilla.area,
        pide_foto=plantilla.pide_foto,
        estado_aviso_horario='PENDIENTE' if campos.get('requiere_tiempo_extra') else 'NO_APLICA', **campos)
    tarea.copiar_puntos()
    return tarea


def _horario_preparacion(plantilla: PlantillaChecklist, cotizacion) -> dict:
    """Entrada, límite y tiempo extra. El mismo día manda la hora de inicio del servicio;
    otro día, el turno normal y la hora límite de la plantilla. {} si falta la hora."""
    if plantilla.dias_desplazamiento:
        return {'hora_entrada': HORA_ENTRADA_NORMAL, 'requiere_tiempo_extra': False,
                'hora_limite': plantilla.hora_limite_default or HORA_SALIDA_NORMAL}
    if not cotizacion.hora_inicio:
        return {}
    entrada, extra = calcular_horario_turnover(cotizacion.hora_inicio, plantilla.duracion_estimada_horas)
    return {'hora_entrada': entrada, 'hora_limite': cotizacion.hora_inicio, 'requiere_tiempo_extra': extra}


def _reprogramar(tarea: TareaProgramada, fecha, horario: dict) -> None:
    """Cambia la fecha o el horario de una tarea sin terminar; si el responsable ya había
    recibido los datos anteriores, se le vuelven a mandar."""
    if tarea.estado_operativo == 'ENVIADO' and (tarea.fecha, tarea.hora_limite) == (fecha, horario['hora_limite']):
        return
    nuevos = {'fecha': fecha, **horario}
    if all(getattr(tarea, campo) == valor for campo, valor in nuevos.items()):
        return
    for campo, valor in nuevos.items():
        setattr(tarea, campo, valor)
    tarea.estado_operativo = 'PENDIENTE'
    tarea.estado_aviso_horario = 'PENDIENTE' if tarea.requiere_tiempo_extra else 'NO_APLICA'
    tarea.recordatorio_en = None
    tarea.save()


def _ajustar_preparacion(plantilla, previas: list, objetivo, hoy, horario: dict, cotizacion):
    """La tarea de `plantilla` para esa venta, creada o puesta al día. None si no hay nada que hacer."""
    if not previas:
        # Confirmada con el día de preparación ya pasado: se hace hoy.
        return _asignar(plantilla, cotizacion=cotizacion, fecha=max(objetivo, hoy), **horario)
    vivas = [t for t in previas if not t.cancelada_en]
    actual = next((t for t in vivas if t.fecha == objetivo), None)
    if actual:
        if not actual.completada_en and objetivo >= hoy:
            _reprogramar(actual, objetivo, horario)
        return actual
    abierta = next((t for t in vivas if not t.completada_en), None)
    if abierta and abierta.estado_operativo != 'ENVIADO':
        if objetivo >= hoy or abierta.fecha > hoy:
            _reprogramar(abierta, max(objetivo, hoy), horario)
        return abierta
    if not vivas or objetivo < hoy:
        return None
    if abierta:   # Ya se le había mandado para otro día: el servicio cambió de fecha.
        abierta.cancelada_en, abierta.motivo_cancelacion = timezone.now(), 'El servicio cambió de fecha'
        abierta.save(update_fields=['cancelada_en', 'motivo_cancelacion', 'updated_at'])
    return _asignar(plantilla, cotizacion=cotizacion, fecha=objetivo, **horario)


def generar_tareas_turnover(cotizacion, hoy=None) -> list:
    """
    Deja las tareas de preparación de una Cotizacion confirmada como la venta y
    las plantillas las piden: una por plantilla activa de ese servicio (cada
    persona recibe lo suyo). Se puede llamar cuantas veces haga falta: crea la que
    falte, mueve la que aún no se manda si cambió la fecha o la hora, y nunca
    vuelve a crear una que alguien marcó como «No se hará». Devuelve las tareas.
    """
    tipo_plantilla = PlantillaChecklist.TIPO_POR_SERVICIO.get(cotizacion.tipo_servicio)
    if not tipo_plantilla:
        return []
    hoy = hoy or timezone.localdate()
    if cotizacion.fecha_evento < hoy:
        return []   # Una venta pasada que se vuelve a guardar no genera trabajo.
    plantillas = list(PlantillaChecklist.objects.filter(tipo=tipo_plantilla, activa=True)
                      .select_related('responsable_default'))
    if not plantillas:
        logger.warning(
            "COT-%s: no hay PlantillaChecklist activa para %s; no se genera tarea de preparación",
            cotizacion.pk, cotizacion.tipo_servicio,
        )
        return []
    existentes = {}
    for tarea in TareaProgramada.objects.filter(cotizacion=cotizacion).select_related('responsable'):
        existentes.setdefault(tarea.plantilla_id, []).append(tarea)

    resultado = []
    for plantilla in plantillas:
        horario = _horario_preparacion(plantilla, cotizacion)
        if not horario:
            logger.warning("COT-%s: sin hora_inicio; no se genera «%s»", cotizacion.pk, plantilla)
            continue
        tarea = _ajustar_preparacion(
            plantilla, existentes.get(plantilla.pk, []),
            cotizacion.fecha_evento + timedelta(days=plantilla.dias_desplazamiento), hoy, horario, cotizacion)
        if tarea:
            resultado.append(tarea)
    return resultado


def sincronizar_preparacion(hoy) -> int:
    """Repasa los servicios confirmados que vienen, para que una plantilla nueva (o una venta
    movida sin guardar) también genere su tarea. Devuelve cuántas tareas nuevas hubo."""
    from comercial.models import Cotizacion

    con_plantilla = set(PlantillaChecklist.objects.filter(activa=True).values_list('tipo', flat=True))
    servicios = [s for s, tipo in PlantillaChecklist.TIPO_POR_SERVICIO.items() if tipo in con_plantilla]
    antes = TareaProgramada.objects.count()
    for cotizacion in Cotizacion.objects.filter(
            estado='CONFIRMADA', tipo_servicio__in=servicios, fecha_evento__range=(hoy, hoy + timedelta(days=DIAS_PREPARACION))):
        generar_tareas_turnover(cotizacion, hoy)
    return TareaProgramada.objects.count() - antes


def generar_tareas_mantenimiento(fecha) -> int:
    """Genera (idempotente) las tareas de mantenimiento recurrente que tocan `fecha`."""
    hechas = set(TareaProgramada.objects.filter(fecha=fecha, cotizacion=None).values_list('plantilla_id', flat=True))
    creadas = 0
    for plantilla in (PlantillaChecklist.objects.filter(tipo='MANTENIMIENTO_RECURRENTE', activa=True)
                      .select_related('responsable_default')):
        if plantilla.pk in hechas or not plantilla.fechas(fecha, fecha):
            continue
        _asignar(plantilla, fecha=fecha, hora_entrada=HORA_ENTRADA_NORMAL,
                 hora_limite=plantilla.hora_limite_default or HORA_SALIDA_NORMAL)
        creadas += 1
    return creadas


# ─────────────────────────── «Listo» del personal ───────────────────────────

def es_listo(texto: str) -> bool:
    return _normalizar(texto) in PALABRAS_LISTO


def _empleados_de(telefono: str) -> list:
    from nomina.models import Empleado
    tel = normalizar_telefono_wa(telefono)
    if not tel:
        return []
    return [e.pk for e in Empleado.objects.exclude(telefono='') if normalizar_telefono_wa(e.telefono) == tel]


def _abiertas_de(empleados, hoy):
    """Lo que tiene por terminar hoy: sus tareas del día y las que le regresaron."""
    return (TareaProgramada.objects.vigentes()
            .filter(Q(fecha=hoy) | Q(fecha__lt=hoy, revision='CORREGIR'),
                    responsable__in=empleados, completada_en__isnull=True)
            .order_by('fecha', 'hora_limite', 'id'))


def marcar_listo(telefono: str, hoy=None, ahora=None):
    """«Listo» de un `nomina.Empleado` responsable: marca como completada su tarea
    abierta con la hora límite más próxima. Devuelve el texto con que contestarle,
    o None si ese número no tiene tareas abiertas (el mensaje sigue el flujo normal)."""
    hoy = hoy or timezone.localdate()
    empleados = _empleados_de(telefono)
    if not empleados:
        return None
    with transaction.atomic():
        tarea = (_abiertas_de(empleados, hoy).select_for_update(of=('self',)).select_related('plantilla').first())
        if tarea is None:
            return None
        tarea.completada_en = ahora or timezone.now()
        tarea.completada_por_telefono = normalizar_telefono_wa(telefono)
        tarea.revision = 'PENDIENTE'
        tarea.save(update_fields=['completada_en', 'completada_por_telefono', 'revision', 'updated_at'])
    partes = [f'✅ Listo, quedó marcada como terminada: {tarea.titulo}. Gracias.']
    if tarea.pide_foto and not tarea.fotos.exists():
        partes.append('Falta la foto: mándala por aquí.')
    siguiente = _abiertas_de(empleados, hoy).select_related('plantilla').first()
    if siguiente:
        partes.append(f'Sigue: {siguiente.titulo}, antes de las {formato_hora_ampm(siguiente.hora_limite)}.')
    return '\n\n'.join(partes)


def _tarea_para_foto(telefono: str, hoy):
    """La tarea a la que corresponde una foto de ese número: la recién terminada que
    pide foto y no tiene, si no la que está haciendo, si no la última que terminó hoy."""
    empleados = _empleados_de(telefono)
    if not empleados:
        return None
    terminadas = (TareaProgramada.objects.vigentes()
                  .filter(responsable__in=empleados, completada_en__date=hoy).order_by('-completada_en'))
    return (terminadas.filter(pide_foto=True, fotos__isnull=True).first()
            or _abiertas_de(empleados, hoy).first() or terminadas.first())


def espera_foto_de(telefono: str) -> bool:
    """¿Una foto de este número es evidencia de una tarea de hoy?"""
    return _tarea_para_foto(telefono, timezone.localdate()) is not None


def recibir_foto(telefono: str, media_id: str, pie: str = '') -> tuple:
    """`(atendido, respuesta)` de una foto del personal: queda en su tarea. Con «listo» en el
    pie de foto, además la da por terminada."""
    tarea = _tarea_para_foto(telefono, timezone.localdate())
    if tarea is None:
        return False, None
    if tarea.fotos.count() >= MAX_FOTOS:
        return True, f'Ya tengo {MAX_FOTOS} fotos de {tarea.titulo}; con esas basta. Gracias.'
    try:
        contenido, _, extension = descargar_media_wa(media_id)
    except ValueError as e:
        return True, str(e)
    foto = FotoTarea(tarea=tarea, media_id=media_id)
    foto.archivo.save(f'tarea-{tarea.pk}-{timezone.now():%Y%m%d%H%M%S%f}{extension}', ContentFile(contenido), save=False)
    foto.save()
    if es_listo(pie):
        respuesta = marcar_listo(telefono)
        if respuesta:
            return True, respuesta
    cierre = '' if tarea.completada_en else ' Responde LISTO al terminar.'
    return True, f'Recibí la foto de {tarea.titulo}.{cierre}'


def recordar_por_terminar(ahora: datetime) -> int:
    """Un solo recordatorio al responsable, MINUTOS_RECORDATORIO antes de su hora límite."""
    enviados = 0
    for tarea in (TareaProgramada.objects.vigentes().select_related('plantilla', 'responsable')
                  .filter(fecha=ahora.date(), completada_en__isnull=True, estado_operativo='ENVIADO',
                          recordatorio_en__isnull=True)):
        if not tarea.limite - timedelta(minutes=MINUTOS_RECORDATORIO) <= ahora < tarea.limite:
            continue
        telefono = _telefono_responsable(tarea)
        if not telefono:
            continue
        TareaProgramada.objects.filter(pk=tarea.pk).update(recordatorio_en=timezone.now())
        aviso = Aviso(titulo=f'Falta poco: {tarea.titulo}', categoria='Operación',
                      lineas=[f'Termina antes de las *{formato_hora_ampm(tarea.hora_limite)}*'],
                      cierre='Responde LISTO al terminar. Si algo te detiene, avisa al encargado.')
        comm = _enviar_aviso(telefono, aviso, clave=f'tarea:{tarea.pk}:recordatorio')
        enviados += comm is not None and comm.estado != 'FALLIDO'
    return enviados


def avisar_sin_listo(ahora: datetime) -> int:
    """Una tarea de hoy sin «listo» 60 min después de su hora límite abre un
    pendiente NORMAL para el encargado, una sola vez (clave por tarea)."""
    abiertos = 0
    for tarea in (TareaProgramada.objects.vigentes().select_related('plantilla', 'responsable')
                  .filter(fecha=ahora.date(), completada_en__isnull=True)):
        if ahora < tarea.limite + timedelta(minutes=MINUTOS_SIN_LISTO):
            continue
        quien = tarea.responsable.nombre if tarea.responsable else 'sin responsable'
        pendiente = registrar_pendiente(
            titulo=f'Tarea sin aviso de «listo»: {tarea.titulo}', rol='ENCARGADO',
            tipo='OTRO', severidad='NORMAL', objeto=tarea,
            detalle=(f'{tarea.fecha:%d/%m/%Y}, hora límite {formato_hora_ampm(tarea.hora_limite)}, '
                     f'responsable: {quien}. Pasó más de una hora sin que respondiera «listo».'),
            clave_idempotencia=f'tarea:{tarea.pk}:sin_listo')
        abiertos += pendiente is not None
    return abiertos


# ─────────────────────────── Orquestación (cron) ────────────────────────────

def procesar_pendientes(ahora: datetime = None) -> dict:
    """
    Recorre las tareas con algo pendiente de enviar (incluye reintentos de
    FALLIDO) y dispara lo que ya esté en su horario. Pensado para correr cada
    10 minutos desde el cron — es la única función que llama el comando.
    """
    # Naive a propósito: fecha/hora_entrada/hora_limite son campos naive (hora
    # local de Mérida, sin zona), así que comparar contra localtime() sin tz
    # evita tener que aware-izar cada datetime calculado a partir de ellos.
    ahora = ahora or timezone.localtime().replace(tzinfo=None)
    contadores = {'aviso_horario': 0, 'operativo': 0}
    # Solo de hoy en adelante: un checklist de un día que ya pasó no le sirve a nadie.
    por_hacer = TareaProgramada.objects.vigentes().filter(fecha__gte=ahora.date(), completada_en__isnull=True)

    pendientes_aviso = por_hacer.filter(
        requiere_tiempo_extra=True,
    ).exclude(estado_aviso_horario__in=['ENVIADO', 'NO_APLICA'])
    for tarea in pendientes_aviso:
        if enviar_aviso_horario(tarea) == 'ENVIADO':
            contadores['aviso_horario'] += 1

    contadores['recordatorio'] = recordar_por_terminar(ahora)
    pendientes_operativo = por_hacer.exclude(estado_operativo='ENVIADO')
    for tarea in pendientes_operativo:
        if ahora >= tarea.hora_envio_operativo() and enviar_mensaje_operativo(tarea) == 'ENVIADO':
            contadores['operativo'] += 1

    contadores['sin_listo'] = avisar_sin_listo(ahora)
    return contadores
