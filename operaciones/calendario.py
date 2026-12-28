"""
Cadencia del mantenimiento recurrente: en qué fechas toca. Funciones puras, fuente
única para el cron que genera las tareas, el tablero (lo que viene) y la ficha de la
plantilla (próximas fechas).

- QUINCENAL: los días elegidos, una semana sí y una no. La primera semana es la del
  primer día elegido en o después de `inicio`.
- DOS_MES: el día del mes elegido y 15 días después (1 y 16, 13 y 28).
- Por mes (mensual a anual): el día del mes, cada N meses desde la primera vez que cae
  en o después de `inicio`.
"""
from datetime import timedelta

MESES_POR_CADENCIA = {'MENSUAL': 1, 'BIMESTRAL': 2, 'TRIMESTRAL': 3, 'SEMESTRAL': 6, 'ANUAL': 12}
DIAS_ENTRE_VECES_DEL_MES = 15
NOMBRES_DIAS = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
FRECUENCIA_MESES = {'MENSUAL': 'Cada mes', 'BIMESTRAL': 'Cada 2 meses', 'TRIMESTRAL': 'Cada 3 meses',
                    'SEMESTRAL': 'Cada 6 meses', 'ANUAL': 'Una vez al año'}


def _lunes(fecha):
    return fecha - timedelta(days=fecha.weekday())


def _mes(fecha) -> int:
    return fecha.year * 12 + fecha.month


def corresponde(cadencia, dias, dia_mes, inicio, fecha) -> bool:
    """¿Toca en `fecha`? `dias` son los de la semana (0 = lunes)."""
    if inicio and fecha < inicio:
        return False
    if cadencia == 'DIARIA':
        return True
    if cadencia == 'SEMANAL':
        return fecha.weekday() in dias
    if cadencia == 'QUINCENAL':
        if fecha.weekday() not in dias or not inicio:
            return False
        primera = next(d for d in (inicio + timedelta(days=n) for n in range(7)) if d.weekday() in dias)
        return (_lunes(fecha) - _lunes(primera)).days % 14 == 0
    if dia_mes is None:
        return False
    if cadencia == 'DOS_MES':
        return fecha.day in (dia_mes, dia_mes + DIAS_ENTRE_VECES_DEL_MES)
    meses = MESES_POR_CADENCIA.get(cadencia)
    if meses is None or fecha.day != dia_mes:
        return False
    if meses == 1 or not inicio:
        return meses == 1
    primer_mes = _mes(inicio) + (1 if inicio.day > dia_mes else 0)
    return (_mes(fecha) - primer_mes) % meses == 0


def fechas_en_rango(cadencia, dias, dia_mes, inicio, desde, hasta) -> list:
    return [f for f in (desde + timedelta(days=n) for n in range((hasta - desde).days + 1))
            if corresponde(cadencia, dias, dia_mes, inicio, f)]


def describir_cadencia(cadencia, dias, dia_mes) -> str:
    """«Cada 2 semanas: lunes y jueves»; «Sin programar» si le falta el día."""
    if cadencia == 'DIARIA':
        return 'Todos los días'
    if cadencia in ('SEMANAL', 'QUINCENAL') and dias:
        nombres = [NOMBRES_DIAS[d] for d in dias]
        lista = nombres[0] if len(nombres) == 1 else f"{', '.join(nombres[:-1])} y {nombres[-1]}"
        return f"{'Cada semana' if cadencia == 'SEMANAL' else 'Cada 2 semanas'}: {lista}"
    if cadencia == 'DOS_MES' and dia_mes:
        return f'Días {dia_mes} y {dia_mes + DIAS_ENTRE_VECES_DEL_MES} de cada mes'
    if cadencia in FRECUENCIA_MESES and dia_mes:
        return f'{FRECUENCIA_MESES[cadencia]}, el día {dia_mes}'
    return 'Sin programar'
