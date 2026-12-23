"""Reglas de negocio del cotizador de Eventos, en un solo sitio.

Las comparte el backend y el JS de `cotizador/index.html`: si el aforo máximo
viviera duplicado en los dos lados, el frontend podría ofrecer una
combinación que el servidor luego rechaza.
"""

# Tope duro de aforo en Evento — la Quinta no opera eventos de más de 150
# personas, no hay ruta alterna ni excepción por autorización.
MAX_PERSONAS_EVENTO = 150

# Pasadía: 20 personas incluidas y hasta 10 adicionales con cargo, para un
# máximo inexcedible de 30 (Reglamento Interno v1.2, sección 4).
MAX_PERSONAS_PASADIA = 30

# Evento desde 10 personas: con la renta de la Quinta y lo que el cliente elija
# del catálogo abierto. Los paquetes son desde 50 y de ahí de 10 en 10 hasta
# MAX_PERSONAS_EVENTO (decisión del propietario, 2026-12-23).
MIN_PERSONAS_EVENTO = 10
MIN_PERSONAS_PAQUETE_EVENTO = 50

# Hospedaje: la comodidad y el espacio se garantizan hasta la capacidad base
# de cada habitación (`Producto.capacidad_base_hospedaje`, 4 en Ka'an y
# Otoch). Por encima se admiten personas extra con recargo
# (PERSONA_EXTRA_HOSPEDAJE), pero como máximo estas por habitación — 4 + 6 =
# 10 por habitación, decisión del propietario, 2026-09-23.
MAX_PERSONAS_EXTRA_POR_HABITACION = 6


# Qué incluye cada nivel de Pasadía, copy del propietario. Lo muestran el
# toggle Básico/Premium del cotizador y el catálogo público: un solo texto
# para que nunca digan cosas distintas.
DESCRIPCION_NIVEL_PASADIA = {
    'BASICO': ('Uso de las instalaciones y la alberca de 11:00 a.m. a 7:00 p.m., mesas y sillas para '
               '20 personas. De 21 a 30 personas se cobra un cargo por persona que incluye su mobiliario. '
               'No incluye quedarse a dormir.'),
    'PREMIUM': ('Todo lo de la Pasadía Básica más uso de día de una habitación, un brincolín y un '
                'carrito de bolis con 25 piezas de sabores surtidos. Horario de 11:00 a.m. a 7:00 p.m., '
                'mesas y sillas para 20 personas; de 21 a 30 personas se cobra un cargo por persona que '
                'incluye su mobiliario. No incluye quedarse a dormir.'),
}

# Roles de producto que ya no se venden (Issue #567 y Pasadía sin niveles).
ROLES_RETIRADOS = ('HABITACION_HOSPEDAJE', 'PERSONA_EXTRA_HOSPEDAJE', 'BASE_PASADIA')
