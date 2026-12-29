"""
Pago y costo de una persona contratada por evento (LFT y Ley del Seguro Social).

Fuente única: ninguna pantalla ni plantilla repite estos cálculos. Las cifras que cambian cada año
(salarios mínimos, UMA, prima de riesgo, impuesto estatal) viven en `ValoresEventuales`; aquí solo están
las que fija la ley.

El IMSS es una ESTIMACIÓN para saber cuánto cuesta el evento: lo que se paga es lo que diga la línea que
entrega el contador (`CuotaEventual.importe`). El ISR no se calcula: lo indica el contador.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core_erp.impuestos import centavos

CERO = Decimal('0.00')
D = Decimal
HORAS_POR_JORNADA = {'DIURNA': D('8'), 'MIXTA': D('7.5'), 'NOCTURNA': D('7')}  # arts. 60 y 61 LFT
ETIQUETA_JORNADA = {'DIURNA': 'de día', 'MIXTA': 'mixta', 'NOCTURNA': 'de noche'}
MINUTOS_NOCHE = 210            # 3.5 h o más de noche: la jornada cuenta como nocturna
MAX_HORAS_DIA = 12             # ordinaria + extra
DIAS_PRESTACIONES = D('30')    # al año: 15 de aguinaldo + 12 de vacaciones + 3 de prima vacacional
DIAS_INTEGRACION = D('18')     # aguinaldo y prima vacacional que integran el salario base de cotización
TASA_PRIMA_DOMINICAL = D('0.25')

# Cuotas de la Ley del Seguro Social, como fracción. Incluye la parte del trabajador: la paga la Quinta
# (obligatorio con salario mínimo, art. 36 LSS; decisión propia arriba del mínimo).
CUOTA_FIJA_UMA = D('0.204')
EXCEDENTE_3_UMA = D('0.011') + D('0.004')
MENSUALES = D('0.007') + D('0.0105') + D('0.0175') + D('0.01')          # patrón, sin riesgo de trabajo
MENSUALES_TRABAJADOR = D('0.0025') + D('0.00375') + D('0.00625')
RETIRO = D('0.02')
CESANTIA_TRABAJADOR = D('0.01125')
INFONAVIT = D('0.05')

# Cesantía y vejez del patrón: % por salario base en UMA (transitorio 2.º del decreto del 16/12/2020).
TOPES_UMA = (D('1.50'), D('2.00'), D('2.50'), D('3.00'), D('3.50'), D('4.00'), None)
CESANTIA_INICIAL = D('3.150')  # también la de un salario mínimo, siempre
CESANTIA = {
    2026: ('3.676', '4.851', '5.556', '6.026', '6.361', '6.613', '7.513'),
    2027: ('3.807', '5.276', '6.157', '6.745', '7.164', '7.479', '8.603'),
    2030: ('4.202', '6.552', '7.962', '8.902', '9.573', '10.077', '11.875'),
}


def tasa_cesantia(anio: int, base: Decimal, uma: Decimal, minimo: Decimal) -> Decimal:
    if base <= minimo:
        return CESANTIA_INICIAL / 100
    veces = centavos(base / uma)
    i = next(n for n, tope in enumerate(TOPES_UMA) if tope is None or veces <= tope)
    anio = min(max(anio, 2026), 2030)
    if anio in CESANTIA:
        return D(CESANTIA[anio][i]) / 100
    # 2028 y 2029: el decreto sube lo mismo cada año, de 2022 a 2030.
    avance = D(anio - 2022) / 8
    return (CESANTIA_INICIAL + (D(CESANTIA[2030][i]) - CESANTIA_INICIAL) * avance) / 100


# --- Días hábiles --------------------------------------------------------------------------------

def _lunes(anio, mes, cual):
    primero = date(anio, mes, 1)
    return primero + timedelta(days=(-primero.weekday()) % 7 + 7 * (cual - 1))


def es_habil(dia: date) -> bool:
    if dia.weekday() >= 5:
        return False
    fijos = {(1, 1), (5, 1), (9, 16), (12, 25)}
    return (dia.month, dia.day) not in fijos and dia not in (
        _lunes(dia.year, 2, 1), _lunes(dia.year, 3, 3), _lunes(dia.year, 11, 3))


def mover_habiles(dia: date, cuantos: int) -> date:
    """`cuantos` días hábiles después (o antes, si es negativo) de `dia`."""
    paso = timedelta(days=1 if cuantos > 0 else -1)
    faltan = abs(cuantos)
    while faltan:
        dia += paso
        faltan -= es_habil(dia)
    return dia


# --- Jornada -------------------------------------------------------------------------------------

def _local(momento: datetime) -> datetime:
    return timezone.localtime(momento) if timezone.is_aware(momento) else momento


def minutos_de_noche(inicio: datetime, fin: datetime) -> int:
    """Minutos entre las 8 p. m. y las 6 a. m."""
    inicio, fin = _local(inicio).replace(tzinfo=None), _local(fin).replace(tzinfo=None)
    total, dia = 0, inicio.date() - timedelta(days=1)
    while dia <= fin.date():
        desde = max(inicio, datetime.combine(dia, time(20)))
        hasta = min(fin, datetime.combine(dia + timedelta(days=1), time(6)))
        total += max(0, int((hasta - desde).total_seconds() // 60))
        dia += timedelta(days=1)
    return total


def tipo_de_jornada(inicio: datetime, fin: datetime) -> str:
    minutos = int((fin - inicio).total_seconds() // 60)
    noche = minutos_de_noche(inicio, fin)
    if noche >= MINUTOS_NOCHE or (noche and noche == minutos):
        return 'NOCTURNA'
    return 'MIXTA' if noche else 'DIURNA'


@dataclass(frozen=True)
class Calculo:
    jornada: str
    horas: Decimal
    horas_extra: Decimal
    dias_imss: int
    salario_base: Decimal          # salario diario integrado (SBC) que se reporta en el alta
    salario: Decimal
    descanso: Decimal
    prima_dominical: Decimal
    extra: Decimal
    prestaciones: Decimal
    isr: Decimal
    imss: Decimal
    rcv_infonavit: Decimal
    impuesto_estatal: Decimal

    @property
    def bruto(self):
        return self.salario + self.descanso + self.prima_dominical + self.extra + self.prestaciones

    @property
    def neto(self):
        return self.bruto - self.isr

    @property
    def costo(self):
        return self.bruto + self.imss + self.rcv_infonavit + self.impuesto_estatal


def calcular(salario_diario, inicio, fin, valores, *, isr=CERO, asistio=True) -> Calculo:
    """`salario_diario` por la jornada; `valores` es el `ValoresEventuales` vigente. Si no asistió solo
    quedan las cuotas del alta que ya se presentó."""
    salario_diario = D(salario_diario)
    if fin <= inicio:
        raise ValidationError('La salida debe ser después de la entrada.')
    horas = D(int((fin - inicio).total_seconds() // 60)) / 60
    if horas > MAX_HORAS_DIA:
        raise ValidationError(f'Son más de {MAX_HORAS_DIA} horas: la ley no permite una jornada tan larga. '
                              'Divide el turno entre dos personas.')
    jornada = tipo_de_jornada(inicio, fin)
    tope = HORAS_POR_JORNADA[jornada]
    horas_extra = max(D('0'), horas - tope)
    entrada, salida = _local(inicio).date(), _local(fin).date()

    prima = salario_diario * TASA_PRIMA_DOMINICAL if entrada.weekday() == 6 else D('0')
    base = centavos(salario_diario * (1 + DIAS_INTEGRACION / 365) + prima)
    dias = (salida - entrada).days + 1
    uma = valores.uma
    excedente = max(D('0'), base - 3 * uma) * EXCEDENTE_3_UMA
    imss = centavos(dias * (uma * CUOTA_FIJA_UMA + excedente
                            + base * (MENSUALES + MENSUALES_TRABAJADOR + valores.prima_riesgo)))
    cesantia = tasa_cesantia(entrada.year, base, uma, valores.salario_minimo)
    rcv = centavos(dias * base * (RETIRO + cesantia + CESANTIA_TRABAJADOR + INFONAVIT))

    if not asistio:
        return Calculo(jornada, D('0'), D('0'), dias, base, CERO, CERO, CERO, CERO, CERO, CERO, imss, rcv, CERO)
    partes = dict(
        salario=centavos(salario_diario), descanso=centavos(salario_diario / 6), prima_dominical=centavos(prima),
        extra=centavos(salario_diario / tope * 2 * horas_extra),
        prestaciones=centavos(salario_diario * DIAS_PRESTACIONES / 365))
    bruto = sum(partes.values())
    isr = centavos(isr)
    if isr < 0 or isr >= bruto:
        raise ValidationError('El ISR debe ser menor que el pago.')
    return Calculo(jornada=jornada, horas=centavos(horas), horas_extra=centavos(horas_extra), dias_imss=dias,
                   salario_base=base, isr=isr, imss=imss, rcv_infonavit=rcv,
                   impuesto_estatal=centavos(bruto * valores.impuesto_estatal), **partes)
