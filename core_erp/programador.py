"""
Programador único (Issue #423): la tabla de tareas y el cálculo de sus ranuras.

Un solo cron de Railway (cada 5 min) corre `manage.py programador`, que lee
`TAREAS`, calcula la última ranura vencida de cada una y la corre una sola vez
(ver `operaciones/management/commands/programador.py`). Todo horario está en
America/Merida y una ranura es siempre un `datetime` con zona.

Los comandos con `--aplicar` lo conservan aquí: sin él solo simulan.
"""
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Tuple
from zoneinfo import ZoneInfo

ZONA = ZoneInfo('America/Merida')

LUNES, MARTES, MIERCOLES, JUEVES, VIERNES, SABADO, DOMINGO = range(7)


def _hora(texto: str) -> time:
    hh, mm = texto.split(':')
    return time(int(hh), int(mm))


def _local(ahora: datetime) -> datetime:
    return ahora.astimezone(ZONA)


def _a_ranura(dia, hora: time) -> datetime:
    return datetime.combine(dia, hora, tzinfo=ZONA)


@dataclass(frozen=True)
class cada:
    """Cada N minutos contados desde la medianoche local (N divide a 1,440)."""
    minutos: int

    def ultima_ranura(self, ahora: datetime) -> datetime:
        local = _local(ahora)
        medianoche = local.replace(hour=0, minute=0, second=0, microsecond=0)
        transcurridos = int((local - medianoche).total_seconds() // 60)
        return medianoche + timedelta(minutes=transcurridos - transcurridos % self.minutos)

    def __str__(self):
        return f'cada {self.minutos} min'


@dataclass(frozen=True)
class diario:
    hora: str

    def ultima_ranura(self, ahora: datetime) -> datetime:
        local = _local(ahora)
        ranura = _a_ranura(local.date(), _hora(self.hora))
        return ranura if ranura <= local else _a_ranura(local.date() - timedelta(days=1), _hora(self.hora))

    def __str__(self):
        return f'diario {self.hora}'


@dataclass(frozen=True)
class semanal:
    dia: int  # 0 = lunes … 6 = domingo
    hora: str

    def ultima_ranura(self, ahora: datetime) -> datetime:
        local = _local(ahora)
        atras = (local.weekday() - self.dia) % 7
        ranura = _a_ranura(local.date() - timedelta(days=atras), _hora(self.hora))
        return ranura if ranura <= local else ranura - timedelta(days=7)

    def __str__(self):
        return f'semanal {("lun", "mar", "mié", "jue", "vie", "sáb", "dom")[self.dia]} {self.hora}'


@dataclass(frozen=True)
class mensual:
    dia: int  # día del mes; si el mes es más corto, el último día
    hora: str

    def _en(self, anio: int, mes: int) -> datetime:
        return _a_ranura(datetime(anio, mes, min(self.dia, monthrange(anio, mes)[1])).date(), _hora(self.hora))

    def ultima_ranura(self, ahora: datetime) -> datetime:
        local = _local(ahora)
        ranura = self._en(local.year, local.month)
        if ranura <= local:
            return ranura
        anio, mes = (local.year - 1, 12) if local.month == 1 else (local.year, local.month - 1)
        return self._en(anio, mes)

    def __str__(self):
        return f'mensual día {self.dia} {self.hora}'


@dataclass(frozen=True)
class Tarea:
    nombre: str
    comando: str
    horario: object
    tolerancia: timedelta
    args: Tuple[str, ...] = ()


MIN = timedelta(minutes=1)
HORA = timedelta(hours=1)

# Horarios en hora de Mérida. La tolerancia es cuánto después de su ranura se
# sigue corriendo una tarea atrasada y cuánto tarda el vigilante en avisar si
# no corrió; las diarias dan margen de horas, las mensuales de un día.
TAREAS = (
    Tarea('cerrar_cotizaciones', 'cerrar_cotizaciones', diario('00:10'), 6 * HORA),
    Tarea('enviar_recordatorios', 'enviar_recordatorios', diario('18:00'), 3 * HORA),
    Tarea('enviar_guias', 'enviar_guias', diario('09:00'), 6 * HORA),
    Tarea('enviar_recordatorios_contador', 'enviar_recordatorios_contador', diario('18:00'), 6 * HORA),
    Tarea('procesar_tareas_operativas', 'procesar_tareas_operativas', cada(15), 45 * MIN),
    Tarea('avisar_vencimientos', 'avisar_vencimientos', diario('07:05'), 6 * HORA, ('--aplicar',)),
    Tarea('sincronizar_sat', 'sincronizar_sat', cada(60), 3 * HORA),
    Tarea('sincronizar_comisiones_openpay', 'sincronizar_comisiones_openpay', mensual(2, '08:45'), 24 * HORA,
          ('--aplicar',)),
    Tarea('purgar_conversaciones_whatsapp', 'purgar_conversaciones_whatsapp', diario('03:00'), 12 * HORA,
          ('--aplicar',)),
    Tarea('atender_comentarios', 'atender_comentarios', cada(10), 45 * MIN),
    Tarea('enviar_seguimientos', 'enviar_seguimientos', diario('10:52'), 6 * HORA),
    Tarea('resumir_preguntas_agente', 'resumir_preguntas_agente', semanal(LUNES, '08:52'), 24 * HORA,
          ('--aplicar',)),
    Tarea('preparar_renovaciones', 'preparar_renovaciones', diario('07:20'), 6 * HORA, ('--aplicar',)),
    Tarea('revisar_pedidos_proveedor', 'revisar_pedidos_proveedor', diario('07:45'), 6 * HORA),
    Tarea('revisar_eventuales', 'revisar_eventuales', diario('07:50'), 6 * HORA),
    Tarea('coordinar_proveedores', 'coordinar_proveedores', cada(15), 45 * MIN),
    Tarea('enviar_listas_compras', 'enviar_listas_compras', diario('08:30'), 6 * HORA),
    Tarea('pedir_consentimientos_pendientes', 'pedir_consentimientos_pendientes', diario('10:20'), 6 * HORA),
    Tarea('enviar_encuestas', 'enviar_encuestas', diario('10:30'), 6 * HORA),
    Tarea('enviar_reactivaciones', 'enviar_reactivaciones', diario('11:15'), 6 * HORA),
    Tarea('solicitar_inspecciones_deposito', 'solicitar_inspecciones_deposito', diario('09:45'), 6 * HORA),
    Tarea('devolver_depositos_sin_reporte', 'devolver_depositos_sin_reporte', cada(60), 3 * HORA, ('--aplicar',)),
    Tarea('enviar_recordatorios_visitas', 'enviar_recordatorios_visitas', diario('18:00'), 3 * HORA),
    Tarea('enviar_avisos_previos_visitas', 'enviar_avisos_previos_visitas', cada(10), 30 * MIN),
    Tarea('revisar_pendientes', 'revisar_pendientes', cada(15), 45 * MIN),
    Tarea('enviar_resumen_diario', 'enviar_resumen_diario', diario('08:00'), 6 * HORA),
    Tarea('enviar_parte_del_dia', 'enviar_parte_del_dia', diario('08:05'), 6 * HORA),
    Tarea('enviar_resumen_semanal', 'enviar_resumen_semanal', semanal(LUNES, '08:30'), 24 * HORA),
    Tarea('revisar_desviacion', 'revisar_desviacion', diario('09:30'), 6 * HORA),
    # Diarias sobre la semana cerrada: el lunes hacen el trabajo y los demás días completan lo que faltó.
    Tarea('sync_jibble', 'sync_jibble', diario('07:30'), 6 * HORA),
    Tarea('enviar_nomina_semanal', 'enviar_nomina_semanal', diario('09:00'), 6 * HORA),
    Tarea('preguntar_cfdi_contador', 'preguntar_cfdi_contador', diario('10:00'), 6 * HORA),
    Tarea('reprocesar_estados_correo', 'reprocesar_estados_correo', diario('09:15'), 6 * HORA, ('--aplicar',)),
    Tarea('revisar_declaraciones_impuestos', 'revisar_declaraciones_impuestos', diario('09:20'), 6 * HORA),
    Tarea('enviar_cierre_mensual', 'enviar_cierre_mensual', diario('09:40'), 6 * HORA),
    Tarea('sincronizar_prospectos', 'sincronizar_prospectos', diario('06:40'), 6 * HORA),
    Tarea('sincronizar_gasto_anuncios', 'sincronizar_gasto_anuncios', diario('07:10'), 6 * HORA),
    Tarea('generar_snapshot_marketing', 'generar_snapshot_marketing', diario('07:40'), 6 * HORA),
    Tarea('generar_decisiones_marketing', 'generar_decisiones_marketing', diario('08:10'), 6 * HORA),
    Tarea('revisar_respuesta_prospectos', 'revisar_respuesta_prospectos', cada(5), 30 * MIN),
    Tarea('enviar_eventos_conversion', 'enviar_eventos_conversion', cada(15), 45 * MIN),
    Tarea('mantener_referidos', 'mantener_referidos', diario('06:55'), 6 * HORA),
    Tarea('enviar_resumen_ventas', 'enviar_resumen_ventas', semanal(LUNES, '08:45'), 24 * HORA),
    Tarea('sincronizar_comisiones', 'sincronizar_comisiones', diario('06:30'), 6 * HORA),
    Tarea('cortes_ventas_visitas', 'generar_cortes_ventas', semanal(DOMINGO, '08:20'), 24 * HORA, ('--visitas',)),
    Tarea('cortes_ventas_comisiones_16', 'generar_cortes_ventas', mensual(16, '08:20'), 24 * HORA,
          ('--comisiones',)),
    Tarea('cortes_ventas_comisiones_01', 'generar_cortes_ventas', mensual(1, '08:20'), 24 * HORA,
          ('--comisiones',)),
    Tarea('sincronizar_resenas_google', 'sincronizar_resenas_google', diario('09:00'), 6 * HORA),
    Tarea('purgar_contadores', 'purgar_contadores', cada(60), 3 * HORA),
    Tarea('generar_variantes_imagenes', 'generar_variantes_imagenes', cada(60), 3 * HORA),
    Tarea('generar_catalogo_pdf', 'generar_catalogo_pdf', cada(15), 45 * MIN),
    Tarea('purgar_ejecuciones_cron', 'purgar_ejecuciones_cron', diario('03:30'), 12 * HORA),
    Tarea('purgar_sesiones', 'clearsessions', diario('03:40'), 12 * HORA),
)

POR_NOMBRE = {t.nombre: t for t in TAREAS}
