"""Catálogo público por servicio, armado en vivo desde los productos del ERP (Issue #563).

`armar_catalogo(servicio)` es la única fuente de lo que el cliente ve en
`/catalogo/eventos/` y `/catalogo/pasadia/` y en su PDF: devuelve
diccionarios con datos públicos (nombre, descripción corta, precio con IVA,
unidad, foto), nunca el `Producto` completo, para que ninguna plantilla pueda
llegar a costos, márgenes o notas internas.

Qué entra es lo mismo que ofrece el cotizador para ese servicio: la casilla
«Mostrar en cotizador web» y «Disponible para Evento/Pasadía», sin las líneas
base (`rol_cotizador`), que van en su propio paso. Un producto visible sin
precio no se exhibe (un precio de $0.00 confundiría al cliente) y deja un
pendiente a Dirección para capturarlo.
"""
from decimal import Decimal

from django.utils import timezone

from core_erp import impuestos
from core_erp.horarios import formato_hora_ampm
from core_erp.imagenes import posicion, url_variante

from .models import ImagenLanding, Producto
from .reglas_eventos import (
    DESCRIPCION_NIVEL_PASADIA,
    MAX_PERSONAS_EVENTO,
    MAX_PERSONAS_PASADIA,
    MIN_PERSONAS_EVENTO,
    MIN_PERSONAS_PAQUETE_EVENTO,
)
from .services_extras import FILTRO_SERVICIO

# Horarios y horas base viven con el cotizador; el catálogo los repite tal cual.
from .views_cotizador import HORA_FIN_PASADIA, HORA_INICIO_PASADIA, HORAS_BASE_EVENTO

# slug de la URL → clave de `Cotizacion.tipo_servicio`. Hospedaje no tiene
# catálogo: se retira del negocio (decisión del propietario, 21/12/2026).
SERVICIOS = {'eventos': 'EVENTO', 'pasadia': 'PASADIA'}
NOMBRES = {'EVENTO': 'Eventos', 'PASADIA': 'Pasadía'}

# Mismo orden de categorías que el cotizador (`api_productos_cotizador`).
ORDEN_GRUPOS = ['MOBILIARIO', 'ALIMENTOS', 'BEBIDAS', 'SERVICIOS', 'EXTRAS', 'OTRO']
NOMBRE_GRUPO = {
    'MOBILIARIO': 'Mobiliario', 'ALIMENTOS': 'Alimentos', 'BEBIDAS': 'Bebidas',
    'SERVICIOS': 'Servicios', 'EXTRAS': 'Extras', 'OTRO': 'Otros',
    # Categorías obsoletas mientras el propietario recategoriza.
    'ENTRETENIMIENTO': 'Entretenimiento', 'COMIDA': 'Alimentos y bebidas',
    'DECORACION': 'Decoración', 'INFANTIL': 'Infantil',
}
INTRO_GRUPO = {
    'MOBILIARIO': 'Elige el estilo de tus mesas.',
    'ALIMENTOS': 'Para que nadie se quede con hambre.',
    'BEBIDAS': 'Arma tu barra.',
    'SERVICIOS': 'Personal para que tú solo disfrutes.',
    'EXTRAS': 'Los detalles que completan el día.',
}

# Aforo incluido en la tarifa de Pasadía (mismo valor que `_lineas_cotizador`).
PERSONAS_INCLUIDAS_PASADIA = 20

ANCHO_FOTO_TARJETA = 800
ANCHO_FOTO_HERO = 1920


def precio_publico(producto):
    """Precio unitario que ve el cliente: con IVA incluido, a centavos.

    El mismo cálculo que exhibe el cotizador por producto
    (`con_iva(sugerencia_precio())`), para que catálogo y cotizador nunca
    muestren importes distintos del mismo producto.
    """
    return impuestos.con_iva(Decimal(str(producto.sugerencia_precio())))


def unidad(producto, servicio):
    """Cómo se cobra: por bloque de personas, por persona o una vez."""
    if producto.cantidad_por_persona:
        texto = f'por cada {producto.factor_personas} personas' if producto.factor_personas > 1 else 'por persona'
        return f'{texto} (mínimo {producto.minimo_personas})' if producto.minimo_personas else texto
    return 'por día' if servicio == 'PASADIA' else 'por evento'


def unidad_de_cobro(producto):
    """La unidad con la que se captura su precio y su costo, sea extra, renta o cargo automático."""
    roles = {'HORA_EXTRA': 'por hora', 'PERSONA_EXTRA_PASADIA': 'por persona'}
    solo_pasadia = producto.cotizador_pasadia and not producto.cotizador_evento
    return roles.get(producto.rol_cotizador) or unidad(
        producto, 'PASADIA' if solo_pasadia or producto.rol_cotizador.startswith('BASE_PASADIA') else 'EVENTO')


def _foto(foto, producto, ancho=ANCHO_FOTO_TARJETA):
    if not producto.imagen_promocional:
        return ''
    return foto(producto, ancho, 'imagen_promocional')


def _avisar_sin_precio(producto, servicio):
    # Import local: comunicacion importa comercial al cargar.
    from comunicacion.services_pendientes import registrar_pendiente
    registrar_pendiente(
        titulo=f'Producto visible en el catálogo sin precio: {producto.nombre}'[:200],
        rol='DIRECCION', tipo='ALERTA', severidad='NORMAL',
        detalle=(f'Está marcado para el cotizador web ({NOMBRES[servicio]}) pero su precio es $0.00, '
                 'así que no se muestra en el catálogo.\nCaptura su precio en Comercial → Productos.'),
        objeto=producto, clave_idempotencia=f'catalogo_sin_precio:{producto.pk}',
    )


class _Armado:
    def __init__(self, servicio, avisar, foto):
        self.servicio = servicio
        self.avisar = avisar
        self.foto = foto
        self.omitidos = []

    def tarjeta(self, producto):
        """Datos públicos de un producto, o None si no tiene precio."""
        precio = precio_publico(producto)
        if precio <= 0:
            self.omitidos.append({'nombre': producto.nombre, 'motivo': 'Sin precio capturado'})
            if self.avisar:
                _avisar_sin_precio(producto, self.servicio)
            return None
        return {
            'id': producto.pk,
            'nombre': producto.nombre,
            'descripcion': producto.descripcion_corta,
            'detalle': producto.descripcion.strip(),
            'precio': precio,
            'unidad': unidad(producto, self.servicio),
            'foto': _foto(self.foto, producto),
            'foto_pos': posicion(producto),
        }

    def por_rol(self, rol):
        producto = Producto.objects.filter(rol_cotizador=rol).order_by('orden_cotizador', 'id').first()
        if producto is None:
            self.omitidos.append({'nombre': rol, 'motivo': 'No hay producto con ese rol en el cotizador'})
            return None
        return self.tarjeta(producto)

    def grupos(self):
        productos = (Producto.objects
                     .filter(visible_cotizador=True, rol_cotizador='', **{FILTRO_SERVICIO[self.servicio]: True})
                     .exclude(es_paquete=True)
                     .order_by('orden_cotizador', 'nombre'))
        grupos = {}
        for producto in productos:
            tarjeta = self.tarjeta(producto)
            if tarjeta is None:
                continue
            clave = producto.grupo_cotizador or 'OTRO'
            grupos.setdefault(clave, []).append(tarjeta)
        orden = sorted(grupos, key=lambda c: ORDEN_GRUPOS.index(c) if c in ORDEN_GRUPOS else len(ORDEN_GRUPOS))
        return [{
            'clave': clave.lower(),
            'nombre': NOMBRE_GRUPO.get(clave, clave.title()),
            'intro': INTRO_GRUPO.get(clave, ''),
            # La foto del paso: la del primer producto del grupo que tenga una.
            **next(({'foto': t['foto'], 'foto_pos': t['foto_pos']} for t in grupos[clave] if t['foto']),
                   {'foto': '', 'foto_pos': ''}),
            'productos': grupos[clave],
        } for clave in orden]

    def paquetes(self):
        """Paquetes de Evento: precio por bloque y lo que se cobra una vez aparte."""
        resultado = []
        paquetes = Producto.objects.filter(
            es_paquete=True, visible_cotizador=True, cotizador_evento=True,
        ).order_by('orden_cotizador', 'nombre')
        for paquete in paquetes:
            tarjeta = self.tarjeta(paquete)
            if tarjeta is None:
                continue
            fijos = paquete.productos_incluidos.filter(fijo_por_evento=True).select_related('producto_hijo')
            tarjeta['aparte'] = [
                {'nombre': pc.producto_hijo.nombre, 'precio': precio_publico(pc.producto_hijo) * pc.cantidad}
                for pc in fijos.order_by('id')
            ]
            resultado.append(tarjeta)
        return resultado


def _hero(servicio, foto):
    imagen = (ImagenLanding.objects.filter(seccion=servicio, activo=True)
              .order_by('orden', 'id').first())
    if not imagen:
        return {'url': '', 'alt': '', 'posicion': 'center'}
    return {
        'url': foto(imagen, ANCHO_FOTO_HERO, 'imagen'),
        'alt': imagen.alt_text,
        'posicion': posicion(imagen),
    }


def armar_catalogo(servicio, *, avisar=True, foto=url_variante):
    """Catálogo de `servicio` ('EVENTO' o 'PASADIA') como datos públicos.

    `pasos` sigue el diseño «Arma tu evento / tu día»: cada paso trae su
    `tipo` (base, niveles, paquetes, opciones) y lo que muestra.
    `omitidos` solo lo lee la vista previa del admin: qué no salió y por qué.
    `avisar=False` no abre pendientes (pruebas, vista previa repetida).
    `foto(obj, ancho, campo)` decide cómo se refiere cada imagen: URL pública
    para la página; el PDF pasa uno que la lee del storage.
    """
    if servicio not in FILTRO_SERVICIO:
        raise ValueError(f'Servicio sin catálogo: {servicio!r}')
    armado = _Armado(servicio, avisar, foto)
    pasos = []
    hero = _hero(servicio, foto)
    horario_pasadia = f'{formato_hora_ampm(HORA_INICIO_PASADIA)} a {formato_hora_ampm(HORA_FIN_PASADIA)}'

    if servicio == 'EVENTO':
        subtitulo = f'Bodas, XV años, cumpleaños y eventos sociales. De {MIN_PERSONAS_EVENTO} a {MAX_PERSONAS_EVENTO} personas.'
        base = armado.por_rol('BASE_EVENTO')
        if base:
            hora_extra = armado.por_rol('HORA_EXTRA')
            base['unidad'] = 'por evento'
            base['puntos'] = [f'{HORAS_BASE_EVENTO} horas de evento', f'De {MIN_PERSONAS_EVENTO} a {MAX_PERSONAS_EVENTO} personas']
            if hora_extra:
                base['adicional'] = {'nombre': 'Hora adicional', 'precio': hora_extra['precio'],
                                     'unidad': 'por hora'}
            if not base['foto']:
                base['foto'], base['foto_pos'] = hero['url'], hero['posicion']
            pasos.append({'tipo': 'base', 'titulo': 'La base',
                          'intro': 'Todo evento parte de la renta de la Quinta.', 'base': base})
        paquetes = armado.paquetes()
        if paquetes:
            pasos.append({'tipo': 'paquetes', 'titulo': 'Paquetes',
                          'intro': f'Todo listo en un solo precio, desde {MIN_PERSONAS_PAQUETE_EVENTO} personas y '
                                   f'de 10 en 10 hasta {MAX_PERSONAS_EVENTO}.',
                          'productos': paquetes})
    else:
        # formato_hora_ampm ya termina en «p.m.»: sin punto extra.
        subtitulo = (f'Un día completo en la Quinta, de {horario_pasadia} '
                     f'Hasta {MAX_PERSONAS_PASADIA} personas.')
        niveles = []
        for rol, clave, nombre in (('BASE_PASADIA_BASICO', 'BASICO', 'Básico'),
                                   ('BASE_PASADIA_PREMIUM', 'PREMIUM', 'Premium')):
            nivel = armado.por_rol(rol)
            if nivel:
                nivel.update(nivel=nombre, unidad='por día', destacado=clave == 'PREMIUM',
                             incluye=DESCRIPCION_NIVEL_PASADIA[clave])
                niveles.append(nivel)
        if niveles:
            persona_extra = armado.por_rol('PERSONA_EXTRA_PASADIA')
            pasos.append({
                'tipo': 'niveles', 'titulo': 'Elige tu nivel',
                'intro': f'Las dos opciones incluyen alberca y {PERSONAS_INCLUIDAS_PASADIA} personas.',
                'niveles': niveles,
                'persona_extra': persona_extra and {
                    'texto': (f'Persona adicional ({PERSONAS_INCLUIDAS_PASADIA + 1} a {MAX_PERSONAS_PASADIA}, '
                              'incluye su mobiliario)'),
                    'precio': persona_extra['precio'], 'unidad': 'por persona',
                },
            })

    for grupo in armado.grupos():
        pasos.append({'tipo': 'opciones', 'titulo': grupo['nombre'], 'intro': grupo['intro'],
                      'foto': grupo['foto'], 'foto_pos': grupo['foto_pos'], 'productos': grupo['productos'], 'clave': grupo['clave']})

    for numero, paso in enumerate(pasos, start=1):
        paso['numero'] = f'{numero:02d}'

    return {
        'servicio': servicio,
        'slug': next(s for s, v in SERVICIOS.items() if v == servicio),
        'nombre': NOMBRES[servicio],
        'subtitulo': subtitulo,
        'hero': hero,
        'pasos': pasos,
        'vigencia': timezone.localdate(),
        'omitidos': armado.omitidos,
    }
