"""
Supervisión de las actividades: el tablero del día, la revisión punto por punto y el
desempeño por persona. Quien supervisa trabaja en el ERP; el colaborador, solo por WhatsApp.

Cómo se mide (`rendimiento`):
- Cuentan las actividades cuya hora límite ya pasó, con responsable y a quien sí le llegó
  la lista. Si el mensaje no salió, la falla es nuestra: se cuenta aparte.
- **Terminadas**: contestó LISTO (o quien supervisa la dio por terminada).
- **A tiempo**: terminadas antes de su hora límite. Una que se regresó cuenta con la hora
  en que por fin quedó.
- **Bien a la primera**: de las revisadas, las que nunca se regresaron.
"""
import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from comunicacion.formato_wa import Aviso
from comunicacion.services_pendientes import _enviar_aviso
from core_erp import segundo_plano

from . import services
from .constantes import HORA_ENTRADA_NORMAL
from .models import PlantillaChecklist, PuntoTarea, TareaProgramada

logger = logging.getLogger(__name__)

DIAS_POR_REVISAR = 14
SEMANAS_TENDENCIA = 8
ICONOS_AREA = {
    'GENERAL': 'fa-clipboard', 'ALBERCA': 'fa-water', 'JARDIN': 'fa-leaf', 'BANOS': 'fa-shower',
    'COCINA': 'fa-utensils', 'HABITACIONES': 'fa-bed', 'SALON': 'fa-chair', 'INSTALACIONES': 'fa-plug',
}
TONOS = {'CANCELADA': 'neutro', 'APROBADA': 'exito', 'CORREGIR': 'error', 'POR_REVISAR': 'info',
         'ATRASADA': 'error', 'EN_CURSO': 'alerta', 'PROGRAMADA': 'neutro', 'PREVISTA': 'neutro'}
# Lo que pide atención va primero en la columna de cada persona.
ORDEN = {'CORREGIR': 0, 'ATRASADA': 0, 'EN_CURSO': 1, 'PROGRAMADA': 2, 'PREVISTA': 2, 'POR_REVISAR': 3,
         'APROBADA': 4, 'CANCELADA': 5}


def ahora_local() -> datetime:
    """Hora de Mérida sin zona, como se guardan fecha y horas de las tareas."""
    return timezone.localtime().replace(tzinfo=None)


# ─────────────────────────── Tablero ───────────────────────────

def _tarjeta(tarea: TareaProgramada, ahora) -> dict:
    situacion = tarea.situacion(ahora)
    return {
        'tarea': tarea, 'titulo': tarea.titulo, 'responsable': tarea.responsable, 'area': tarea.get_area_display(),
        'icono': ICONOS_AREA[tarea.area], 'hora_limite': tarea.hora_limite, 'cotizacion': tarea.cotizacion,
        'situacion': situacion, 'etiqueta': TareaProgramada.SITUACIONES[situacion], 'tono': TONOS[situacion],
        'puntos': len(tarea.textos()), 'fotos': len(tarea.fotos.all()),
        'falta_foto': situacion == 'POR_REVISAR' and tarea.pide_foto and not tarea.fotos.all(),
        # Sin esto el colaborador ni se enteró: se ve en la tarjeta, no solo en el log.
        'no_le_llego': tarea.estado_operativo == 'FALLIDO' and not tarea.completada_en,
        'tarde': bool(tarea.completada_en) and not tarea.a_tiempo,
    }


def _prevista(plantilla: PlantillaChecklist) -> dict:
    empleado = services._responsable_de(plantilla)
    return {
        'tarea': None, 'plantilla': plantilla, 'titulo': plantilla.titulo_mensaje(), 'responsable': empleado,
        'area': plantilla.get_area_display(), 'icono': ICONOS_AREA[plantilla.area],
        'hora_limite': plantilla.hora_limite_default or services.HORA_SALIDA_NORMAL,
        'situacion': 'PREVISTA', 'etiqueta': 'Prevista', 'tono': TONOS['PREVISTA'], 'puntos': plantilla.items.count(),
    }


def _previstas(desde, hasta, hoy) -> dict:
    """fecha → plantillas de mantenimiento que tocan y aún no tienen tarea (se crean el mismo día)."""
    desde = max(desde, hoy)
    if desde > hasta:
        return {}
    hechas = set(TareaProgramada.objects.filter(fecha__range=(desde, hasta), cotizacion=None)
                 .values_list('plantilla_id', 'fecha'))
    por_fecha = defaultdict(list)
    for plantilla in (PlantillaChecklist.objects.filter(tipo='MANTENIMIENTO_RECURRENTE', activa=True)
                      .select_related('responsable_default')):
        for fecha in plantilla.fechas(desde, hasta):
            if (plantilla.pk, fecha) not in hechas:
                por_fecha[fecha].append(plantilla)
    return por_fecha


def _semana(dia, hoy, previstas) -> list:
    lunes = dia - timedelta(days=dia.weekday())
    dias = [lunes + timedelta(days=n) for n in range(7)]
    total, hechas = Counter(), Counter()
    for fecha, completada in (TareaProgramada.objects.vigentes().filter(fecha__range=(dias[0], dias[-1]))
                              .values_list('fecha', 'completada_en')):
        total[fecha] += 1
        hechas[fecha] += completada is not None
    filas = []
    for fecha in dias:
        n = total[fecha] + len(previstas.get(fecha, []))
        faltan = n - hechas[fecha]
        tono = 'neutro' if not n or fecha > hoy else 'exito' if not faltan else 'alerta' if fecha == hoy else 'error'
        filas.append({'fecha': fecha, 'total': n, 'hechas': hechas[fecha], 'tono': tono,
                      'pct': hechas[fecha] * 100 // n if n else 0, 'es_hoy': fecha == hoy, 'elegido': fecha == dia})
    return filas


def _iniciales(nombre: str) -> str:
    return ''.join(p[0] for p in nombre.split()[:2]).upper() or '?'


def _base():
    return (TareaProgramada.objects.select_related('plantilla', 'responsable', 'cotizacion')
            .prefetch_related('puntos', 'fotos', 'plantilla__items'))


def tablero(dia, ahora=None) -> dict:
    ahora = ahora or ahora_local()
    hoy = ahora.date()
    lunes = dia - timedelta(days=dia.weekday())
    previstas = _previstas(lunes, lunes + timedelta(days=6), hoy)
    tarjetas = [_tarjeta(t, ahora) for t in _base().filter(fecha=dia)]
    tarjetas += [_prevista(p) for p in previstas.get(dia, [])]
    tarjetas.sort(key=lambda t: (ORDEN[t['situacion']], t['hora_limite'], t['titulo']))

    personas = {}
    for t in tarjetas:
        quien = t['responsable']
        grupo = personas.setdefault(quien.pk if quien else 0, {
            'empleado': quien, 'nombre': quien.nombre if quien else 'Sin responsable',
            'iniciales': _iniciales(quien.nombre) if quien else '?', 'tarjetas': [], 'total': 0, 'hechas': 0})
        grupo['tarjetas'].append(t)
        if t['situacion'] != 'CANCELADA':
            grupo['total'] += 1
            grupo['hechas'] += t['situacion'] in ('APROBADA', 'POR_REVISAR')
    for grupo in personas.values():
        grupo['pct'] = grupo['hechas'] * 100 // grupo['total'] if grupo['total'] else 0

    cuenta = Counter(t['situacion'] for t in tarjetas)
    total = len(tarjetas) - cuenta['CANCELADA']
    hechas = cuenta['APROBADA'] + cuenta['POR_REVISAR']
    return {
        'dia': dia, 'hoy': hoy, 'semana_anterior': dia - timedelta(days=7), 'semana_siguiente': dia + timedelta(days=7),
        'semana': _semana(dia, hoy, previstas),
        # Lo que no tiene responsable va primero: así nadie lo hace.
        'personas': sorted(personas.values(), key=lambda g: (g['empleado'] is not None, g['nombre'])),
        'total': total, 'hechas': hechas, 'pct': hechas * 100 // total if total else 0,
        'por_revisar': cuenta['POR_REVISAR'], 'atrasadas': cuenta['ATRASADA'], 'por_corregir': cuenta['CORREGIR'],
        'de_antes': [_tarjeta(t, ahora) for t in por_revisar_de_antes(hoy)] if dia == hoy else [],
    }


def por_revisar_de_antes(hoy):
    """Terminadas sin revisar y regresadas sin corregir de los días anteriores."""
    return (_base().vigentes().filter(fecha__lt=hoy, fecha__gte=hoy - timedelta(days=DIAS_POR_REVISAR))
            .filter(Q(completada_en__isnull=False, revision='PENDIENTE') | Q(revision='CORREGIR'))
            .order_by('fecha', 'hora_limite'))


def por_atender(ahora=None) -> dict:
    """Atrasadas de hoy y las que esperan revisión (panel de inicio)."""
    ahora = ahora or ahora_local()
    hoy = ahora.date()
    vigentes = TareaProgramada.objects.vigentes()
    return {
        'atrasadas': vigentes.filter(fecha=hoy, hora_limite__lt=ahora.time(), completada_en__isnull=True).count(),
        'por_revisar': vigentes.filter(fecha__range=(hoy - timedelta(days=DIAS_POR_REVISAR), hoy),
                                       completada_en__isnull=False, revision='PENDIENTE').count(),
    }


# ─────────────────────────── Revisión ───────────────────────────

def _bloquear(tarea) -> TareaProgramada:
    """La tarea recién leída y bloqueada: dos personas pueden revisar a la vez."""
    actual = TareaProgramada.objects.select_for_update(of=('self',)).get(pk=tarea.pk)
    if actual.cancelada_en:
        raise ValidationError('Esta actividad está marcada como «No se hará».')
    return actual


@transaction.atomic
def aprobar(tarea, usuario, nota: str = '') -> None:
    t = _bloquear(tarea)
    if not t.completada_en:
        raise ValidationError('Aún no está terminada: primero márcala como terminada.')
    t.copiar_puntos()
    t.puntos.update(resultado='BIEN')
    t.revision, t.revisada_por, t.revisada_en, t.nota_revision = 'APROBADA', usuario, timezone.now(), nota[:300]
    t.save(update_fields=['revision', 'revisada_por', 'revisada_en', 'nota_revision', 'updated_at'])


@transaction.atomic
def pedir_correccion(tarea, usuario, puntos_mal, nota: str = '') -> None:
    """Regresa la actividad con lo que falta; el responsable lo recibe por WhatsApp y vuelve a contestar LISTO."""
    t = _bloquear(tarea)
    if not t.completada_en:
        raise ValidationError('Aún no está terminada: no hay qué corregir.')
    mal = t.puntos.filter(pk__in=puntos_mal)
    if not mal and not nota.strip():
        raise ValidationError('Marca qué punto falta o escribe qué hay que corregir.')
    t.puntos.exclude(pk__in=puntos_mal).update(resultado='BIEN')
    mal.update(resultado='MAL', fallas=F('fallas') + 1)
    t.revision, t.revisada_por, t.revisada_en = 'CORREGIR', usuario, timezone.now()
    t.nota_revision, t.completada_en, t.correcciones = nota.strip()[:300], None, t.correcciones + 1
    t.save(update_fields=['revision', 'revisada_por', 'revisada_en', 'nota_revision', 'completada_en', 'correcciones',
                          'updated_at'])
    segundo_plano.enviar('avisos', _avisar_correccion, t.pk)


def _avisar_correccion(pk: int) -> None:
    t = TareaProgramada.objects.select_related('plantilla', 'responsable').get(pk=pk)
    telefono = services._telefono_responsable(t)
    if not telefono:
        logger.warning('Tarea #%s por corregir sin teléfono de responsable', pk)
        return
    _enviar_aviso(telefono, Aviso(
        titulo=f'Falta un detalle: {t.titulo}', categoria='Operación',
        lineas=t.textos(solo_mal=True) + ([t.nota_revision] if t.nota_revision else []),
        cierre='Cuando quede, responde LISTO.'), clave=f'tarea:{pk}:corregir:{t.correcciones}:{t.responsable_id}')


@transaction.atomic
def marcar_terminada(tarea, usuario, hora=None) -> None:
    """Quien supervisa la da por terminada (el colaborador lo hizo y no avisó)."""
    t = _bloquear(tarea)
    if t.completada_en:
        raise ValidationError('Ya estaba terminada.')
    ahora = ahora_local()
    if t.fecha > ahora.date():
        raise ValidationError('Todavía no llega su día.')
    cuando = datetime.combine(t.fecha, hora) if hora and t.revision != 'CORREGIR' else ahora
    if cuando > ahora:
        raise ValidationError('Esa hora todavía no llega.')
    t.completada_en, t.completada_por, t.completada_por_telefono = timezone.make_aware(cuando), usuario, ''
    t.revision = 'PENDIENTE'
    t.save(update_fields=['completada_en', 'completada_por', 'completada_por_telefono', 'revision', 'updated_at'])


@transaction.atomic
def reasignar(tarea, empleado) -> None:
    """Cambia al responsable. Si su día no ha pasado, la lista se le manda al nuevo."""
    t = _bloquear(tarea)
    if t.completada_en:
        raise ValidationError('Ya está terminada: el responsable no se puede cambiar.')
    if t.responsable_id == (empleado.pk if empleado else None):
        return
    t.responsable = empleado
    if t.revision == 'CORREGIR':   # Al nuevo solo le toca lo que faltó.
        segundo_plano.enviar('avisos', _avisar_correccion, t.pk)
    else:
        t.estado_operativo, t.recordatorio_en = 'PENDIENTE', None
        t.estado_aviso_horario = 'PENDIENTE' if t.requiere_tiempo_extra else 'NO_APLICA'
    t.save(update_fields=['responsable', 'estado_operativo', 'recordatorio_en', 'estado_aviso_horario', 'updated_at'])


@transaction.atomic
def cancelar(tarea, usuario, motivo: str) -> None:
    t = _bloquear(tarea)
    if not motivo.strip():
        raise ValidationError('Escribe por qué no se hará.')
    t.cancelada_en, t.cancelada_por, t.motivo_cancelacion = timezone.now(), usuario, motivo.strip()[:200]
    t.save(update_fields=['cancelada_en', 'cancelada_por', 'motivo_cancelacion', 'updated_at'])


@transaction.atomic
def crear_actividad(*, usuario, responsable, fecha, hora_limite, titulo='', textos=(), area='GENERAL', pide_foto=False,
                    plantilla=None) -> TareaProgramada:
    """Una actividad de una sola vez; con `plantilla`, toma de ella lo que no se escribió."""
    if plantilla:
        area, pide_foto = plantilla.area, pide_foto or plantilla.pide_foto
    tarea = TareaProgramada.objects.create(
        plantilla=plantilla, titulo_propio=titulo, area=area, pide_foto=pide_foto, responsable=responsable,
        fecha=fecha, hora_entrada=min(HORA_ENTRADA_NORMAL, hora_limite), hora_limite=hora_limite, created_by=usuario)
    tarea.copiar_puntos(list(textos) or None)
    if ahora_local() >= tarea.hora_envio_operativo():   # Es para ya: no espera la vuelta del programador.
        segundo_plano.enviar('avisos', _mandar_ahora, tarea.pk)
    return tarea


def _mandar_ahora(pk: int) -> None:
    services.enviar_mensaje_operativo(TareaProgramada.objects.select_related('plantilla', 'responsable').get(pk=pk))


# ─────────────────────────── Desempeño ───────────────────────────

def _pct(parte: int, total: int):
    return round(parte * 100 / total) if total else None


def _medir(tareas) -> dict:
    n = len(tareas)
    terminadas = sum(1 for t in tareas if t.completada_en)
    a_tiempo = sum(1 for t in tareas if t.a_tiempo)
    revisadas = [t for t in tareas if t.revisada_en]
    primera = sum(1 for t in revisadas if not t.correcciones)
    return {'total': n, 'terminadas': terminadas, 'a_tiempo': a_tiempo, 'sin_terminar': n - terminadas,
            'revisadas': len(revisadas), 'primera': primera, 'pct_terminadas': _pct(terminadas, n),
            'pct_a_tiempo': _pct(a_tiempo, n), 'pct_primera': _pct(primera, len(revisadas))}


def tono_pct(pct) -> str:
    return 'neutro' if pct is None else 'exito' if pct >= 90 else 'alerta' if pct >= 70 else 'error'


def _medibles(desde, hasta, ahora) -> tuple:
    """`(tareas que cuentan, cuántas no se pudieron mandar)` del periodo."""
    vencidas = [t for t in TareaProgramada.objects.vigentes().filter(fecha__range=(desde, hasta))
                .select_related('plantilla', 'responsable') if t.limite < ahora]
    cuentan = [t for t in vencidas if t.responsable_id and (t.completada_en or t.estado_operativo == 'ENVIADO')]
    return cuentan, len(vencidas) - len(cuentan)


def rendimiento(desde, hasta, ahora=None) -> dict:
    ahora = ahora or ahora_local()
    tareas, sin_mandar = _medibles(desde, hasta, ahora)
    por_persona, por_area = defaultdict(list), defaultdict(list)
    for t in tareas:
        por_persona[t.responsable].append(t)
        por_area[t.get_area_display()].append(t)

    def filas(grupos, nombre):
        datos = [{'nombre': nombre(k), **_medir(v)} for k, v in grupos.items()]
        for f in datos:
            f['tono'] = tono_pct(f['pct_a_tiempo'])
        return sorted(datos, key=lambda f: (f['pct_a_tiempo'], -f['total'], f['nombre']))

    lunes = hasta - timedelta(days=hasta.weekday())
    semanas = []
    recientes, _ = _medibles(lunes - timedelta(weeks=SEMANAS_TENDENCIA - 1), hasta, ahora)
    for n in range(SEMANAS_TENDENCIA):
        inicio = lunes - timedelta(weeks=SEMANAS_TENDENCIA - 1 - n)
        fila = _medir([t for t in recientes if inicio <= t.fecha <= inicio + timedelta(days=6)])
        semanas.append({'inicio': inicio, 'fin': inicio + timedelta(days=6), **fila,
                        'tono': tono_pct(fila['pct_a_tiempo'])})
    fallas = (PuntoTarea.objects.filter(fallas__gt=0, tarea__fecha__range=(desde, hasta), tarea__cancelada_en=None)
              .values('texto').annotate(veces=Sum('fallas')).order_by('-veces', 'texto')[:8])
    general = _medir(tareas)
    return {**general, 'desde': desde, 'hasta': hasta, 'sin_mandar': sin_mandar,
            'tono_terminadas': tono_pct(general['pct_terminadas']), 'tono_a_tiempo': tono_pct(general['pct_a_tiempo']),
            'tono_primera': tono_pct(general['pct_primera']),
            'personas': filas(por_persona, lambda e: e.nombre), 'areas': filas(por_area, str),
            'semanas': semanas, 'fallas': list(fallas)}


def linea_resumen(hoy) -> str:
    """Una línea para el resumen del lunes a Dirección con la semana que cerró; vacía si no hubo actividades."""
    lunes = hoy - timedelta(days=hoy.weekday() + 7)
    tareas, _ = _medibles(lunes, lunes + timedelta(days=6), ahora_local())
    if not tareas:
        return ''
    m = _medir(tareas)
    texto = f"Actividades de la Quinta: {m['terminadas']} de {m['total']} terminadas, {m['a_tiempo']} a tiempo"
    pendientes = Counter(t.responsable.nombre for t in tareas if not t.completada_en)
    if pendientes:
        texto += '. Sin terminar: ' + ', '.join(f'{nombre} {n}' for nombre, n in pendientes.most_common(3))
    return texto
