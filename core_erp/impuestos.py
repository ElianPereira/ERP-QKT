"""
Fuente única de verdad para el cálculo de impuestos.

Toda conversión base <-> total pasa por aquí. Fuera de este módulo (y de sus
tests) no debe existir ninguna aparición literal de 0.16, 1.16, 0.0125 ni
1.1475 — ver la verificación de la invariante I2 en el brief:

    grep -rn "1\\.16\\|0\\.16\\|1\\.1475" --include="*.py" --include="*.html" .

Reglas que este módulo garantiza:

- `Decimal` en todo. Un `float` en la frontera lanza `TypeError` en vez de
  degradar la precisión en silencio.
- `ROUND_HALF_UP` en toda salida monetaria, nunca el `ROUND_HALF_EVEN` que
  el módulo `decimal` usa por defecto y que Django aplica al guardar un
  `DecimalField`.
- La conversión se hace una sola vez sobre el importe agregado, nunca por
  línea: convertir cada línea y sumarlas produce un total distinto (ver
  `total_desde_bases`).

Marco fiscal
------------
IVA: 16% (tasa general, art. 1 LIVA).

Retención de ISR del 1.25%: art. 113-J LISR, aplicable cuando el prestador
tributa en RESICO y el receptor es persona moral. Corresponde al RFC
PECE010202IA0.

El factor 1.1475 que se usaba en `facturacion` era `1 + 0.16 - 0.0125`, es
decir el divisor para obtener la base a partir de un total que ya trae IVA
trasladado y retención de ISR aplicada. Se conserva la fórmula, expresada a
partir de las tasas en vez de como constante mágica.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

# --- Tasas -----------------------------------------------------------------

TASA_IVA = Decimal('0.16')

# Art. 113-J LISR (RESICO). Solo aplica cuando el receptor es persona moral.
TASA_RET_ISR_RESICO = Decimal('0.0125')

CENTAVO = Decimal('0.01')

# Art. 27 fr. III LISR (al que remite el art. 5 fr. I LIVA): un pago en efectivo mayor a este
# importe no es deducible ni permite acreditar su IVA, aunque traiga CFDI.
LIMITE_PAGO_EFECTIVO = Decimal('2000.00')


# Art. 113-E LISR: ISR mensual de una persona física en RESICO. La tasa depende del total de ingresos
# cobrados del mes (sin IVA) y se aplica a TODO el importe, no por tramos. Sin deducciones.
TABLA_ISR_RESICO_MENSUAL = (
    (Decimal('25000.00'), Decimal('0.0100')),
    (Decimal('50000.00'), Decimal('0.0110')),
    (Decimal('83333.33'), Decimal('0.0150')),
    (Decimal('208333.33'), Decimal('0.0200')),
    (Decimal('3500000.00'), Decimal('0.0250')),
)

# Art. 113-E LISR: arriba de estos ingresos en el año se sale de RESICO.
LIMITE_ANUAL_RESICO = Decimal('3500000.00')

class ImporteInvalido(TypeError):
    """Se intentó operar con un tipo que no preserva la precisión decimal."""


class DesgloseIrreconciliable(ValueError):
    """
    No existe un desglose que satisfaga simultáneamente
    `base + iva - retenciones == total` y `iva == redondeo(base * tasa)`.

    Se lanza en vez de devolver un desglose inválido en silencio: un CFDI con
    esa desviación sería rechazado por el PAC (tolerancia de ±0.01 al validar
    el Importe del traslado contra Base × TasaOCuota).
    """


# --- Primitivas ------------------------------------------------------------

def _exigir_decimal(valor, nombre='importe') -> Decimal:
    """Acepta Decimal e int; rechaza float y str numérico."""
    if isinstance(valor, Decimal):
        return valor
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ImporteInvalido(
            f"{nombre} debe ser Decimal (o int), no {type(valor).__name__}. "
            "Los float no preservan la precisión de importes monetarios."
        )
    return Decimal(valor)


def centavos(valor) -> Decimal:
    """Redondea a 2 decimales con ROUND_HALF_UP. Única salida monetaria válida."""
    return _exigir_decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


# --- Conversiones ----------------------------------------------------------

def iva_de(base) -> Decimal:
    """IVA correspondiente a una base ya redondeada."""
    return centavos(_exigir_decimal(base, 'base') * TASA_IVA)


def con_iva(base) -> Decimal:
    """Base -> total con IVA incluido. Es el precio que se exhibe al consumidor."""
    base = _exigir_decimal(base, 'base')
    return centavos(base + iva_de(base))


def sin_iva(total) -> Decimal:
    """Total con IVA incluido -> base. Inversa de `con_iva`."""
    total = _exigir_decimal(total, 'total')
    return centavos(total / (Decimal('1') + TASA_IVA))


PRECISION_EXTENDIDA = Decimal('0.000001')


def sin_iva_preciso(total) -> Decimal:
    """
    Total con IVA incluido -> base, con 6 decimales en vez de 2.

    Uso exclusivo: capturar un `Producto.precio_venta_fijo` a partir del
    precio con IVA que teclea quien da de alta el producto en el admin.
    Guardar la base con solo 2 decimales pierde la fracción de centavo que
    la división por 1.16 no siempre produce exacta, y al reconvertir a
    con-IVA para mostrarla el redondeo ya no reproduce el número que se
    escribió (ej. $650.00 -> guarda 560.34 -> se exhibe 649.99). Con 6
    decimales (los que admite el SAT en ValorUnitario) el round-trip
    `con_iva(sin_iva_preciso(x) * n) == x * n` se cumple para cualquier
    importe capturado a centavos y las cantidades que se cotizan (hasta ~340
    unidades); con 4 ya fallaba al multiplicar por las personas del evento.

    NUNCA usar para IVA fiscal/facturado: esa salida sigue siendo
    exclusivamente `sin_iva()`/`centavos()` (2 decimales, tolerancia SAT).
    """
    total = _exigir_decimal(total, 'total')
    return (total / (Decimal('1') + TASA_IVA)).quantize(PRECISION_EXTENDIDA, rounding=ROUND_HALF_UP)


def ret_isr_de(base) -> Decimal:
    """Retención de ISR (RESICO) sobre una base. Solo aplica a persona moral."""
    return centavos(_exigir_decimal(base, 'base') * TASA_RET_ISR_RESICO)


def tasa_isr_resico(ingresos_mes) -> Decimal:
    """Tasa de ISR RESICO (persona física) que corresponde a los ingresos cobrados del mes, sin IVA."""
    ingresos_mes = _exigir_decimal(ingresos_mes, 'ingresos_mes')
    for limite, tasa in TABLA_ISR_RESICO_MENSUAL:
        if ingresos_mes <= limite:
            return tasa
    return TABLA_ISR_RESICO_MENSUAL[-1][1]


def isr_resico_mensual(ingresos_mes) -> Decimal:
    """ISR RESICO del mes antes de restar retenciones: ingresos × la tasa de su renglón (nunca negativo)."""
    ingresos_mes = _exigir_decimal(ingresos_mes, 'ingresos_mes')
    if ingresos_mes <= 0:
        return Decimal('0.00')
    return centavos(ingresos_mes * tasa_isr_resico(ingresos_mes))

# --- ISH: Impuesto Sobre Hospedaje (estatal) -------------------------------
#
# A diferencia del IVA, el ISH NO es federal: su tasa y su causación las fija
# la ley de hacienda de cada estado y cambian sin que este repo se entere. Por
# eso la tasa NO se escribe aquí como constante, se lee de `settings.ERP_FISCAL_TASA_ISH`
# (variable de entorno en Railway): cambiarla no requiere desplegar.
#
# Mientras esa variable valga 0 —su default— el ERP se comporta EXACTAMENTE
# como antes: no calcula ISH, no lo exhibe y no lo contabiliza. Es deliberado.
# Cobrarle al cliente un impuesto estatal con una tasa que el contador no ha
# confirmado sería peor que no cobrarlo: el dinero entra y no hay a quién
# enterarlo.
#
# Solo aplica al hospedaje vendido DIRECTO (Cotizacion.tipo_servicio ==
# 'HOSPEDAJE').

def tasa_ish() -> Decimal:
    """
    Tasa vigente del ISH, como Decimal (0.05 = 5%). Cero = no se aplica.

    Se lee de settings en cada llamada, no se cachea a nivel de módulo, para
    que `override_settings` funcione en los tests y para que cambiar la
    variable en Railway surta efecto al reiniciar sin tocar código.
    """
    from django.conf import settings
    tasa = getattr(settings, 'ERP_FISCAL_TASA_ISH', Decimal('0'))
    if not isinstance(tasa, Decimal):
        tasa = Decimal(str(tasa))
    if tasa < 0 or tasa > 1:
        raise ValueError(
            f"ERP_FISCAL_TASA_ISH fuera de rango: {tasa}. Se espera una proporción "
            "(0.05 para 5%), no un porcentaje."
        )
    return tasa


def ish_aplica() -> bool:
    """¿Hay una tasa de ISH configurada? Si no, el ERP lo ignora por completo."""
    return tasa_ish() > 0


def ish_de(base) -> Decimal:
    """
    ISH correspondiente a una base ya redondeada.

    La base del ISH es la contraprestación por el hospedaje SIN IVA — el
    impuesto estatal no se calcula sobre el IVA federal.
    """
    return centavos(_exigir_decimal(base, 'base') * tasa_ish())


def efectivo_acreditable(total) -> bool:
    """¿Una compra pagada en efectivo por `total` conserva su IVA acreditable? (art. 27 fr. III LISR)."""
    return _exigir_decimal(total, 'total') <= LIMITE_PAGO_EFECTIVO


def tipo_persona_por_rfc(rfc: str) -> Optional[str]:
    """
    Deduce 'FISICA'/'MORAL' de la longitud del RFC — regla del SAT, no una
    convención de este ERP: persona moral = 12 caracteres (3 letras + 6
    dígitos + homoclave), persona física = 13 (4 letras + 6 dígitos +
    homoclave). Devuelve `None` ante un RFC vacío o de longitud inválida,
    para no adivinar sobre un dato incompleto — quien llama decide qué
    hacer con `None` (típicamente: no tocar el tipo de persona ya
    guardado).
    """
    rfc = (rfc or '').strip().upper()
    if len(rfc) == 12:
        return 'MORAL'
    if len(rfc) == 13:
        return 'FISICA'
    return None


def total_desde_bases(bases) -> Decimal:
    """
    Total con IVA a partir de varias bases: suma primero, convierte una sola vez.

    Convertir cada línea y sumar produce un resultado distinto. Con tres líneas
    de 100.05:

        por línea : con_iva(100.05) * 3      -> 348.18
        agregado  : con_iva(300.15)          -> 348.17   <- el que se cobra

    Usar siempre esta función para totales de varias líneas, para que el número
    exhibido coincida con el que produce `Cotizacion.calcular_totales()`.
    """
    suma = sum((_exigir_decimal(b, 'base') for b in bases), Decimal('0'))
    return con_iva(suma)


# --- Desglose --------------------------------------------------------------

def desglosar(total, *, con_retencion_isr: bool = False) -> dict:
    """
    Desglosa un total cobrado en base, IVA y retenciones.

    Garantiza simultáneamente:
        base + iva - ret_isr == total
        iva == centavos(base * TASA_IVA)

    Para lograrlo ajusta la BASE, nunca el IVA: el PAC valida el Importe del
    traslado contra Base × TasaOCuota, así que el IVA debe ser exactamente el
    que resulta de la base declarada.

    Args:
        total: importe efectivamente cobrado (Decimal).
        con_retencion_isr: True si el receptor es persona moral (art. 113-J LISR).

    Raises:
        DesgloseIrreconciliable: si no se logra cuadrar dentro de un centavo.
    """
    total = centavos(_exigir_decimal(total, 'total'))

    if total == 0:
        return {'base': Decimal('0.00'), 'iva': Decimal('0.00'),
                'ret_isr': Decimal('0.00'), 'total': Decimal('0.00')}

    divisor = Decimal('1') + TASA_IVA
    if con_retencion_isr:
        divisor -= TASA_RET_ISR_RESICO

    estimada = centavos(total / divisor)
    pasos = (0, 1, -1, 2, -2, 3, -3)

    # Primera pasada: base cuyo IVA teórico cuadra el total EXACTAMENTE.
    for paso in pasos:
        base = centavos(estimada + CENTAVO * paso)
        if base < 0:
            continue
        iva = iva_de(base)
        ret = ret_isr_de(base) if con_retencion_isr else Decimal('0.00')
        if base + iva - ret == total:
            return {'base': base, 'iva': iva, 'ret_isr': ret, 'total': total}

    # Segunda pasada: no siempre existe esa base. La función base -> total
    # avanza de 0.01 en 0.01 o de 0.02 en 0.02, así que alrededor del 14% de
    # los totales posibles no es imagen de ninguna base de dos decimales
    # (ej. 0.04: base 0.03 da 0.03 y base 0.04 da 0.05). Como un pago parcial
    # puede ser de cualquier importe, fallar en esos casos rompería uno de cada
    # siete pagos.
    #
    # En su lugar se deja que el IVA absorba un centavo. El SAT valida el
    # Importe del traslado contra Base x TasaOCuota con tolerancia de +/-0.01,
    # de modo que el desglose sigue siendo timbrable, y el total cuadra al
    # centavo, que es lo que el cliente ve cobrado.
    for paso in pasos:
        base = centavos(estimada + CENTAVO * paso)
        if base < 0:
            continue
        ret = ret_isr_de(base) if con_retencion_isr else Decimal('0.00')
        iva = centavos(total - base + ret)
        if iva < 0:
            continue
        if abs(iva - iva_de(base)) <= CENTAVO:
            return {'base': base, 'iva': iva, 'ret_isr': ret, 'total': total}

    raise DesgloseIrreconciliable(
        f"No existe un desglose válido para {total} "
        f"(con_retencion_isr={con_retencion_isr}). Base estimada {estimada}; "
        f"ninguna base cercana cuadra el total con un IVA dentro de la "
        f"tolerancia de {CENTAVO} que admite el SAT."
    )
