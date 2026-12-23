"""Reglas de negocio de los contratos propios (Issue #318), en un solo sitio.

Decisiones del propietario del 2026-09-25. Las plantillas de
`contratos/propio/` solo muestran estos valores: si una regla cambia, se
cambia aquí y el contrato la refleja sin tocar el texto.
"""
from decimal import Decimal

from core_erp.impuestos import centavos

# Versión del modelo de contrato. Súbela cada vez que cambie el texto: queda
# impresa en el contrato para saber qué redacción firmó cada cliente.
VERSION_MODELO = '1.1'

# Depósito en garantía. Pasadía no lleva: con un precio de $2,000 a $3,000
# el depósito le mete fricción a la venta y los daños se cobran con el
# Reglamento.
PORCENTAJE_DEPOSITO_EVENTO = Decimal('0.10')
DIAS_DEVOLUCION_DEPOSITO = 7  # naturales

# Registro previo de proveedores externos, en días naturales.
DIAS_REGISTRO_PROVEEDORES = 7

# Personas no declaradas: tarifa de persona extra más este recargo.
RECARGO_PERSONA_NO_DECLARADA = 50  # %

# Pasadía con mal clima: una reprogramación sin costo dentro de este plazo.
DIAS_REPROGRAMACION_CLIMA = 60

# Tabla de cancelación de la Política de Cancelación y Reembolso vigente (§2).
# Si la Política cambia, estas filas cambian con ella: el contrato no puede
# prometer algo distinto. Hospedaje se retiró (Issue #567) y ya no tiene tabla.
TABLA_CANCELACION = [
    ('Más de 60 días naturales antes', '10%', '90%'),
    ('De 31 a 60 días naturales antes', '25%', '75%'),
    ('De 16 a 30 días naturales antes', '50%', '50%'),
    ('15 días naturales o menos', '100%', '0%'),
    ('Caso fortuito o fuerza mayor documentado', '0%', '100%'),
]


def deposito_sugerido(cotizacion):
    """Depósito en garantía que corresponde según el tipo de servicio."""
    if cotizacion.tipo_servicio == 'EVENTO':
        return centavos((cotizacion.precio_final or Decimal('0')) * PORCENTAJE_DEPOSITO_EVENTO)
    return Decimal('0.00')


# Días naturales mínimos de cada fila de TABLA_CANCELACION (misma posición); la
# última fila (caso fortuito) no es un tramo de fechas. Solo los umbrales viven
# aquí: los porcentajes se leen de la tabla, nunca se repiten.
_DESDE_DIAS = (61, 31, 16, 0)


def _porcentaje(texto):
    return Decimal(texto.rstrip('%'))


def condicion_cancelacion(dias, fuerza_mayor=False):
    """Fila aplicable de `TABLA_CANCELACION` → (tramo, % de penalización, % de reembolso).

    `dias` son los días naturales entre la solicitud y la fecha del evento. La
    penalización se calcula sobre el valor total del servicio (Política §2).
    """
    if fuerza_mayor:
        fila = TABLA_CANCELACION[-1]
    else:
        fila = next(f for f, desde in zip(TABLA_CANCELACION, _DESDE_DIAS) if dias >= desde)
    return fila[0], _porcentaje(fila[1]), _porcentaje(fila[2])
