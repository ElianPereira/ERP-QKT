import math
import secrets
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import defusedxml.ElementTree as ET
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import F, Sum
from django.utils.timezone import now

from comercial.choices import ModoDescuento, PosicionLanding
from contabilidad.categorias_gasto import CATEGORIAS_GASTO
from core_erp import impuestos
from core_erp.imagenes import limpiar_subida, validar_imagen_publica
from core_erp.storages_qkt import storage_privado, storage_privado_con_respaldo
from facturacion.choices import RegimenFiscal, UsoCFDI


# ==========================================
# 0. CONFIGURACIÓN DEL SISTEMA
# ==========================================
def _costo_barra(default, etiqueta, ayuda):
    return models.DecimalField(max_digits=10, decimal_places=2, default=Decimal(default), verbose_name=etiqueta,
                               help_text=ayuda, validators=[MinValueValidator(Decimal('0'))])


class CostosBarra(models.Model):
    """Costos con los que `CalculadoraBarraService` cotiza la barra cuando la
    cotización no tiene elegido el insumo. Una sola fila; se abre desde «Barra»."""
    # default = el costo que usaba el código antes de que fuera editable.
    hielo = _costo_barra('90.00', 'Hielo (bolsa de 20 kg)', 'Por bolsa de 20 kg.')
    refresco = _costo_barra('22.00', 'Refresco y mezcladores (litro)', 'Por LITRO, no por botella.')
    agua = _costo_barra('10.00', 'Agua (litro)', 'Por LITRO, no por garrafón.')
    cerveza = _costo_barra('42.00', 'Cerveza (caguama)', 'Por caguama.')
    alcohol_nacional = _costo_barra('380.00', 'Licor nacional (botella)', 'Por botella.')
    alcohol_premium = _costo_barra('1150.00', 'Licor premium (botella)', 'Por botella.')
    ginebra = _costo_barra('550.00', 'Ginebra (botella)', 'Por botella; se usa en Mixología.')
    insumos_cocteleria = _costo_barra('15.00', 'Coctelería básica (insumos por trago)', 'Fruta, jarabes, etc. Por trago.')
    insumos_mixologia = _costo_barra('28.00', 'Mixología (insumos por trago)', 'Fruta, jarabes, etc. Por trago.')
    barman = _costo_barra('1200.00', 'Bartender (por evento)', 'Por persona, por evento.')
    auxiliar = _costo_barra('800.00', 'Auxiliar (por evento)', 'Por persona, por evento.')
    extra = _costo_barra('0.00', 'Costo extra (por evento)', 'Cargo fijo por evento que se suma a toda barra.')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Actualizado por')

    class Meta:
        verbose_name = 'Costos de la barra'
        verbose_name_plural = 'Costos'

    def __str__(self):
        return 'Costos de la barra'

    @classmethod
    def actual(cls):
        """La fila vigente; sin ella, los costos por defecto."""
        return cls.objects.order_by('pk').first() or cls()


# ==========================================
# 0.5 PROVEEDORES
# ==========================================
# Categorías de gasto de una Compra y de sus líneas (Gasto): el catálogo, su
# grupo y su cuenta viven en `contabilidad.categorias_gasto`.


class Proveedor(models.Model):
    nombre = models.CharField(max_length=200, unique=True, verbose_name="Nombre / Razón Social")
    rfc = models.CharField(max_length=13, blank=True, db_index=True, verbose_name="RFC",
                            help_text="Se usa para emparejar automáticamente las facturas (XML) de Compras con este proveedor.")
    contacto = models.CharField(max_length=200, blank=True, verbose_name="Persona de Contacto")
    telefono = models.CharField(max_length=20, blank=True, verbose_name='Teléfono')
    email = models.EmailField(blank=True)
    notas = models.TextField(blank=True, verbose_name="Notas",
                             help_text="Horarios, condiciones de pago, dirección, etc.")
    activo = models.BooleanField(default=True)
    categoria_gasto = models.CharField(
        max_length=20, choices=CATEGORIAS_GASTO, blank=True, verbose_name='Categoría de gasto',
        help_text="Las facturas nuevas de este proveedor entran con esta categoría. Se llena sola "
                  "la primera vez que clasificas una de sus compras.",
    )
    cuenta_gasto = models.ForeignKey(
        'contabilidad.CuentaContable', on_delete=models.PROTECT, null=True, blank=True,
        related_name='proveedores', verbose_name='Cuenta contable de gasto',
        limit_choices_to={'tipo__in': ('GASTO', 'COSTO'), 'permite_movimientos': True, 'activa': True},
        help_text="Opcional. Cuenta exacta para sus compras (ej. CFE → Energía eléctrica). "
                  "Sin ella, la cuenta sale de la categoría.",
    )
    descuenta_de_depositos = models.BooleanField(
        default=False, verbose_name='Cobra descontando de los depósitos',
        help_text="Openpay: no se le paga desde el banco, descuenta su comisión de cada depósito. "
                  "Su factura se registra contra «Comisiones Openpay por comprobar», nunca contra Bancos.",
    )
    cobra_de_la_cuenta = models.BooleanField(
        default=False, verbose_name='Cobra directo de la cuenta',
        help_text="Banco (BBVA): cobra sus comisiones directo de la cuenta y esos cargos ya se asientan "
                  "desde el estado de cuenta. Su CFDI mensual queda solo como comprobante: no genera póliza.",
    )

    kooxi_coordina = models.BooleanField(
        default=False, db_default=False, verbose_name='Kooxi le escribe',
        help_text='Al confirmarse una venta, Kooxi le hace el pedido por WhatsApp con la cantidad, la fecha y el costo '
                  'pactado. Si acepta, queda marcado solo; si pide más, no puede o no contesta, te avisa. Actívalo '
                  'cuando el proveedor ya sepa que le va a escribir un asistente.')
    CUANDO_SE_PAGA = [('DESPUES', 'Después del evento'), ('DIA', 'El día del evento')]
    cuando_se_paga = models.CharField(
        max_length=8, choices=CUANDO_SE_PAGA, default='DESPUES', db_default='DESPUES', verbose_name='Cuándo se le paga',
        help_text='Primero se le pide la factura, con fecha del mismo mes del pago. El día del evento: Kooxi se la pide '
                  'desde 3 días antes. Después: 2 días después, o el día 1 si el mes está por cerrar.')

    def clean(self):
        super().clean()
        if self.kooxi_coordina:
            from comunicacion.services import normalizar_telefono_wa
            if not normalizar_telefono_wa(self.telefono):
                raise ValidationError({'telefono': 'Para que Kooxi le escriba, captura su WhatsApp a 10 dígitos.'})

    @property
    def no_se_paga_desde_banco(self):
        """Sus facturas nunca salen de Bancos como un pago aparte."""
        return self.descuenta_de_depositos or self.cobra_de_la_cuenta

    def __str__(self): return self.nombre
    class Meta:
        verbose_name = "Proveedor"
        verbose_name_plural = "Proveedores"
        ordering = ['nombre']


# ==========================================
# 1. INSUMOS
# ==========================================
class Insumo(models.Model):
    TIPOS = [
        ('CONSUMIBLE', 'Consumible (Hielo, Comida, Desechables)'),
        ('MOBILIARIO', 'Mobiliario (Se renta: Sillas, Mesas)'),
        ('SERVICIO', 'Personal (Bartender, Staff, Seguridad)')
    ]
    nombre = models.CharField(max_length=200)
    unidad_medida = models.CharField(max_length=50)
    costo_unitario = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Costo de Compra")
    factor_rendimiento = models.DecimalField(max_digits=10, decimal_places=2, default=1.00, verbose_name="Rendimiento (Divisor)")
    cantidad_stock = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    stock_minimo = models.DecimalField(max_digits=10, decimal_places=2, default=0.00,
                                        verbose_name="Stock Mínimo",
                                        help_text="Alerta cuando el stock baje de este nivel")
    categoria = models.CharField(max_length=20, choices=TIPOS, default='CONSUMIBLE', verbose_name='Categoría')
    crear_como_subproducto = models.BooleanField(default=False, verbose_name="¿Crear también como Subproducto?")

    # CAMPO LEGACY — se eliminará después de migrar datos
    proveedor_legacy = models.CharField(max_length=200, blank=True, verbose_name="Proveedor (texto antiguo)",
                                         editable=False)

    # FK a Proveedor
    proveedor = models.ForeignKey(Proveedor, on_delete=models.SET_NULL, null=True, blank=True,
                                   verbose_name="Proveedor",
                                   help_text="Selecciona el proveedor de este insumo")

    presentacion = models.CharField(max_length=100, blank=True, verbose_name="Presentación",
                                     help_text="Ej: 940ml, Botella 750ml, Bolsa 20kg, Garrafón 20L")

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.crear_como_subproducto:
            sub_prod, _ = SubProducto.objects.get_or_create(nombre=self.nombre)
            RecetaSubProducto.objects.get_or_create(subproducto=sub_prod, insumo=self, defaults={'cantidad': 1})

    @property
    def stock_bajo(self):
        """Retorna True si el stock está por debajo del mínimo."""
        return self.cantidad_stock < self.stock_minimo

    def __str__(self):
        partes = [self.nombre]
        if self.presentacion:
            partes.append(f"({self.presentacion})")
        partes.append(f"- ${self.costo_unitario}")
        if self.proveedor:
            partes.append(f"[{self.proveedor.nombre}]")
        return " ".join(partes)


# ==========================================
# 1.2 MOVIMIENTOS DE INVENTARIO (NUEVO)
# ==========================================
class MovimientoInventario(models.Model):
    """
    Registro de entradas y salidas de inventario.
    Cada movimiento actualiza automáticamente el stock del insumo.
    Los registros NO se eliminan (auditoría).
    """
    TIPOS_MOVIMIENTO = [
        ('ENTRADA', 'Entrada (Compra / Recepción)'),
        ('SALIDA', 'Salida (Evento / Consumo)'),
        ('AJUSTE_POS', 'Ajuste Positivo (Inventario Físico)'),
        ('AJUSTE_NEG', 'Ajuste Negativo (Merma / Daño)'),
        ('DEVOLUCION', 'Devolución a Proveedor'),
    ]

    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT, related_name='movimientos',
                                verbose_name="Insumo")
    tipo = models.CharField(max_length=20, choices=TIPOS_MOVIMIENTO, verbose_name="Tipo de Movimiento")
    cantidad = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Cantidad",
                                    help_text="Siempre positiva. El tipo determina si suma o resta.")

    # Referencias opcionales
    compra = models.ForeignKey('Compra', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='movimientos_inventario',
                                verbose_name="Compra Relacionada")
    cotizacion = models.ForeignKey('Cotizacion', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='movimientos_inventario',
                                    verbose_name="Evento Relacionado")

    # Auditoría
    nota = models.CharField(max_length=255, blank=True, verbose_name="Nota / Motivo")
    stock_anterior = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Stock Anterior")
    stock_posterior = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Stock Posterior")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    verbose_name="Registrado por")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')

    class Meta:
        verbose_name = "Inventario"
        verbose_name_plural = "Inventarios"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['insumo', '-created_at']),
            models.Index(fields=['tipo', '-created_at']),
        ]

    def clean(self):
        """Valida que la cantidad sea positiva y que haya stock suficiente para salidas."""
        if self.cantidad <= 0:
            raise ValidationError({'cantidad': 'La cantidad debe ser mayor a cero.'})

        if self.tipo in ('SALIDA', 'AJUSTE_NEG', 'DEVOLUCION'):
            if self.cantidad > self.insumo.cantidad_stock:
                raise ValidationError({
                    'cantidad': f'Stock insuficiente. Disponible: {self.insumo.cantidad_stock} {self.insumo.unidad_medida}'
                })

    def save(self, *args, **kwargs):
        """Guarda el movimiento y actualiza el stock del insumo atómicamente."""
        with transaction.atomic():
            # Lock el insumo para evitar actualizaciones concurrentes
            insumo = Insumo.objects.select_for_update().get(pk=self.insumo_id)
            self.stock_anterior = insumo.cantidad_stock
            self.stock_posterior = insumo.cantidad_stock  # Placeholder; se recalcula abajo

            # Validar cantidad y stock suficiente
            self.clean()

            # Update atómico con F() expression
            if self.tipo in ('ENTRADA', 'AJUSTE_POS'):
                Insumo.objects.filter(pk=self.insumo_id).update(
                    cantidad_stock=F('cantidad_stock') + self.cantidad
                )
            elif self.tipo in ('SALIDA', 'AJUSTE_NEG', 'DEVOLUCION'):
                Insumo.objects.filter(pk=self.insumo_id).update(
                    cantidad_stock=F('cantidad_stock') - self.cantidad
                )

            # Leer valor real post-update
            insumo.refresh_from_db()
            self.insumo = insumo
            self.stock_posterior = insumo.cantidad_stock
            super().save(*args, **kwargs)

    def __str__(self):
        signo = '+' if self.tipo in ('ENTRADA', 'AJUSTE_POS') else '-'
        return f"{signo}{self.cantidad} {self.insumo.nombre} ({self.get_tipo_display()})"


# ==========================================
# 1.5 PLANTILLA DE BARRA
# ==========================================
class PlantillaBarra(models.Model):
    CATEGORIAS_BARRA = [
        ('CERVEZA', 'Cerveza'),
        ('TEQUILA_NAC', 'Tequila Nacional'),
        ('WHISKY_NAC', 'Whisky Nacional'),
        ('RON_NAC', 'Ron Nacional'),
        ('VODKA_NAC', 'Vodka Nacional'),
        ('TEQUILA_PREM', 'Tequila Premium'),
        ('WHISKY_PREM', 'Whisky Premium'),
        ('GIN_PREM', 'Ginebra / Ron Premium'),
        ('REFRESCO_COLA', 'Refresco de Cola'),
        ('REFRESCO_TORONJA', 'Refresco de Toronja'),
        ('AGUA_MINERAL', 'Agua Mineral'),
        ('AGUA_NATURAL', 'Agua Natural'),
        ('HIELO', 'Hielo'),
        ('LIMON', 'Limón'),
        ('HIERBABUENA', 'Hierbabuena'),
        ('JARABE', 'Jarabe Natural'),
        ('FRUTOS_ROJOS', 'Frutos Rojos'),
        ('CAFE', 'Café Espresso'),
        ('SERVILLETAS', 'Servilletas / Popotes'),
    ]

    GRUPOS = [
        ('ALCOHOL_NACIONAL', 'Licores Nacionales'),
        ('ALCOHOL_PREMIUM', 'Licores Premium'),
        ('CERVEZA', 'Cerveza'),
        ('MEZCLADOR', 'Bebidas y Mezcladores'),
        ('HIELO', 'Hielo'),
        ('COCTELERIA', 'Frutas y Verduras'),
        ('CONSUMIBLE', 'Abarrotes y Consumibles'),
    ]

    categoria = models.CharField(max_length=30, choices=CATEGORIAS_BARRA, verbose_name="Concepto de Barra")
    grupo = models.CharField(max_length=30, choices=GRUPOS, verbose_name="Grupo en Lista de Compras",
                             help_text="Sección donde aparece en la lista de compras")
    insumo = models.ForeignKey(Insumo, on_delete=models.CASCADE, verbose_name="Insumo del Catálogo",
                               help_text="Selecciona el insumo real del catálogo")
    proporcion = models.DecimalField(max_digits=4, decimal_places=2, default=1.00,
                                      verbose_name="Proporción",
                                      help_text="Ej: 0.40 = 40% del total de su grupo de alcohol")
    activo = models.BooleanField(default=True)
    orden = models.PositiveIntegerField(default=0, help_text="Orden de aparición en la lista")

    class Meta:
        verbose_name = "Plantilla de Barra"
        verbose_name_plural = "Barra"
        ordering = ['grupo', 'orden', 'categoria']
        unique_together = ['categoria', 'insumo']

    def __str__(self):
        return f"{self.get_categoria_display()} → {self.insumo.nombre} ({self.proporcion*100:.0f}%)"


# ==========================================
# 2. SUBPRODUCTOS & PRODUCTOS
# ==========================================
class SubProducto(models.Model):
    nombre = models.CharField(max_length=200)
    descripcion = models.TextField(blank=True, verbose_name='Descripción')
    def costo_insumos(self): return sum(r.subtotal_costo() for r in self.receta.all())
    def __str__(self): return self.nombre

    class Meta:
        verbose_name = 'Subproducto'
        verbose_name_plural = 'Subproductos'

class RecetaSubProducto(models.Model):
    subproducto = models.ForeignKey(SubProducto, related_name='receta', on_delete=models.CASCADE)
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=10, decimal_places=4)
    def subtotal_costo(self): return self.insumo.costo_unitario * self.cantidad
    def __str__(self): return f"{self.subproducto.nombre} <- {self.insumo.nombre}"


class ImagenPublicaMixin(models.Model):
    """Imagen que se sirve al público: se guarda sin metadatos y con versiones WebP ligeras
    (`core_erp/imagenes.py`, Issue #563). `CAMPO_IMAGEN_PUBLICA` nombra el campo."""
    CAMPO_IMAGEN_PUBLICA = 'imagen'
    variantes = models.JSONField(default=dict, blank=True, editable=False, verbose_name='Versiones ligeras')
    enfoque = models.CharField(
        max_length=20, blank=True, default='', editable=False, verbose_name='Enfoque automático',
        help_text='Zona con más detalle de la foto («x% y%»); cada recorte se centra ahí.',
    )

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        campo = self.CAMPO_IMAGEN_PUBLICA
        nueva = limpiar_subida(self, campo)
        viejas = list((self.variantes or {}).values())
        if nueva or not getattr(self, campo):
            self.variantes = {}
            self.enfoque = ''
        super().save(*args, **kwargs)
        if nueva:
            from comercial.services_imagenes import programar_variantes
            programar_variantes(self, campo, viejas)


class Producto(ImagenPublicaMixin, models.Model):
    CAMPO_IMAGEN_PUBLICA = 'imagen_promocional'
    ROL_COTIZADOR_CHOICES = [
        ('BASE_EVENTO', 'Base — Evento (se agrega solo)'),
        ('BASE_PASADIA', 'Base — Pasadía (obsoleto, ver Básico/Premium)'),
        ('BASE_PASADIA_BASICO', 'Base — Pasadía Básico (toggle, elegido por default)'),
        ('BASE_PASADIA_PREMIUM', 'Base — Pasadía Premium (toggle)'),
        ('HORA_EXTRA', 'Hora extra de arrendamiento'),
        ('HABITACION_HOSPEDAJE', 'Habitación de Hospedaje (selección múltiple)'),
        ('PERSONA_EXTRA_HOSPEDAJE', 'Persona extra en Hospedaje (recargo por noche)'),
        ('PERSONA_EXTRA_PASADIA', 'Persona extra en Pasadía (aforo ampliado 21-30, incluye mobiliario; NO aplica si el cliente eligió Premium)'),
    ]

    # Qué parte de la barra surte este producto → casilla equivalente de
    # `Cotizacion`. De aquí salen la lista de compras y la Hoja de operación.
    COMPONENTES_BARRA = {
        'REFRESCOS': 'incluye_refrescos',
        'CERVEZA': 'incluye_cerveza',
        'LICOR_NACIONAL': 'incluye_licor_nacional',
        'LICOR_PREMIUM': 'incluye_licor_premium',
        'COCTELERIA': 'incluye_cocteleria_basica',
        'MIXOLOGIA': 'incluye_cocteleria_premium',
    }
    LICORES_BASE = ('LICOR_NACIONAL', 'LICOR_PREMIUM')
    COMPONENTE_BARRA_CHOICES = [
        ('REFRESCOS', 'Refrescos y mezcladores'),
        ('CERVEZA', 'Cerveza'),
        ('LICOR_NACIONAL', 'Licores nacionales'),
        ('LICOR_PREMIUM', 'Licores premium'),
        ('COCTELERIA', 'Coctelería clásica'),
        ('MIXOLOGIA', 'Mixología / coctelería de autor'),
    ]

    # Categorías reales del negocio (Issue #287): un extra de Evento/Pasadía/
    # Hospedaje se agrupa así en el cotizador público, sea cual sea el
    # servicio — `api_productos_cotizador` las usa tal cual, sin distinguir
    # servicio. Las últimas cuatro quedan solo por compatibilidad con
    # productos ya categorizados antes de este cambio: un producto nuevo no
    # debería usarlas. Recategorizar lo existente es trabajo de captura del
    # propietario (ver Memoria), no algo que el código pueda inferir solo.
    GRUPO_COTIZADOR_CHOICES = [
        ('PAQUETE', 'Paquetes'),
        ('MOBILIARIO', 'Mobiliario'),
        ('ALIMENTOS', 'Alimentos'),
        ('BEBIDAS', 'Bebidas'),
        ('SERVICIOS', 'Servicios'),
        ('EXTRAS', 'Extras'),
        ('OTRO', 'Otros'),
        ('ENTRETENIMIENTO', 'Entretenimiento (obsoleto, recategorizar)'),
        ('COMIDA', 'Alimentos y Bebidas (obsoleto, recategorizar en Alimentos/Bebidas)'),
        ('DECORACION', 'Decoración (obsoleto, recategorizar en Extras)'),
        ('INFANTIL', 'Infantil (obsoleto, recategorizar en Extras)'),
    ]

    nombre = models.CharField(max_length=200)
    descripcion = models.TextField(blank=True, verbose_name='Descripción')
    margen_ganancia = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.30'))
    precio_venta_fijo = models.DecimalField(
        max_digits=12, decimal_places=6, null=True, blank=True,
        verbose_name="Precio de venta fijo",
        help_text="Si se define (>0), sobreescribe el cálculo costo×margen. Para rentas de precio fijo (mobiliario). "
        "Se guarda con 6 decimales (aunque el admin captura el precio con IVA a centavos) para que el round-trip "
        "con_iva(precio_venta_fijo) reproduzca exacto el importe capturado — ver core_erp/impuestos.py::sin_iva_preciso.",
    )
    imagen_promocional = models.ImageField(upload_to='productos/', blank=True, null=True,
                                           validators=[validar_imagen_publica])
    capacidad_base_hospedaje = models.PositiveIntegerField(
        default=4, verbose_name="Capacidad base (Hospedaje)",
        help_text=(
            "Huéspedes incluidos en el precio por noche de esta habitación antes "
            "de cobrar personas extra. Solo aplica si el rol es 'Habitación de "
            "Hospedaje'."
        ),
    )

    visible_cotizador = models.BooleanField(default=False, verbose_name="Mostrar en cotizador web")
    grupo_cotizador = models.CharField(
        max_length=20, blank=True, choices=GRUPO_COTIZADOR_CHOICES,
        verbose_name="Grupo en cotizador",
    )
    icono = models.CharField(max_length=10, blank=True, help_text="Emoji, ej: 🎧")
    descripcion_corta = models.CharField(
        max_length=120, blank=True, verbose_name="Descripción corta",
        help_text="Texto debajo del nombre en el cotizador",
    )
    orden_cotizador = models.PositiveIntegerField(default=0, verbose_name="Orden en cotizador")
    grupo_exclusion = models.CharField(
        max_length=30, blank=True, verbose_name="Grupo de exclusión",
        help_text="Productos con el mismo valor son mutuamente exclusivos. Ej: DJ",
    )
    cantidad_por_persona = models.BooleanField(
        default=False, verbose_name="Cantidad según personas",
        help_text="Si activo, cantidad = ceil(personas / factor)",
    )
    factor_personas = models.PositiveIntegerField(
        default=1, verbose_name="Factor divisor",
        help_text="Ej: 10 → una unidad cada 10 personas",
    )
    minimo_personas = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Se cobra mínimo por',
        help_text='Personas. Un grupo más chico paga como si fueran estas. Vacío: sin mínimo.',
    )
    cotizador_evento = models.BooleanField(default=False, verbose_name="Disponible para Evento")
    cotizador_pasadia = models.BooleanField(default=False, verbose_name="Disponible para Pasadía")
    cotizador_arrendamiento = models.BooleanField(default=False, verbose_name="Disponible para Arrendamiento de Mobiliario")
    cotizador_hospedaje = models.BooleanField(default=False, verbose_name="Disponible para Hospedaje")
    rol_cotizador = models.CharField(
        max_length=30, blank=True, choices=ROL_COTIZADOR_CHOICES, db_index=True,
        verbose_name="Rol en el cotizador",
        help_text=(
            "Producto que el cotizador agrega SOLO al elegir el servicio (el "
            "arrendamiento de la quinta), o que se elige en su propio paso "
            "dedicado en vez de la lista de extras (las habitaciones de "
            "Hospedaje, selección múltiple, cantidad = noches). No se ofrece "
            "como extra: si el cliente pudiera marcarlo ahí también, se "
            "cobraría dos veces. Vacío = extra normal."
        ),
    )

    es_paquete = models.BooleanField(
        default=False,
        verbose_name='¿Es un paquete?',
        help_text='Marca esto si este producto está compuesto por otros PRODUCTOS (no subproductos)',
    )

    requiere_licor = models.BooleanField(
        default=False,
        verbose_name="¿Requiere licor base en la cotización?",
        help_text="Si está activo, la cotización debe incluir 'Licores Nacionales' o 'Licores Premium'",
    )
    componente_barra = models.CharField(
        max_length=15, blank=True, choices=COMPONENTE_BARRA_CHOICES, verbose_name='Parte de la barra',
        help_text='Solo para bebidas: qué surte este producto. Con esto el sistema arma la lista de compras y la '
                  'Hoja de operación. Vacío en lo que no es barra.',
    )

    # Cuánto le cuesta a la Quinta (fase 2 del repaso, Issue #587). Reservado a Dirección.
    ORIGEN_CHOICES = [
        ('PROPIO', 'Es nuestro'),
        ('COMPRADO', 'Lo compramos'),
        ('SUBCONTRATADO', 'Un proveedor'),
    ]
    origen = models.CharField(
        max_length=15, blank=True, choices=ORIGEN_CHOICES, verbose_name='Quién lo pone',
        help_text='Es nuestro: ya lo tenemos y no se paga cada vez. Lo compramos: se surte para cada evento. '
                  'Un proveedor: se le paga por evento.',
    )
    proveedor = models.ForeignKey(
        Proveedor, on_delete=models.SET_NULL, null=True, blank=True, related_name='productos',
        verbose_name='Proveedor', help_text='A quién se le pide. Si no está en la lista, dalo de alta en Proveedores.',
    )
    costo_unidad = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Te cuesta',
        help_text='Lo que pagas en total por la misma unidad que cobras. Si cobras por cada 10 personas, escribe lo '
                  'que pagas por 10 personas. En algo nuestro puede ir vacío.',
    )
    costo_con_factura = models.BooleanField(
        default=False, verbose_name='Me dan factura',
        help_text='Marcado: lo que pagas ya trae IVA y ese IVA se recupera, así que no cuenta como costo.',
    )
    MINUTOS_ANTES = [(0, 'Al iniciar el evento'), (30, '30 minutos antes'), (60, '1 hora antes'), (120, '2 horas antes'),
                     (180, '3 horas antes'), (240, '4 horas antes'), (360, '6 horas antes')]
    minutos_antes = models.PositiveSmallIntegerField(
        choices=MINUTOS_ANTES, default=60, db_default=60, verbose_name='Debe estar listo',
        help_text='Hasta qué hora puede llegar el proveedor, contada desde que empieza el evento. Es la hora que se le pide.',
    )

    def cantidad_para(self, personas):
        """Unidades que se cobran para ese número de personas; 1 si el precio no depende de ellas."""
        if self.cantidad_por_persona and self.factor_personas > 0:
            personas = max(int(personas or 0), self.minimo_personas or 0)
            return max(1, math.ceil(personas / self.factor_personas))
        return 1

    def descripcion_para(self, personas):
        """Nombre del concepto; dice el mínimo cuando el grupo es más chico que lo que se cobra."""
        if not self.cantidad_por_persona:
            return self.nombre
        minimo = self.minimo_personas or 0
        return f'{self.nombre} ({personas} Pax{f", mínimo {minimo}" if int(personas or 0) < minimo else ""})'

    def calcular_costo(self):
        if self.es_paquete:
            # Lo fijo por evento se cobra aparte, no dentro del precio del paquete.
            return sum(pc.subtotal_costo() for pc in self.productos_incluidos.filter(fijo_por_evento=False))
        if self.costo_unidad is not None:
            return self._costo_unidad_neto()
        return sum(c.subtotal_costo() for c in self.componentes.all())

    def _costo_unidad_neto(self):
        return impuestos.sin_iva(self.costo_unidad) if self.costo_con_factura else self.costo_unidad

    def costo_real(self):
        """Lo que cuesta una unidad, sin IVA recuperable; `None` si falta capturarlo.

        `calcular_costo()` es la base del precio calculado y en un paquete suma
        los PRECIOS de lo que incluye; aquí un paquete suma sus costos."""
        if self.es_paquete:
            partes = [(pc.producto_hijo.costo_real(), pc.cantidad) for pc in
                      self.productos_incluidos.filter(fijo_por_evento=False).select_related('producto_hijo')
                      if pc.producto_hijo_id != self.pk]
            if not partes or any(costo is None for costo, _ in partes):
                return None
            return impuestos.centavos(sum((costo * cantidad for costo, cantidad in partes), Decimal('0.00')))
        if self.costo_unidad is not None:
            return self._costo_unidad_neto()
        receta = sum((c.subtotal_costo() for c in self.componentes.all()), Decimal('0.00')) if self.pk else 0
        if receta > 0:
            return impuestos.centavos(receta)
        return Decimal('0.00') if self.origen == 'PROPIO' else None

    def sugerencia_precio(self):
        """Base sin IVA: precio_venta_fijo (si > 0) o costo × (1 + margen).

        El precio fijo sale con sus 6 decimales, sin redondear: recortarlo a
        centavos antes de sumar el IVA cobraba $2,400.01 por un precio
        capturado de $2,400.00. Se redondea una sola vez, en el total
        (`impuestos.con_iva` / `Cotizacion.calcular_totales`). El calculado no
        viene de un precio con IVA, así que sí va a centavos (ROUND_HALF_UP)."""
        if self.precio_venta_fijo is not None and self.precio_venta_fijo > 0:
            return Decimal(self.precio_venta_fijo)
        return impuestos.centavos(Decimal(self.calcular_costo() * (1 + self.margen_ganancia)))

    def clean(self):
        super().clean()
        if self.pk and self.es_paquete and self.componentes.exists():
            raise ValidationError(
                "Un paquete no puede tener subproductos directamente. "
                "Usa 'Productos Incluidos' en la sección de paquetes."
            )
        # Un precio fijo por debajo del costo real (cuando lo hay) implica
        # margen negativo. Productos sin receta (costo=0) quedan exentos:
        # son justamente el caso que precio_venta_fijo existe para resolver.
        if self.pk and self.precio_venta_fijo is not None:
            costo_actual = self.costo_real()
            if costo_actual is None:
                # Sin todos los costos, un paquete se compara con los precios de lo que incluye.
                costo_actual = self.calcular_costo()
            if costo_actual > 0 and impuestos.centavos(self.precio_venta_fijo) < impuestos.centavos(costo_actual):
                raise ValidationError({
                    'precio_venta_fijo': (
                        f"El precio fijo (${impuestos.con_iva(self.precio_venta_fijo):,.2f} "
                        f"con IVA incluido, ${self.precio_venta_fijo:,.2f} base) es menor al "
                        f"costo calculado (${costo_actual:,.2f}, sin IVA). Estarías vendiendo "
                        f"con margen negativo. Corrige el precio o el costo antes de guardar."
                    )
                })

    def __str__(self): return self.nombre


# Proxies de `Producto` para el admin: reorganización puramente visual por
# línea de negocio (Memoria 2026-09-17, pedido del propietario) — mismo
# modelo, misma tabla, cero campo ni dato nuevo. Cada uno filtra el
# changelist en `admin_lineas_negocio.py`; el `Producto` "plano" se oculta
# del menú (settings.py).
class ProductoEventos(Producto):
    class Meta:
        proxy = True
        verbose_name = 'Eventos'
        verbose_name_plural = 'Eventos'


class ProductoPasadia(Producto):
    class Meta:
        proxy = True
        verbose_name = 'Pasadía'
        verbose_name_plural = 'Pasadía'


class ComponenteProducto(models.Model):
    producto = models.ForeignKey(Producto, related_name='componentes', on_delete=models.CASCADE)
    subproducto = models.ForeignKey(SubProducto, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=10, decimal_places=2)
    def subtotal_costo(self): return self.subproducto.costo_insumos() * self.cantidad


class ProductoComponente(models.Model):
    producto_padre = models.ForeignKey(
        Producto, on_delete=models.CASCADE,
        related_name='productos_incluidos',
        limit_choices_to={'es_paquete': True},
        verbose_name='Paquete',
    )
    producto_hijo = models.ForeignKey(
        Producto, on_delete=models.PROTECT,
        related_name='incluido_en_paquetes',
        verbose_name='Producto Incluido',
    )
    cantidad = models.DecimalField(
        max_digits=10, decimal_places=2,
        verbose_name='Cantidad',
        help_text='Cuántas unidades de este producto se incluyen en el paquete',
    )
    fijo_por_evento = models.BooleanField(
        default=False, verbose_name='Una vez por evento',
        help_text=(
            'Se cobra una sola vez por evento, a su propio precio y aparte del precio del paquete '
            '(ej. renta de la Quinta). Sin marcar, va dentro del precio de cada bloque de personas.'
        ),
    )

    class Meta:
        unique_together = ('producto_padre', 'producto_hijo')
        verbose_name = 'Componente de Paquete'
        verbose_name_plural = 'Componentes de Paquete'

    def subtotal_costo(self):
        return self.producto_hijo.sugerencia_precio() * self.cantidad

    def __str__(self):
        return f"{self.producto_padre.nombre} incluye {self.cantidad} x {self.producto_hijo.nombre}"


# ==========================================
# 3. CLIENTES
# ==========================================
class Cliente(models.Model):
    nombre = models.CharField(max_length=200)
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=20, blank=True, verbose_name='Teléfono')
    fecha_registro = models.DateTimeField(auto_now_add=True)
    origen = models.CharField(max_length=50, choices=[('Instagram','Instagram'), ('Facebook','Facebook'), ('Google','Google'), ('Recomendacion','Recomendación'), ('Vendedor','Vendedor'), ('Otro','Otro')], default='Otro')
    es_cliente_fiscal = models.BooleanField(default=False, verbose_name="¿Datos Fiscales?")
    tipo_persona = models.CharField(max_length=10, choices=[('FISICA','Física'), ('MORAL','Moral')], default='FISICA')
    rfc = models.CharField(max_length=13, blank=True, null=True, verbose_name="RFC")
    razon_social = models.CharField(max_length=200, blank=True, null=True, verbose_name='Razón social')
    codigo_postal_fiscal = models.CharField(max_length=5, blank=True, null=True, verbose_name='Código postal fiscal')
    regimen_fiscal = models.CharField(max_length=3, choices=RegimenFiscal.choices, blank=True, null=True, default=RegimenFiscal.SIN_OBLIGACIONES_FISCALES, verbose_name='Régimen fiscal')
    uso_cfdi = models.CharField(max_length=4, choices=UsoCFDI.choices, blank=True, null=True, default=UsoCFDI.GASTOS_EN_GENERAL, verbose_name='Uso de CFDI')
    def __str__(self): return f"{self.nombre} ({self.razon_social})" if self.razon_social else self.nombre

# ==========================================
# 4. COTIZACIONES (CON MÁQUINA DE ESTADOS)
# ==========================================
class Cotizacion(models.Model):
    ESTADOS = [
        ('BORRADOR', 'Borrador'),
        ('COTIZADA', 'Cotización Enviada'),
        ('CONFIRMADA', 'Venta Confirmada'),
        ('EJECUTADA', 'Evento Ejecutado'),
        ('CERRADA', 'Cerrada / Completada'),
        ('EXPIRADA', 'Expirada sin pago'),
        ('CANCELADA', 'Cancelada'),
    ]

    # Transiciones permitidas: estado_actual -> [estados_destino]
    #
    # EXPIRADA no es lo mismo que CANCELADA, a propósito: cancelar es una
    # decisión (de la Quinta o del cliente) que puede traer reembolso y póliza
    # de reversión; expirar es que la cotización simplemente nunca prosperó.
    # Separarlas conserva la tasa de conversión real (cuántas se cotizaron vs.
    # cuántas se cerraron), que se perdería si todo lo no vendido se
    # amontonara en CANCELADA.
    TRANSICIONES_PERMITIDAS = {
        # BORRADOR -> CONFIRMADA directo: una solicitud del cotizador web nace
        # en BORRADOR y el cliente la paga desde el portal sin que nadie la
        # "cotice" a mano; exigir el paso intermedio solo dejaba al staff con
        # dos guardados para apartar una fecha ya pagada.
        'BORRADOR': ['COTIZADA', 'CONFIRMADA', 'CANCELADA', 'EXPIRADA'],
        'COTIZADA': ['CONFIRMADA', 'CANCELADA', 'EXPIRADA'],
        'CONFIRMADA': ['EJECUTADA', 'CANCELADA'],
        'EJECUTADA': ['CERRADA'],
        'CERRADA': [],  # Estado final
        'EXPIRADA': ['BORRADOR'],  # El cliente reapareció: se revive y se recotiza
        'CANCELADA': ['BORRADOR'],  # Permite reactivar
    }

    # Días sin ningún pago tras los cuales una cotización se da por perdida.
    # Coincide con DIAS_PAGO_TOTAL['EVENTO']: pasado ese punto el ERP ya
    # exigiría el saldo completo, así que una cotización sin un peso encima
    # difícilmente se convierte.
    DIAS_EXPIRACION_SIN_PAGO = 15

    CLIMA_CHOICES = [
        ('normal', 'Interior / Aire Acondicionado'),
        ('calor', 'Exterior / Calor Mérida (+30% Hielo)'),
        ('extremo', 'Ola de Calor / Mayo (+60% Hielo)'),
    ]

    TIPO_SERVICIO_CHOICES = [
        ('EVENTO', 'Evento'),
        ('PASADIA', 'Pasadía'),
        ('ARRENDAMIENTO', 'Arrendamiento de Mobiliario'),
        ('HOSPEDAJE', 'Hospedaje'),
    ]

    # Días antes de la fecha en que toda venta debe quedar liquidada; con menos
    # anticipación el pago deja de admitir anticipo y cubre el total. 15 para
    # todos los servicios, como dicen los Términos y Condiciones (decisión del
    # propietario, 2026-12-16: Pasadía y Hospedaje tenían 7 y el contrato lo
    # imprimía así). El arrendamiento de mobiliario no aparece porque se liquida
    # al 100% siempre (ver requiere_pago_total_detalle). Lo leen el portal, el
    # contrato, el plan de pagos, Kooxi y los recordatorios (`services_cobranza`).
    DIAS_PAGO_TOTAL = {
        'EVENTO': 15,
        'PASADIA': 15,
        'HOSPEDAJE': 15,
    }

    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT)
    tipo_servicio = models.CharField(
        max_length=15, choices=TIPO_SERVICIO_CHOICES, default='EVENTO',
        verbose_name="Tipo de servicio"
    )
    nombre_evento = models.CharField(max_length=200, default="Evento General")
    # Lo que el cliente escribe en el cotizador web. Antes se pegaba al
    # `nombre_evento`, que el cliente ve en su portal, correos y contrato.
    notas_cliente = models.TextField(blank=True, verbose_name='Notas del cliente')
    como_nos_encontro = models.CharField(max_length=30, blank=True, verbose_name='Cómo nos encontró')
    tipo_evento = models.ForeignKey(
        'TipoEvento', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cotizaciones', verbose_name="Tipo de evento",
    )
    fecha_evento = models.DateField()
    fecha_salida = models.DateField(
        null=True, blank=True, verbose_name="Fecha de salida (checkout)",
        help_text=(
            "Solo aplica a HOSPEDAJE: fecha de checkout, EXCLUSIVA (la última "
            "noche ocupada es fecha_salida - 1 día). Vacía en cualquier "
            "otro tipo de servicio."
        ),
    )
    hora_inicio = models.TimeField(null=True, blank=True)
    hora_fin = models.TimeField(null=True, blank=True)

    # Evento dentro de una estancia (ej. recalentado). Solo HOSPEDAJE.
    fecha_actividad = models.DateField(
        null=True, blank=True, verbose_name="Fecha del evento",
        help_text="Entre la entrada y la salida, ambas incluidas.",
    )
    hora_actividad_inicio = models.TimeField(null=True, blank=True, verbose_name="Inicio del evento")
    hora_actividad_fin = models.TimeField(null=True, blank=True, verbose_name="Fin del evento")

    num_personas = models.IntegerField(default=50, verbose_name="Número de Personas")
    incluye_refrescos = models.BooleanField(default=False, verbose_name="Refrescos y Mezcladores")
    incluye_cerveza = models.BooleanField(default=False, verbose_name="Cerveza (Caguama)")
    incluye_licor_nacional = models.BooleanField(default=False, verbose_name="Licores Nacionales")
    incluye_licor_premium = models.BooleanField(default=False, verbose_name="Licores Premium")
    incluye_cocteleria_basica = models.BooleanField(default=False, verbose_name="Coctelería Básica")
    incluye_cocteleria_premium = models.BooleanField(default=False, verbose_name="Mixología")
    clima = models.CharField(max_length=20, choices=CLIMA_CHOICES, default='calor', verbose_name="Clima")
    horas_servicio = models.IntegerField(default=5, verbose_name="Horas Servicio")
    factor_utilidad_barra = models.DecimalField(max_digits=5, decimal_places=2, default=1.30, verbose_name="Factor Utilidad")

    insumo_hielo = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Insumo Hielo")
    insumo_refresco = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Insumo Refresco")
    insumo_agua = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Insumo Agua")
    insumo_alcohol_basico = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Alcohol Básico")
    insumo_alcohol_premium = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Alcohol Premium")
    insumo_barman = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Insumo Bartender")
    insumo_auxiliar = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="Insumo Auxiliar")

    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    descuento = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    # --- Atribución de venta (Issue #505): quién atendió esta cotización ---
    ORIGENES_VENDEDOR = [
        ('COTIZO', 'La cotizó'),
        ('VISITA', 'Visita atendida'),
        ('SEGUIMIENTO', 'Seguimiento de su cotización'),
        ('MANUAL', 'Asignada por Dirección'),
    ]
    vendedor = models.ForeignKey(
        'nomina.Empleado', null=True, blank=True, on_delete=models.PROTECT, editable=False,
        related_name='cotizaciones_atendidas', verbose_name='Atendido por')
    vendedor_origen = models.CharField(max_length=12, choices=ORIGENES_VENDEDOR, blank=True, editable=False,
                                       verbose_name='Origen de la atribución')
    vendedor_asignado_en = models.DateTimeField(null=True, blank=True, editable=False,
                                                verbose_name='Atribuida el')
    vendedor_asignado_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                              editable=False, related_name='+', verbose_name='Atribuida por')
    requiere_factura = models.BooleanField(default=False)

    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    iva = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name='IVA')
    impuesto_hospedaje = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00,
        verbose_name="Impuesto al hospedaje (ISH)",
        help_text=(
            "Impuesto estatal al hospedaje. Solo en reservaciones de Hospedaje "
            "anteriores al retiro del servicio."
        ),
    )
    tasa_ish_aplicada = models.DecimalField(
        max_digits=6, decimal_places=4, default=0,
        verbose_name="Tasa de ISH aplicada",
        help_text=(
            "Tasa de ISH con la que se cotizó una reservación de Hospedaje. "
            "Dato histórico: ninguna cotización nueva la lleva."
        ),
    )
    tipo_persona_aplicada = models.CharField(
        max_length=10, choices=[('FISICA', 'Física'), ('MORAL', 'Moral')], blank=True, editable=False,
        verbose_name='Tipo de persona aplicado',
        help_text=(
            "Tipo de persona con el que se calculó la retención de ISR. Sigue al "
            "cliente mientras la cotización está en Borrador o Cotizada; después "
            "queda fijo, igual que la tasa de ISH: si el cliente da un RFC de "
            "persona moral ya pagada su reservación, el precio no cambia solo."
        ),
    )
    retencion_isr = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name='Retención ISR')
    retencion_iva = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, verbose_name='Retención IVA')
    precio_final = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    estado = models.CharField(max_length=20, choices=ESTADOS, default='BORRADOR')

    # Campos de cancelación
    motivo_cancelacion = models.TextField(blank=True, verbose_name="Motivo de Cancelación")
    cancelada_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='cotizaciones_canceladas', verbose_name="Cancelada por")
    fecha_cancelacion = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de cancelación')

    # Auditoría
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')
    archivo_pdf = models.FileField(upload_to='cotizaciones_pdf/', blank=True, null=True, storage=storage_privado_con_respaldo, verbose_name='Archivo PDF')
    archivo_contrato = models.FileField(upload_to='contratos_pdf/', blank=True, null=True, storage=storage_privado_con_respaldo, verbose_name="Contrato PDF")
    identificacion_oficial = models.FileField(
        upload_to='cotizaciones/identificaciones/', blank=True, null=True,
        storage=storage_privado, verbose_name="Identificación oficial (INE)",
        help_text="INE u otra identificación oficial de quien contrata. Se pide desde "
                   "el portal antes de pagar; ver Cotizacion.identificacion_completa().",
    )
    # No hay forma automática de validar que el archivo subido SEA una
    # identificación real (eso requeriría un servicio de verificación de
    # identidad, desproporcionado para el tamaño de este negocio) — este flag
    # es la mitigación pragmática: revisión manual posterior por quien
    # concilia pagos, no un gate que bloquee el pago.
    identificacion_revisada = models.BooleanField(
        default=False, verbose_name="Identificación revisada",
        help_text="Márcalo tras confirmar visualmente que el archivo subido es "
                   "una identificación oficial legible.",
    )
    identificacion_revisada_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name="Revisada por",
    )
    identificacion_revisada_en = models.DateTimeField(null=True, blank=True, verbose_name="Revisada el")

    documentos_no_requeridos = models.BooleanField(
        default=False, verbose_name="Contrato e identificación no requeridos",
        help_text="Para reservaciones contratadas antes de que se pidieran. "
                  "La hoja de operación dirá «No aplica».",
    )

    # Cuándo se revivió por última vez desde EXPIRADA/CANCELADA. El plazo de
    # expiración se cuenta desde aquí: contarlo desde `created_at` hacía que el
    # cron la volviera a expirar la misma noche en que se revivía.
    fecha_reactivacion = models.DateTimeField(null=True, blank=True, editable=False,
                                              verbose_name="Reactivada el")

    # Venta importada del sistema anterior (`importar_historico`): su total es
    # el que se cobró entonces y no sale de los conceptos, así que nunca se
    # recalcula. Sin esto, cualquier guardado le metía la barra cotizada hoy
    # para 1 persona y le cambiaba el precio.
    es_historica = models.BooleanField(default=False, editable=False,
                                       verbose_name="Venta del sistema anterior")

    # Estados en los que la cotización ya no representa una venta viva: nadie
    # debería poder pagarla desde el portal. CANCELADA puede haber generado ya
    # una póliza de reversión y un reembolso; EXPIRADA nunca prosperó y su
    # precio es de hace semanas. Cobrar en cualquiera de los dos casos deja
    # dinero entrando contra una venta que no existe.
    ESTADOS_SIN_COBRO = ('CANCELADA', 'EXPIRADA')

    # Estados que todavía no apartan la fecha: el rango solo se bloquea en
    # CONFIRMADA (ver `comercial.disponibilidad`).
    ESTADOS_SIN_APARTAR = ('BORRADOR', 'COTIZADA')

    # Estados en los que el precio aún sigue a los costos y al cliente. Fuera de
    # ellos el precio quedó sellado (Rutina Operativa 2026-12-01, R1): la barra
    # solo se recotiza si alguien cambia a propósito sus datos y la retención usa
    # `tipo_persona_aplicada`. Si aun así cambia el precio de una venta, se avisa.
    ESTADOS_PRECIO_ABIERTO = ('BORRADOR', 'COTIZADA')
    ESTADOS_AVISO_CAMBIO_PRECIO = ('CONFIRMADA', 'EJECUTADA', 'CERRADA')

    # Lo que lee `CalculadoraBarraService`: con el precio sellado, la barra solo
    # se recotiza si cambia alguno de estos (nunca por el costo de un insumo).
    CAMPOS_BARRA = (
        'num_personas', 'horas_servicio', 'clima', 'factor_utilidad_barra',
        'incluye_refrescos', 'incluye_cerveza', 'incluye_licor_nacional', 'incluye_licor_premium',
        'incluye_cocteleria_basica', 'incluye_cocteleria_premium',
        'insumo_hielo_id', 'insumo_refresco_id', 'insumo_agua_id', 'insumo_alcohol_basico_id',
        'insumo_alcohol_premium_id', 'insumo_barman_id', 'insumo_auxiliar_id',
    )

    # Fuente única del anticipo: lo que el portal exige en el primer pago
    # (`monto_minimo_pago_detalle`), lo que confirma la cotización sola
    # (`confirmar_por_pago`) y lo que se pide para confirmarla a mano.
    PORCENTAJE_PRIMER_PAGO = Decimal('50')

    # Campos cuyo guardado aislado (`save(update_fields=...)`) no toca precios.
    CAMPOS_SIN_EFECTO_EN_PRECIO = frozenset({
        'estado', 'updated_at', 'motivo_cancelacion', 'cancelada_por',
        'fecha_cancelacion', 'fecha_reactivacion', 'identificacion_oficial',
    })

    @property
    def venta_retirada(self):
        """Hospedaje se retiró de la venta (Issue #567): una reservación ya apartada se
        sigue atendiendo y cobrando; una cotización que nunca se apartó ya no se vende."""
        return self.tipo_servicio == 'HOSPEDAJE' and self.estado in self.ESTADOS_SIN_APARTAR

    def admite_pago_detalle(self):
        """¿Se puede cobrar esta cotización? -> (bool, motivo para el cliente).

        Fuente única del criterio, igual que `identificacion_completa()`: la
        usan el gate real del checkout y el portal, para que la tarjeta de pago
        no se muestre en un caso que el servidor va a rechazar.
        """
        if self.estado in self.ESTADOS_SIN_COBRO:
            return False, (
                f"Esta cotización está {self.get_estado_display().lower()} y ya no "
                "admite pagos. Escríbenos si necesitas retomarla."
            )
        if self.venta_retirada:
            return False, (
                "Ya no ofrecemos el servicio de hospedaje, así que esta cotización "
                "no admite pagos. Escríbenos y te ayudamos."
            )
        # Si otra reservación ya apartó la fecha, cobrar aquí sería vender dos
        # veces el mismo día. No se dice quién la apartó: es dato de otro cliente.
        if self.estado in self.ESTADOS_SIN_APARTAR and not self.fecha_disponible_detalle()[0]:
            return False, (
                "La fecha de tu reservación ya no está disponible. Escríbenos "
                "antes de pagar y buscamos otra fecha contigo."
            )
        return True, ''

    def fecha_disponible_detalle(self):
        """¿El rango de esta cotización sigue libre? -> (bool, mensaje).

        Fuente única que usan `clean()`, `admite_pago_detalle()`,
        `cambiar_estado()` y `confirmar_por_pago()`.
        """
        if not self.fecha_evento:
            return True, None
        from .disponibilidad import verificar_disponibilidad_rango
        inicio, fin = self.rango_ocupado()
        return verificar_disponibilidad_rango(inicio, fin, cotizacion_id=self.pk)

    def cubierta_por_cortesia(self):
        """True si un descuento aplicado A MANO por el equipo deja la cotización
        en $0: está 100% cubierta sin que vaya a entrar ningún pago, así que se
        confirma igual que una pagada. Un descuento automático (cotizador web)
        nunca aparta una fecha por sí solo."""
        return (
            self.precio_final <= 0 and self.subtotal > 0
            and self.descuentos_aplicados.filter(activo=True, modo_aplicacion='MANUAL').exists()
        )

    def motivo_no_confirmable_por_pago(self):
        """Por qué los pagos recibidos NO confirman la cotización, o `None`.

        Fuente única de la regla de `confirmar_por_pago()` y del cron (que la
        usa también en simulación, sin escribir nada).
        """
        if self.estado not in self.ESTADOS_SIN_APARTAR:
            return 'no está en borrador ni cotizada'
        if not self.cubierta_por_cortesia():
            pagado = self.total_pagado()
            if pagado <= 0 or self.precio_final <= 0:
                return 'sin pagos'
            if (pagado / self.precio_final) * 100 < self.PORCENTAJE_PRIMER_PAGO:
                return 'el anticipo pagado no alcanza el mínimo'
        if not self.items.exists():
            return 'sin conceptos'
        disponible, msg = self.fecha_disponible_detalle()
        if not disponible:
            return msg or 'fecha no disponible'
        return None

    def confirmar_por_pago(self):
        """Aparta la fecha en automático cuando lo pagado alcanza el anticipo.

        Sin esto una cotización pagada desde el portal se quedaba en BORRADOR:
        no apartaba la fecha (otro cliente podía pagarla también), no había
        contrato ni guía, y el cron nunca la ejecutaba ni la cerraba. También
        confirma una cortesía total (`cubierta_por_cortesia`), que no tendrá pago.

        Devuelve (confirmada: bool, motivo) — motivo explica por qué no.
        """
        motivo = self.motivo_no_confirmable_por_pago()
        if motivo:
            return False, motivo
        self.estado = 'CONFIRMADA'
        self.save(update_fields=['estado', 'updated_at'])
        return True, ''

    def admite_pago(self):
        return self.admite_pago_detalle()[0]

    def identificacion_completa(self):
        """
        Único punto de verdad de si ya se cumplió el requisito de identificación
        oficial — lo usa tanto el gate de pago (views_openpay.pagar_openpay) como
        el portal, para no duplicar el criterio en dos lugares.
        """
        return bool(self.identificacion_oficial)

    def motivo_expiracion(self):
        """Por qué esta cotización debería expirar, o `None` si no procede.

        Fuente única de la regla: la usan el cron y los tests, para que
        "¿esta se expira?" tenga una sola respuesta y no dos criterios que
        puedan separarse.

        Solo expira lo que **nunca recibió un peso ni lo tiene en camino**: un
        abono parcial, por chico que sea, significa que hubo una operación real
        de por medio y que alguien tiene que decidir a mano qué pasa con ese
        dinero — no un cron a las 3 de la mañana. Una referencia de efectivo o
        SPEI vigente cuenta igual: todavía no hay pago, pero puede haberlo en
        cualquier momento.
        """
        if self.estado not in ('BORRADOR', 'COTIZADA'):
            return None
        if self.total_pagado() > Decimal('0.00') or self.cubierta_por_cortesia():
            return None

        # Una referencia de efectivo/SPEI ya generada y todavía vigente es
        # dinero en camino: el cliente puede pagarla en la tienda días después,
        # y el webhook de Openpay acredita ese pago aunque la cotización ya no
        # esté viva (registrarlo es lo correcto — el dinero entró de verdad).
        # Expirar aquí dejaría la cotización EXPIRADA con un abono encima.
        # Se reusa `transacciones_pendientes()`, que ya es la fuente única de
        # "referencias vigentes sin pagar" que usa el portal, incluido el
        # descarte de las que ya vencieron por `due_date`.
        from .services_openpay import transacciones_pendientes
        if transacciones_pendientes(self):
            return None

        from django.utils import timezone  # mismo patrón local que el resto del archivo
        hoy = timezone.localdate()
        if self.fecha_evento and self.fecha_evento < hoy:
            return 'fecha del evento ya pasada sin ningún pago'

        # `created_at` es auto_now_add, así que siempre existe salvo en una
        # instancia sin guardar. Si se revivió, el plazo corre desde ahí.
        inicio_plazo = self.fecha_reactivacion or self.created_at
        if inicio_plazo:
            dias = (hoy - timezone.localtime(inicio_plazo).date()).days
            if dias >= self.DIAS_EXPIRACION_SIN_PAGO:
                return f'{dias} días sin ningún pago'
        return None

    def cambiar_estado(self, nuevo_estado, usuario=None, motivo='', *, reservar=Decimal('0.00')):
        """
        Cambia el estado de la cotización validando transiciones permitidas.
        Retorna (exito: bool, mensaje: str)

        `reservar` (solo al cancelar): lo que aún se devolverá por transferencia,
        IVA incluido; su base se queda en Anticipos en vez de pasar a ingreso.
        """
        estado_actual = self.estado
        permitidos = self.TRANSICIONES_PERMITIDAS.get(estado_actual, [])

        if nuevo_estado not in permitidos:
            return False, f"No se puede cambiar de '{self.get_estado_display()}' a '{dict(self.ESTADOS).get(nuevo_estado, nuevo_estado)}'. Transiciones permitidas: {', '.join(permitidos) or 'Ninguna (estado final)'}"

        # Validación: necesita items para avanzar de BORRADOR
        if estado_actual == 'BORRADOR' and nuevo_estado != 'CANCELADA':
            if not self.items.exists():
                return False, "La cotización debe tener al menos un item antes de avanzar."

        # Validación: anticipo mínimo para CONFIRMAR
        if nuevo_estado == 'CONFIRMADA':
            porcentaje_minimo = self.PORCENTAJE_PRIMER_PAGO
            if self.precio_final > 0:
                pagado = self.total_pagado()
                porcentaje_pagado = (pagado / self.precio_final) * 100
                if porcentaje_pagado < porcentaje_minimo:
                    return False, f"Se requiere al menos {porcentaje_minimo}% de anticipo para confirmar. Pagado: {porcentaje_pagado:.1f}% (${pagado:,.2f} de ${self.precio_final:,.2f})"
            disponible, msg_fecha = self.fecha_disponible_detalle()
            if not disponible:
                return False, msg_fecha

        # Validación: pagos completos para CERRAR
        if nuevo_estado == 'CERRADA':
            saldo = self.saldo_pendiente()
            if saldo > Decimal('0.50'):  # Tolerancia de 50 centavos
                return False, f"No se puede cerrar con saldo pendiente de ${saldo:,.2f}"

        # Aplicar cancelación
        if nuevo_estado == 'CANCELADA':
            if not motivo:
                return False, "Debe indicar el motivo de cancelación."
            self.motivo_cancelacion = motivo
            self.cancelada_por = usuario
            self.fecha_cancelacion = now()
            try:
                from contabilidad.signals import crear_poliza_reconocimiento_ingreso
                crear_poliza_reconocimiento_ingreso(self, usuario, reservar=reservar, cancelacion=True)
            except Exception as e:
                import logging
                logging.getLogger(__name__).exception(
                    "Error reconociendo la penalización de la Cotización #%s: %s", self.pk, e
                )

        # Si reactiva desde CANCELADA, limpiar campos de cancelación
        if estado_actual == 'CANCELADA' and nuevo_estado == 'BORRADOR':
            self.motivo_cancelacion = ''
            self.cancelada_por = None
            self.fecha_cancelacion = None
        self.marcar_reactivacion(estado_actual, nuevo_estado)

        self.estado = nuevo_estado
        self.save(update_fields=['estado', 'motivo_cancelacion', 'cancelada_por', 'fecha_cancelacion',
                                 'fecha_reactivacion', 'updated_at'])
        return True, f"Estado cambiado a '{dict(self.ESTADOS).get(nuevo_estado)}'"

    def marcar_reactivacion(self, estado_anterior, nuevo_estado):
        """Sella `fecha_reactivacion` al revivir una cotización (fuente única
        para `cambiar_estado()` y el admin)."""
        if estado_anterior in ('EXPIRADA', 'CANCELADA') and nuevo_estado == 'BORRADOR':
            self.fecha_reactivacion = now()

    @property
    def porcentaje_pagado(self):
        """Retorna el porcentaje de pago como número.

        precio_final == 0 (ej. un pasadía con 100% de descuento/cortesía) no
        significa "nada pagado": significa que no se debe nada, igual que
        saldo_pendiente() == 0. Reportarlo como 100% evita el contraste que
        confunde en el portal y en el admin ("0% cubierto" junto a "$0.00
        por pagar" en la misma pantalla).
        """
        if self.precio_final > 0:
            return round((self.total_pagado() / self.precio_final) * 100, 1)
        return Decimal('100.0')

    @property
    def dias_para_evento(self):
        """Días restantes para el evento. Negativo = ya pasó."""
        from django.utils import timezone
        hoy = timezone.now().date()
        return (self.fecha_evento - hoy).days

    @property
    def noches(self):
        """Noches de una estancia de HOSPEDAJE, o None si no aplica."""
        if self.fecha_salida:
            return (self.fecha_salida - self.fecha_evento).days
        return None

    def rango_ocupado(self):
        """(fecha_inicio, fecha_fin_exclusiva) que esta cotización ocupa.

        `fecha_fin` es EXCLUSIVA (el checkout no cuenta como noche ocupada):
        para HOSPEDAJE es el checkout real (`fecha_salida`); para cualquier otro
        tipo de servicio es un solo día (`fecha_evento` al día siguiente). Es la
        fuente única que usa `comercial.disponibilidad` para overlap de rangos,
        así una Cotizacion de un día y una de varias noches se comparan con la
        misma aritmética.
        """
        from datetime import timedelta
        fin = self.fecha_salida if self.fecha_salida else self.fecha_evento + timedelta(days=1)
        # Un evento el día de la salida también ocupa ese día.
        if self.fecha_actividad:
            fin = max(fin, self.fecha_actividad + timedelta(days=1))
        return self.fecha_evento, fin

    def calcular_totales(self):
        if not self.pk:
            return
        # Los conceptos llevan hasta 6 decimales: el IVA sale de la suma sin
        # redondear y solo el subtotal guardado va a centavos. Como el IVA ya es
        # un importe a centavos, subtotal - descuento + IVA sigue siendo el total.
        suma_items = sum((item.subtotal() for item in self.items.all()), Decimal('0.00'))
        self.subtotal = impuestos.centavos(Decimal(suma_items))
        base = Decimal(suma_items) - Decimal(self.descuento)
        if base < 0:
            base = Decimal('0.00')
        # El redondeo se hace aquí de forma explícita con ROUND_HALF_UP. Antes
        # se guardaba el producto sin redondear y era Django quien lo ajustaba
        # al DecimalField, aplicando ROUND_HALF_EVEN (el default del módulo
        # decimal).
        self.iva = impuestos.iva_de(base)
        if self.estado in self.ESTADOS_PRECIO_ABIERTO or not self.tipo_persona_aplicada:
            self.tipo_persona_aplicada = self.cliente.tipo_persona
        if self.tipo_persona_aplicada == 'MORAL':
            self.retencion_isr = impuestos.ret_isr_de(base)
            self.retencion_iva = Decimal('0.00')
        else:
            self.retencion_isr = Decimal('0.00')
            self.retencion_iva = Decimal('0.00')
        # ISH (estatal): solo en reservaciones de Hospedaje anteriores al
        # retiro (Issue #567), con la tasa que cada una guardó. Se calcula
        # sobre la contraprestación sin IVA.
        tasa = self.tasa_ish_aplicada or Decimal('0')
        if self.tipo_servicio == 'HOSPEDAJE' and tasa > 0:
            self.impuesto_hospedaje = impuestos.centavos(base * tasa)
        else:
            self.impuesto_hospedaje = Decimal('0.00')
        self.precio_final = impuestos.centavos(
            base + self.iva + self.impuesto_hospedaje
            - self.retencion_isr - self.retencion_iva
        )
    def clean(self):
        """Si la cotización está apartando una fecha (anticipo o superior),
        valida que no choque con otra cotización ya apartada."""
        super().clean()
        self._validar_actividad()
        if self.fecha_evento and self.estado == 'CONFIRMADA':
            try:
                disponible, msg = self.fecha_disponible_detalle()
                if not disponible:
                    raise ValidationError({'fecha_evento': msg})
            except ValidationError:
                raise
            except Exception:
                pass

        # Validate licor requirement — Nacionales y Premium ya NO son mutuamente
        # excluyentes (pedido del propietario: el negocio sí permite cotizar
        # ambos a la vez, costeo ponderado entre los dos).
        if self.pk:
            items_prod = list(
                self.items
                .filter(producto__isnull=False)
                .select_related('producto')
            )
            requiere_licor = any(it.producto.requiere_licor for it in items_prod)

            if requiere_licor and not any(it.producto.componente_barra in Producto.LICORES_BASE for it in items_prod):
                raise ValidationError(
                    'La cotización incluye un producto que requiere licor base '
                    '(p. ej. "Coctelería De Autor Y Clásicos Por 3 Horas"). '
                    'Agrega "Licores Nacionales" o "Licores Premium".'
                )

    def barra_contratada(self):
        """Casillas de barra que hay que surtir: las marcadas a mano más lo vendido como producto
        (web, Kooxi, admin o dentro de un paquete). No mueve el precio: solo las casillas crean
        el concepto «Servicio de Barra»; un producto ya trae el suyo."""
        campos = {campo for campo in Producto.COMPONENTES_BARRA.values() if getattr(self, campo)}
        return campos | self.barra_por_productos()

    def barra_por_productos(self):
        if not self.pk:
            return set()
        productos = [i.producto for i in self.items.all() if i.producto_id]
        claves = {p.componente_barra for p in productos}
        paquetes = [p.pk for p in productos if p.es_paquete]
        if paquetes:
            claves |= set(ProductoComponente.objects.filter(producto_padre_id__in=paquetes)
                          .values_list('producto_hijo__componente_barra', flat=True))
        return {Producto.COMPONENTES_BARRA[c] for c in claves if c}

    def _validar_actividad(self):
        datos = (self.fecha_actividad, self.hora_actividad_inicio, self.hora_actividad_fin)
        if all(d is None for d in datos):
            return
        if self.tipo_servicio != 'HOSPEDAJE':
            raise ValidationError({'fecha_actividad': 'El evento dentro de la estancia solo aplica a Hospedaje.'})
        if any(d is None for d in datos):
            raise ValidationError({'fecha_actividad': 'Captura fecha, inicio y fin del evento, o deja los tres vacíos.'})
        if self.hora_actividad_inicio == self.hora_actividad_fin:
            raise ValidationError({'hora_actividad_fin': 'El fin del evento debe ser distinto del inicio.'})
        if self.fecha_evento and self.fecha_salida \
                and not self.fecha_evento <= self.fecha_actividad <= self.fecha_salida:
            raise ValidationError({'fecha_actividad': 'La fecha del evento debe estar entre la entrada y la salida.'})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            # Un guardado que solo cambia estado/auditoría no debe recalcular
            # precios: `actualizar_item_cotizacion` recotiza la barra con los
            # costos de HOY, y hacerlo al confirmar por pago, al cancelar o al
            # subir la INE movía el precio de algo que el cliente ya aceptó.
            update_fields = kwargs.get('update_fields')
            barra_antes = None
            if (not self._state.adding and update_fields is None
                    and self.estado not in self.ESTADOS_PRECIO_ABIERTO):
                barra_antes = Cotizacion.objects.filter(pk=self.pk).values(*self.CAMPOS_BARRA).first()
            super().save(*args, **kwargs)
            if not self.es_historica and (
                    update_fields is None
                    or not set(update_fields) <= self.CAMPOS_SIN_EFECTO_EN_PRECIO):
                # Con el precio sellado, la barra solo se recotiza si cambió a
                # propósito algo de lo que la calcula (personas, horas, bebidas…).
                if barra_antes is None or any(
                        getattr(self, campo) != barra_antes[campo] for campo in self.CAMPOS_BARRA):
                    from .services import actualizar_item_cotizacion
                    actualizar_item_cotizacion(self)
                self.persistir_totales()
            try:
                from .models import PortalCliente
                PortalCliente.objects.get_or_create(
                    cotizacion=self,
                    defaults={'activo': True}
                )
            except Exception:
                pass

    def persistir_totales(self):
        """Recalcula descuentos y totales con los conceptos actuales y los guarda.

        Fuente única para todo cambio que mueve el precio (guardar la
        cotización, agregar/editar/borrar un concepto, aplicar o revertir un
        descuento): así un descuento en porcentaje sigue siendo ese porcentaje
        aunque cambien los conceptos. `descuento` se relee de la BD porque es
        ahí donde `aplicar`/`revertir` lo ajustan de forma atómica.
        """
        if self.es_historica:
            return
        from .services_descuentos import DescuentoService
        self.descuento, precio_antes, estado = Cotizacion.objects.filter(pk=self.pk).values_list(
            'descuento', 'precio_final', 'estado').get()
        DescuentoService.recalcular(self)
        self.calcular_totales()
        Cotizacion.objects.filter(pk=self.pk).update(
            descuento=self.descuento, subtotal=self.subtotal, iva=self.iva,
            impuesto_hospedaje=self.impuesto_hospedaje, tipo_persona_aplicada=self.tipo_persona_aplicada,
            retencion_isr=self.retencion_isr, retencion_iva=self.retencion_iva,
            precio_final=self.precio_final,
        )
        if estado in self.ESTADOS_AVISO_CAMBIO_PRECIO and self.precio_final != precio_antes:
            self._avisar_cambio_de_precio(precio_antes)
            if estado == 'CONFIRMADA':
                self._programar_aviso_saldo_nuevo(precio_antes)

    def _programar_aviso_saldo_nuevo(self, precio_antes):
        """Avisa al cliente el saldo nuevo cuando termina la transacción, contra
        el precio que tenía al empezarla: un formulario con varios conceptos pasa
        por `persistir_totales` varias veces (borrar uno y agregar otro más barato
        no es un aumento) y solo cuenta el total final."""
        from comunicacion.services_notificaciones import avisar_saldo_nuevo
        pk = self.pk
        conexion = transaction.get_connection()
        if not conexion.in_atomic_block:
            avisar_saldo_nuevo(pk, precio_antes)
            return
        # Un registro por transacción: vive en el bloque atómico de afuera, que
        # es nuevo en cada transacción, así un rollback no deja nada pegado.
        bloque = conexion.atomic_blocks[0]
        programadas = bloque.__dict__.setdefault('_qkt_saldo_nuevo', set())
        if pk in programadas:
            return
        programadas.add(pk)

        def _avisar():
            programadas.discard(pk)
            avisar_saldo_nuevo(pk, precio_antes)
        transaction.on_commit(_avisar)

    def _avisar_cambio_de_precio(self, precio_antes):
        """Pendiente NORMAL a Dirección: cambió el precio de una venta ya confirmada."""
        from comunicacion.services_pendientes import registrar_pendiente
        registrar_pendiente(
            titulo=f'Cambió el precio de COT-{self.pk:03d}, ya confirmada',
            rol='DIRECCION', tipo='ALERTA', severidad='NORMAL', objeto=self,
            detalle='\n'.join([
                f'Antes: ${precio_antes:,.2f}',
                f'Ahora: ${self.precio_final:,.2f}',
                f'Saldo por cobrar: ${self.saldo_pendiente():,.2f}',
                'Revisa que el cambio fue a propósito y avísale al cliente.',
            ]),
            clave_idempotencia=f'precio_cotizacion:{self.pk}:{precio_antes}:{self.precio_final}',
        )

    def total_pagado(self):
        """Total neto cobrado (ingresos - reembolsos)."""
        return self.total_pagado_neto()

    @staticmethod
    def anotar_pagado_neto(queryset):
        """Añade `pagado_neto` a cada cotización del queryset, con la misma
        regla que `total_pagado_neto()` (ingresos de VENTA − reembolsos) pero
        calculado en la base de datos, para filtrar listas sin recorrerlas."""
        from django.db.models import Q
        from django.db.models.functions import Coalesce

        cero = models.Value(Decimal('0.00'), output_field=models.DecimalField(max_digits=12, decimal_places=2))
        return queryset.annotate(
            pagado_neto=(
                Coalesce(Sum('pagos__monto', filter=Q(pagos__tipo='INGRESO', pagos__concepto='VENTA')), cero)
                - Coalesce(Sum('pagos__monto', filter=Q(pagos__tipo='REEMBOLSO')), cero)
            ),
        )

    def total_pagado_neto(self, excluir_pk=None):
        qs = self.pagos.all()
        if excluir_pk:
            qs = qs.exclude(pk=excluir_pk)
        # Solo los pagos de concepto=VENTA cuentan para el saldo de la cotización;
        # los ingresos EXTRA (propinas, comisiones, etc.) no forman parte del precio
        # de la venta y no deben bloquear su saldo/cierre.
        ingresos = qs.filter(tipo='INGRESO', concepto='VENTA').aggregate(Sum('monto'))['monto__sum'] or Decimal('0.00')
        reembolsos = qs.filter(tipo='REEMBOLSO').aggregate(Sum('monto'))['monto__sum'] or Decimal('0.00')
        return ingresos - reembolsos

    def total_cobrado_bruto(self, excluir_pk=None):
        qs = self.pagos.filter(tipo='INGRESO', concepto='VENTA')
        if excluir_pk:
            qs = qs.exclude(pk=excluir_pk)
        return qs.aggregate(Sum('monto'))['monto__sum'] or Decimal('0.00')

    def total_reembolsado(self, excluir_pk=None):
        qs = self.pagos.filter(tipo='REEMBOLSO')
        if excluir_pk:
            qs = qs.exclude(pk=excluir_pk)
        return qs.aggregate(Sum('monto'))['monto__sum'] or Decimal('0.00')

    def total_ingresos_extra(self, excluir_pk=None):
        """Ingresos ligados a la cotización que NO forman parte del precio de la
        venta (propinas, comisiones, etc.) — informativo, no afecta el saldo."""
        qs = self.pagos.filter(tipo='INGRESO', concepto='EXTRA')
        if excluir_pk:
            qs = qs.exclude(pk=excluir_pk)
        return qs.aggregate(Sum('monto'))['monto__sum'] or Decimal('0.00')
    def saldo_pendiente(self): return self.precio_final - self.total_pagado()

    def requiere_pago_total_detalle(self):
        """
        ¿Este servicio debe liquidarse al 100% en el siguiente pago? (bool, motivo)

        Manda sobre el plan de pagos y sobre el 50% de anticipo: son los casos en
        los que ya no queda margen para cobrar el resto antes de la fecha.

        - Arrendamiento de mobiliario: SIEMPRE, sin importar los días que falten.
        - Evento, pasadía y hospedaje: cuando faltan menos días que su umbral
          (`DIAS_PAGO_TOTAL`). Una fecha ya pasada también cuenta.
        """
        if self.tipo_servicio == 'ARRENDAMIENTO':
            return True, 'El arrendamiento de mobiliario se liquida al 100% por adelantado.'

        umbral = self.DIAS_PAGO_TOTAL.get(self.tipo_servicio)
        if umbral is None or not self.fecha_evento:
            return False, ''

        from django.utils import timezone
        dias_restantes = (self.fecha_evento - timezone.localdate()).days
        if dias_restantes < umbral:
            etiqueta = {'PASADIA': 'tu pasadía', 'HOSPEDAJE': 'tu estancia'}.get(self.tipo_servicio, 'tu evento')
            return True, f'A menos de {umbral} días de la fecha de {etiqueta}, el pago debe cubrir el total.'
        return False, ''

    def requiere_pago_total(self):
        return self.requiere_pago_total_detalle()[0]

    def monto_minimo_pago_detalle(self):
        """
        Mínimo que el cliente debe abonar en su siguiente pago, con el motivo:

        - Servicios que se liquidan al 100% (ver `requiere_pago_total_detalle`):
          el saldo completo. Manda sobre todo lo demás.
        - Con plan de pagos: la suma de las parcialidades cuya fecha_limite ya
          llegó (vencidas + la que toca hoy) menos lo ya pagado. Si está al
          corriente (nada vencido todavía), no hay mínimo — puede abonar lo
          que quiera a cuenta del saldo.
        - Sin plan de pagos: el primer pago debe ser al menos 50% del total.
          Una vez hecho ese primer pago, sin mínimo — abonos libres.

        Se basa en total_pagado() (dinero realmente recibido), no en el
        campo ParcialidadPago.pagada (que el staff marca a mano y puede no
        estar al día) — así el mínimo siempre refleja la realidad aunque el
        pago haya entrado automático por Openpay y nadie lo haya marcado aún.

        Nunca excede el saldo pendiente. Devuelve (monto, motivo) — motivo es
        '' cuando no hay mínimo (puede abonar libremente).
        """
        saldo = self.saldo_pendiente()
        if saldo <= 0:
            return Decimal('0.00'), ''

        pago_total, motivo_total = self.requiere_pago_total_detalle()
        if pago_total:
            return saldo, motivo_total

        total_pagado = self.total_pagado()
        try:
            plan = self.plan_pago
        except PlanPago.DoesNotExist:
            plan = None

        if plan and plan.activo:
            from django.utils import timezone
            hoy = timezone.now().date()
            programado_a_hoy = plan.parcialidades.filter(fecha_limite__lte=hoy).aggregate(
                Sum('monto'))['monto__sum'] or Decimal('0.00')
            minimo = programado_a_hoy - total_pagado
            motivo = 'Tienes pagos vencidos o próximos según tu plan de pagos.'
        elif total_pagado <= 0:
            minimo = impuestos.centavos(self.precio_final * self.PORCENTAJE_PRIMER_PAGO / 100)
            motivo = f'El primer pago debe ser al menos el {self.PORCENTAJE_PRIMER_PAGO}% del total.'
        else:
            minimo = Decimal('0.00')
            motivo = ''

        minimo = max(minimo, Decimal('0.00'))
        minimo = min(minimo, saldo)
        if minimo <= 0:
            motivo = ''
        return minimo, motivo

    def monto_minimo_pago(self):
        return self.monto_minimo_pago_detalle()[0]

    def __str__(self): return f"{self.cliente} - {self.nombre_evento}"
    class Meta:
        verbose_name = "Cotización"
        verbose_name_plural = "Cotizaciones"
        indexes = [
            models.Index(fields=['estado', 'fecha_evento']),
            models.Index(fields=['fecha_evento']),
        ]

class ItemCotizacion(models.Model):
    cotizacion = models.ForeignKey(Cotizacion, related_name='items', on_delete=models.CASCADE, verbose_name='Cotización')
    producto = models.ForeignKey(Producto, on_delete=models.SET_NULL, null=True, blank=True)
    insumo = models.ForeignKey(Insumo, on_delete=models.SET_NULL, null=True, blank=True)
    descripcion = models.CharField(max_length=255, blank=True, verbose_name='Descripción')
    cantidad = models.DecimalField(max_digits=10, decimal_places=2, default=1.00)
    precio_unitario = models.DecimalField(max_digits=14, decimal_places=6, default=0.00,
                                          verbose_name="Precio unitario (sin IVA)",
                                          help_text="Base gravable, hasta 6 decimales. El IVA se calcula sobre el subtotal "
                                                    "en calcular_totales(), nunca por línea.")

    def clean(self):
        if not self.cotizacion_id or not self.producto_id:
            return
        excl = self.producto.grupo_exclusion if self.producto else ''
        if not excl:
            return
        qs = ItemCotizacion.objects.filter(
            cotizacion_id=self.cotizacion_id,
            producto__grupo_exclusion=excl,
        )
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        conflicto = qs.select_related('producto').first()
        if conflicto:
            raise ValidationError(
                f'"{self.producto.nombre}" y "{conflicto.producto.nombre}" '
                f'son mutuamente excluyentes y no pueden coexistir en la misma cotización.'
            )

    def save(self, *args, **kwargs):
        if self.precio_unitario == 0:
            if self.producto:
                self.precio_unitario = self.producto.sugerencia_precio()
            elif self.insumo:
                self.precio_unitario = self.insumo.costo_unitario
        self.full_clean()
        super().save(*args, **kwargs)
        if self.cotizacion.pk:
            self.cotizacion.persistir_totales()

    def delete(self, *args, **kwargs):
        resultado = super().delete(*args, **kwargs)
        # Sin esto, quitar un concepto dejaba subtotal, descuento y total
        # con el importe de la línea borrada.
        if Cotizacion.objects.filter(pk=self.cotizacion_id).exists():
            self.cotizacion.persistir_totales()
        return resultado

    def subtotal(self): return self.cantidad * self.precio_unitario

def _validar_cuenta_bancaria(obj, metodos_sin_banco):
    """El efectivo/condonación nunca lleva cuenta bancaria; la cuenta debe estar activa y con cuenta contable."""
    cuenta = obj.cuenta_bancaria if obj.cuenta_bancaria_id else None
    if cuenta is None:
        return
    if obj.metodo in metodos_sin_banco:
        raise ValidationError({'cuenta_bancaria': 'Este método no pasa por el banco: deja la cuenta vacía.'})
    if not cuenta.activa or not cuenta.cuenta_contable_id:
        raise ValidationError({'cuenta_bancaria': 'La cuenta debe estar activa y ligada a una cuenta contable.'})


def _pagadora_quinta():
    from contabilidad.models import CuentaBancaria, UnidadNegocio
    unidad = UnidadNegocio.objects.filter(clave='QUINTA').first()
    return CuentaBancaria.pagadora(unidad.pk) if unidad else None


class Pago(models.Model):
    METODOS = [('EFECTIVO', 'Efectivo'), ('TRANSFERENCIA', 'Transferencia Electrónica'), ('TARJETA_CREDITO', 'Tarjeta de Crédito'), ('TARJETA_DEBITO', 'Tarjeta de Débito'), ('CHEQUE', 'Cheque Nominativo'), ('DEPOSITO', 'Depósito en efectivo (ventanilla)'), ('PLATAFORMA', 'Plataforma'), ('CONDONACION', 'Condonación / Cortesía'), ('OTRO', 'Otro Método')]
    TIPOS = [('INGRESO', 'Ingreso'), ('REEMBOLSO', 'Reembolso')]
    CONCEPTO_CHOICES = [
        ('VENTA', 'Pago de la venta'),
        ('EXTRA', 'Ingreso adicional (propina, comisión, etc.)'),
    ]
    tipo = models.CharField(max_length=10, choices=TIPOS, default='INGRESO', verbose_name="Tipo")
    concepto = models.CharField(
        max_length=10, choices=CONCEPTO_CHOICES, default='VENTA', verbose_name="Concepto",
        help_text="'Ingreso adicional' no cuenta para el saldo de la cotización ni bloquea "
                   "su cierre — úsalo para propinas, comisiones u otros cobros ligados al "
                   "cliente/evento pero ajenos al precio de la venta.",
    )
    cotizacion = models.ForeignKey(Cotizacion, related_name='pagos', on_delete=models.CASCADE, verbose_name='Cotización')
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                 verbose_name="Registrado por")
    fecha_pago = models.DateField(default=now, verbose_name="Fecha de Pago")
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    metodo = models.CharField(max_length=20, choices=METODOS, verbose_name='Método')
    referencia = models.CharField(max_length=100, blank=True)
    cuenta_bancaria = models.ForeignKey(
        'contabilidad.CuentaBancaria', null=True, blank=True, on_delete=models.PROTECT,
        related_name='pagos', verbose_name='Cuenta bancaria',
        help_text='Vacío = Banco principal. Si el banco real es otro, el estado de cuenta lo corrige.')
    comision_tpv = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, default=Decimal('0.00'),
        verbose_name="Comisión de terminal (TPV)",
        help_text="Solo para una terminal que deposita neto (IVA incluido). La terminal BBVA "
                  "cobra su tasa de descuento como cargo aparte en el estado de cuenta y se "
                  "asienta sola desde ahí: no la captures aquí o se duplica.",
    )

    # Facturación
    solicitar_factura = models.BooleanField(
        default=False,
        verbose_name="¿Solicitar factura?",
        help_text="Genera automáticamente una solicitud de factura al guardar"
    )

    # Auditoría
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de Registro")
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')
    notas = models.CharField(max_length=255, blank=True, verbose_name="Notas")

    def clean(self):
        """Valida que el pago no exceda el saldo pendiente (no aplica a reembolsos
        ni a ingresos EXTRA, que no forman parte del precio de la venta)."""
        _validar_cuenta_bancaria(self, ('EFECTIVO', 'CONDONACION'))
        if self.cotizacion_id and self.tipo == 'INGRESO' and self.concepto == 'VENTA':
            total_pagado = self.cotizacion.total_pagado_neto(excluir_pk=self.pk)
            saldo_disponible = self.cotizacion.precio_final - total_pagado

            if self.monto > saldo_disponible + Decimal('0.50'):  # Tolerancia de 50 centavos
                raise ValidationError({
                    'monto': f'El monto (${self.monto:,.2f}) excede el saldo pendiente (${saldo_disponible:,.2f}). '
                             f'Total cotización: ${self.cotizacion.precio_final:,.2f}, Ya pagado: ${total_pagado:,.2f}'
                })

        if self.cotizacion_id and self.tipo == 'REEMBOLSO':
            # Un reembolso no puede exceder lo realmente cobrado
            cobrado = self.cotizacion.total_cobrado_bruto(excluir_pk=self.pk)
            reembolsado = self.cotizacion.total_reembolsado(excluir_pk=self.pk)
            disponible = cobrado - reembolsado
            if self.monto > disponible + Decimal('0.50'):
                raise ValidationError({
                    'monto': f'El reembolso (${self.monto:,.2f}) excede lo cobrado neto disponible (${disponible:,.2f}).'
                })

    def save(self, *args, **kwargs):
        if not self.pk and not self.cuenta_bancaria_id and self.tipo == 'REEMBOLSO' \
                and self.metodo == 'TRANSFERENCIA':
            self.cuenta_bancaria = _pagadora_quinta()  # egreso: sale de la cuenta pagadora
        with transaction.atomic():
            if self.cotizacion_id:
                # Lock la cotización para evitar pagos simultáneos
                Cotizacion.objects.select_for_update().get(pk=self.cotizacion_id)
            self.full_clean()
            super().save(*args, **kwargs)
            if self.tipo == 'INGRESO' and self.concepto == 'VENTA':
                self._confirmar_cotizacion()

    def _confirmar_cotizacion(self):
        """Un pago que alcanza el anticipo aparta la fecha (ver
        `Cotizacion.confirmar_por_pago`). Si la fecha ya la apartó otra
        reservación el dinero se registra igual —ya entró— y se avisa al
        equipo para resolverlo con el cliente."""
        # Instancia fresca: la de `self.cotizacion` puede venir del formulario
        # del admin con campos aún sin guardar.
        cot = Cotizacion.objects.get(pk=self.cotizacion_id)
        if cot.estado not in Cotizacion.ESTADOS_SIN_APARTAR:
            return
        confirmada, _ = cot.confirmar_por_pago()
        if confirmada:
            self.cotizacion.estado = cot.estado
            return
        disponible, msg_fecha = cot.fecha_disponible_detalle()
        if disponible:
            return
        pago_pk = self.pk

        def _alertar():
            from comunicacion.services import alertar_equipo_email
            from comunicacion.services_pendientes import registrar_pendiente
            registrar_pendiente(
                titulo=f"Pago con fecha ocupada — COT-{cot.id:03d}", tipo='CHOQUE_FECHA',
                severidad='URGENTE', rol='DIRECCION', objeto=cot,
                detalle=(f"Pago de ${self.monto:,.2f} para la fecha {cot.fecha_evento:%d/%m/%Y}. "
                         f"Motivo: {msg_fecha}. Opciones: mover fecha o reembolsar."),
                clave_idempotencia=f"pago_fecha_ocupada:{pago_pk}")
            alertar_equipo_email(
                cot,
                pendiente=False,
                asunto=f"⚠️ Pago recibido con fecha ocupada — COT-{cot.id:03d}",
                cuerpo=(
                    f"Entró un pago de ${self.monto:,.2f} para COT-{cot.id:03d} "
                    f"({cot.cliente}), pero la fecha ya no está disponible (otra "
                    f"reservación o un bloqueo), así que NO se confirmó.\n\nDetalle: {msg_fecha}\n\n"
                    "Contacta al cliente para mover la fecha o reembolsar."
                ),
                pago=self,
                clave_idempotencia=f"pago_fecha_ocupada:{pago_pk}",
            )
        transaction.on_commit(_alertar)

    def __str__(self): return f"${self.monto}"

    @property
    def monto_neto(self):
        """Lo que realmente entra al banco después de la comisión de terminal."""
        comision = self.comision_tpv or Decimal('0.00')
        return (self.monto - comision).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    class Meta:
        verbose_name = "Pago Aprobado"
        verbose_name_plural = "Pagos"
        indexes = [
            models.Index(fields=['fecha_pago']),
            models.Index(fields=['cotizacion', 'fecha_pago']),
        ]
class ContratoServicio(models.Model):
    """
    Registro de contratos generados por cotización.
    Guarda historial: versión, quién lo generó y cuándo.
    """
    TIPO_CHOICES = Cotizacion.TIPO_SERVICIO_CHOICES

    cotizacion   = models.ForeignKey(Cotizacion, on_delete=models.CASCADE, related_name='contratos', verbose_name='Cotización')
    numero       = models.CharField(max_length=30, unique=True, verbose_name="Número de Contrato")
    tipo_servicio = models.CharField(max_length=20, choices=TIPO_CHOICES, default='EVENTO')
    deposito_garantia = models.DecimalField(max_digits=10, decimal_places=2, default=0.00,
                                            verbose_name="Depósito en Garantía (MXN)")
    archivo = models.FileField(
        upload_to='contratos_pdf/', verbose_name="Archivo PDF", storage=storage_privado,
    )
    generado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    generado_en  = models.DateTimeField(auto_now_add=True)
    enviado_email = models.BooleanField(default=False)
    notas        = models.TextField(blank=True)

    def __str__(self):
        return f"{self.numero} — {self.cotizacion.cliente.nombre}"

    class Meta:
        verbose_name = "Contrato"
        verbose_name_plural = "Contratos"
        ordering = ['-generado_en']


class FirmaContrato(models.Model):
    """Firma electrónica de un contrato desde el portal del cliente (Issue #318).

    Evidencia de la firma: la huella SHA-256 del PDF que el cliente vio, el
    código de verificación que recibió, su trazo, la IP, el navegador y la
    hora. El PDF firmado es el contrato original sin tocar más una hoja de
    constancia con esos datos; su propia huella queda en `hash_firmado`.
    Nunca se borra: es la prueba de la aceptación.
    """
    contrato = models.OneToOneField(
        ContratoServicio, on_delete=models.PROTECT, related_name='firma',
    )
    hash_documento = models.CharField(
        max_length=64, blank=True, verbose_name="SHA-256 del contrato mostrado",
    )
    codigo_hash = models.CharField(max_length=128, blank=True, verbose_name='Hash del código')
    codigo_enviado_en = models.DateTimeField(null=True, blank=True, verbose_name='Código enviado el')
    codigo_canal = models.CharField(max_length=10, blank=True, verbose_name="Canal del código")
    codigo_destino = models.CharField(max_length=200, blank=True, verbose_name="Destino del código")
    intentos = models.PositiveSmallIntegerField(default=0)

    nombre_firmante = models.CharField(max_length=200, blank=True)
    imagen_firma = models.FileField(
        upload_to='firmas_contrato/', blank=True, storage=storage_privado,
    )
    firmado_en = models.DateTimeField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True, verbose_name='IP')
    user_agent = models.CharField(max_length=300, blank=True, verbose_name='Navegador (user agent)')
    acepta_publicidad = models.BooleanField(default=False)
    acepta_transmision = models.BooleanField(default=False, verbose_name='Acepta transmisión')
    archivo_firmado = models.FileField(
        upload_to='contratos_firmados/', blank=True, storage=storage_privado,
        verbose_name="PDF firmado",
    )
    hash_firmado = models.CharField(
        max_length=64, blank=True, verbose_name="SHA-256 del PDF firmado",
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Firma de contrato"
        verbose_name_plural = "Firmas"
        ordering = ['-created_at']

    def __str__(self):
        estado = 'firmado' if self.firmado else 'pendiente'
        return f"{self.contrato.numero} — {estado}"

    @property
    def firmado(self):
        return self.firmado_en is not None


class DepositoGarantia(models.Model):
    """Depósito en garantía de una cotización (Issue #318, fase 3).

    No es un Pago: no forma parte del precio, no suma a `total_pagado()`, no
    genera factura ni ingreso. Contablemente es un pasivo (dinero del cliente
    en custodia) hasta que se devuelve o se retiene con desglose. Los importes
    salen de sus movimientos, que nunca se editan ni se borran.
    """
    ESTADOS = [
        ('PENDIENTE', 'Pendiente de recibir'),
        ('PARCIAL', 'Recibido en parte'),
        ('EN_CUSTODIA', 'En custodia'),
        ('LIQUIDADO', 'Liquidado'),
    ]

    cotizacion = models.OneToOneField(
        Cotizacion, on_delete=models.PROTECT, related_name='deposito_garantia',
        verbose_name='Cotización',
    )
    monto = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Monto del depósito")
    notas = models.TextField(blank=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name='Creado por',
    )
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name='Actualizado por',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Depósito en garantía"
        verbose_name_plural = "Depósitos"
        ordering = ['-created_at']

    def __str__(self):
        return f"Depósito COT-{self.cotizacion_id:03d} — ${self.monto:,.2f}"

    def _suma(self, *tipos):
        total = self.movimientos.filter(tipo__in=tipos).aggregate(t=models.Sum('monto'))['t']
        return total or Decimal('0.00')

    @property
    def recibido(self):
        return self._suma('RECEPCION')

    @property
    def devuelto(self):
        return self._suma('DEVOLUCION')

    @property
    def retenido(self):
        return self._suma('RETENCION_DANOS', 'RETENCION_SERVICIO')

    @property
    def por_recibir(self):
        return max(self.monto - self.recibido, Decimal('0.00'))

    @property
    def en_custodia(self):
        return self.recibido - self.devuelto - self.retenido

    @property
    def liquidado(self):
        return self.movimientos.filter(tipo='DEVOLUCION').exists() or (
            self.recibido > 0 and self.en_custodia <= 0
        )

    @property
    def estado(self):
        if self.liquidado:
            return 'LIQUIDADO'
        recibido = self.recibido
        if recibido <= 0:
            return 'PENDIENTE'
        return 'PARCIAL' if recibido < self.monto else 'EN_CUSTODIA'

    def get_estado_display(self):
        return dict(self.ESTADOS)[self.estado]

    @property
    def fin_servicio(self):
        cot = self.cotizacion
        return cot.fecha_salida or cot.fecha_evento

    @property
    def fecha_limite_pago(self):
        """Se cobra junto con el saldo: mismo plazo que la liquidación."""
        cot = self.cotizacion
        if not cot.fecha_evento:
            return None
        return cot.fecha_evento - timedelta(days=Cotizacion.DIAS_PAGO_TOTAL.get(cot.tipo_servicio, 15))

    @property
    def fecha_limite_devolucion(self):
        from .reglas_contrato import DIAS_DEVOLUCION_DEPOSITO

        fin = self.fin_servicio
        return fin + timedelta(days=DIAS_DEVOLUCION_DEPOSITO) if fin else None


class MovimientoDeposito(models.Model):
    """Recepción, devolución o retención de un depósito en garantía.

    Cada movimiento genera su póliza (contabilidad.signals). Es evidencia:
    no se edita ni se borra; un error se corrige con otro movimiento.
    """
    TIPOS = [
        ('RECEPCION', 'Recepción'),
        ('DEVOLUCION', 'Devolución'),
        ('RETENCION_DANOS', 'Retención por daños'),
        ('RETENCION_SERVICIO', 'Retención por servicio (tiempo extra, limpieza)'),
    ]
    METODOS = [
        ('PLATAFORMA', 'Openpay'),
        ('TRANSFERENCIA', 'Transferencia'),
        ('EFECTIVO', 'Efectivo'),
        ('TARJETA', 'Terminal / tarjeta'),
        ('NO_APLICA', 'No aplica (retención)'),
    ]

    deposito = models.ForeignKey(DepositoGarantia, on_delete=models.PROTECT, related_name='movimientos', verbose_name='Depósito')
    tipo = models.CharField(max_length=20, choices=TIPOS)
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    fecha = models.DateField(default=now)
    metodo = models.CharField(max_length=15, choices=METODOS, verbose_name='Método')
    referencia = models.CharField(max_length=100, blank=True)
    desglose = models.TextField(blank=True, verbose_name="Desglose / motivo")
    transaccion_openpay = models.OneToOneField(
        'OpenpayTransaccion', on_delete=models.PROTECT, null=True, blank=True,
        related_name='movimiento_deposito',
        verbose_name='Transacción Openpay',
    )
    cuenta_bancaria = models.ForeignKey(
        'contabilidad.CuentaBancaria', null=True, blank=True, on_delete=models.PROTECT,
        related_name='movimientos_deposito', verbose_name='Cuenta bancaria',
        help_text='Vacío = Banco principal. Si el banco real es otro, el estado de cuenta lo corrige.')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name='Creado por')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')

    class Meta:
        verbose_name = "Movimiento de depósito"
        verbose_name_plural = "Movimientos de depósito"
        ordering = ['fecha', 'pk']

    def __str__(self):
        return f"{self.get_tipo_display()} ${self.monto:,.2f} — COT-{self.deposito.cotizacion_id:03d}"

    def clean(self):
        super().clean()
        _validar_cuenta_bancaria(self, ('EFECTIVO', 'NO_APLICA'))

    def save(self, *args, **kwargs):
        if not self.pk and not self.cuenta_bancaria_id and self.tipo == 'DEVOLUCION' \
                and self.metodo == 'TRANSFERENCIA':
            self.cuenta_bancaria = _pagadora_quinta()
        super().save(*args, **kwargs)

# --- COMPRA Y GASTO ---

def _detectar_unidad_negocio_por_rfc(rfc_receptor):
    """Detecta la UnidadNegocio a partir del RFC receptor de
    un CFDI, usando el mismo mapeo que la carga masiva de XML — así una
    Compra creada desde 'Compras > Añadir' con un XML adjunto también se
    clasifica sola, sin depender de esa herramienta en específico."""
    from contabilidad.models import UnidadNegocio

    from .services import RFC_UNIDAD_MAP

    clave = RFC_UNIDAD_MAP.get(rfc_receptor)
    if not clave:
        return None
    return UnidadNegocio.objects.filter(clave=clave).first()


def _resolver_o_crear_proveedor(nombre, rfc):
    """Busca un Proveedor existente por RFC o por nombre; si no hay match,
    lo crea. El RFC es más confiable que el nombre (que puede variar
    ligeramente entre facturas del mismo proveedor), así que se prioriza."""
    nombre = (nombre or '').strip()
    rfc = (rfc or '').strip().upper()

    if rfc:
        proveedor = Proveedor.objects.filter(rfc=rfc).first()
        if proveedor:
            return proveedor

    if not nombre:
        return None

    proveedor = Proveedor.objects.filter(nombre__iexact=nombre).first()
    if proveedor:
        if rfc and not proveedor.rfc:
            proveedor.rfc = rfc
            proveedor.save(update_fields=['rfc'])
        return proveedor

    return Proveedor.objects.create(nombre=nombre, rfc=rfc)


class Compra(models.Model):
    proveedor_nombre = models.CharField(
        max_length=200, blank=True, verbose_name="Proveedor (texto de la factura)",
        help_text="Se autocompleta con el nombre del Emisor al subir el XML. "
                  "No se edita directamente: usa el campo 'Proveedor' de abajo."
    )
    proveedor = models.ForeignKey(
        Proveedor,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='compras',
        verbose_name="Proveedor",
        help_text="Se busca/crea automáticamente en el catálogo de Proveedores "
                  "por RFC o nombre al guardar. Puedes corregirlo a mano si el "
                  "emparejamiento automático no fue el correcto."
    )
    rfc_emisor = models.CharField(max_length=13, blank=True, verbose_name='RFC emisor')
    fecha_emision = models.DateField(blank=True, null=True, verbose_name='Fecha de emisión')
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    descuento = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    iva = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name='IVA')
    ret_isr = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name='Retención ISR')
    ret_iva = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name='Retención IVA')
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    archivo_xml = models.FileField(upload_to='xml_compras/', blank=True, null=True, storage=storage_privado_con_respaldo, verbose_name='Archivo XML')
    archivo_pdf = models.FileField(upload_to='pdf_compras/', blank=True, null=True, storage=storage_privado_con_respaldo, verbose_name='Archivo PDF')
    uuid = models.CharField(max_length=36, blank=True, null=True, unique=True, verbose_name='UUID')
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name='Subido el')
    unidad_negocio = models.ForeignKey(
        'contabilidad.UnidadNegocio',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='compras',
        verbose_name="Unidad de negocio",
        help_text="Unidad de negocio a la que se carga el gasto. "
                   "Sin este dato la póliza queda en BORRADOR y no se aplica."
    )
    cuenta_pago = models.ForeignKey(
        'contabilidad.CuentaBancaria',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='compras_pagadas',
        verbose_name="Cuenta de pago",
        help_text="De cuál de las cuentas débito salió este pago. "
                  "Sin este dato la póliza queda en BORRADOR y no se aplica."
    )
    FORMAS_PAGO = [
        ('CUENTA', 'Cuenta bancaria'),
        ('EFECTIVO', 'Efectivo de caja'),
        ('DUENO', 'Pagado por el dueño'),
    ]
    forma_pago = models.CharField(
        max_length=10, choices=FORMAS_PAGO, default='CUENTA', db_index=True,
        verbose_name='Forma de pago',
        help_text="Efectivo: sale de Caja. Pagado por el dueño: de su bolsa, cuenta como aportación. "
                  "Solo la cuenta bancaria se concilia contra el estado de cuenta. Para cambiarla en una "
                  "compra ya guardada usa la acción «Cambiar forma de pago».",
    )
    es_deducible = models.BooleanField(
        default=True,
        verbose_name="Deducible (con CFDI)",
        help_text="Se desactiva automáticamente si no hay factura/XML cargado "
                  "(ej. compras en el extranjero, sin CFDI mexicano). Un gasto "
                  "sin comprobante fiscal no es deducible de impuestos, pero sí "
                  "se registra en la contabilidad."
    )
    categoria = models.CharField(
        max_length=20, choices=CATEGORIAS_GASTO, default='SIN_CLASIFICAR', db_index=True,
        verbose_name='Categoría de gasto',
        help_text="Define la cuenta contable del gasto. Al cambiarla se reclasifica la póliza y "
                  "el proveedor la recuerda para sus próximas facturas.",
    )

    def save(self, *args, **kwargs):
        if self.archivo_xml and not self.pk:
            try:
                if self.archivo_xml.closed:
                    self.archivo_xml.open()
                self.archivo_xml.seek(0)
                tree = ET.parse(self.archivo_xml)
                root = tree.getroot()
                ns = {'cfdi': 'http://www.sat.gob.mx/cfd/4'}
                if 'http://www.sat.gob.mx/cfd/3' in root.tag:
                    ns = {'cfdi': 'http://www.sat.gob.mx/cfd/3'}
                self.total = Decimal(root.attrib.get('Total', 0))
                # FormaPago 01 = efectivo: es lo que declaró el emisor; se puede corregir después.
                if root.attrib.get('FormaPago') == '01' and self.forma_pago == 'CUENTA':
                    self.forma_pago = 'EFECTIVO'
                self.subtotal = Decimal(root.attrib.get('SubTotal', 0))
                self.descuento = Decimal(root.attrib.get('Descuento', 0))
                fecha_str = root.attrib.get('Fecha', '')
                if fecha_str:
                    from datetime import datetime
                    self.fecha_emision = datetime.strptime(fecha_str.split('T')[0], '%Y-%m-%d').date()
                emisor = root.find('cfdi:Emisor', ns)
                if emisor is not None:
                    self.proveedor_nombre = emisor.attrib.get('Nombre', '')
                    self.rfc_emisor = emisor.attrib.get('Rfc', '')
                if not self.unidad_negocio_id:
                    receptor = root.find('cfdi:Receptor', ns)
                    if receptor is not None:
                        self.unidad_negocio = _detectar_unidad_negocio_por_rfc(receptor.attrib.get('Rfc', ''))
                complemento = root.find('cfdi:Complemento', ns)
                if complemento is not None:
                    ns_tfd = {'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital'}
                    timbre = complemento.find('tfd:TimbreFiscalDigital', ns_tfd)
                    if timbre is not None:
                        self.uuid = timbre.attrib.get('UUID', '')
                impuestos = root.find('cfdi:Impuestos', ns)
                if impuestos is not None:
                    retenciones = impuestos.find('cfdi:Retenciones', ns)
                    if retenciones is not None:
                        for r in retenciones.findall('cfdi:Retencion', ns):
                            if r.attrib.get('Impuesto') == '001':
                                self.ret_isr = Decimal(r.attrib.get('Importe', 0))
                            elif r.attrib.get('Impuesto') == '002':
                                self.ret_iva = Decimal(r.attrib.get('Importe', 0))
                    traslados = impuestos.find('cfdi:Traslados', ns)
                    if traslados is not None:
                        for t in traslados.findall('cfdi:Traslado', ns):
                            if t.attrib.get('Impuesto') == '002':
                                self.iva = Decimal(t.attrib.get('Importe', 0))
            except Exception as e:
                print(f"Error procesando XML cabecera: {e}")
            finally:
                if self.archivo_xml:
                    self.archivo_xml.seek(0)
        # Sin CFDI timbrado (uuid) no hay nada que acreditar ante el SAT —
        # esto no es una preferencia, es la regla fiscal, así que se fuerza
        # independientemente de lo que se haya capturado a mano en el admin.
        if not self.uuid:
            self.es_deducible = False
        # Pagada en efectivo por más del límite: ni deducible ni con IVA acreditable (art. 27-III LISR).
        # (`impuestos` está sombreado por el nodo del XML dentro de este método: se importa la función.)
        from core_erp.impuestos import efectivo_acreditable
        if self.forma_pago == 'EFECTIVO' and not efectivo_acreditable(self.total or Decimal('0')):
            self.es_deducible = False
        if self.forma_pago != 'CUENTA':
            self.cuenta_pago = None
        # El proveedor del catálogo se resuelve (o se crea) tanto si el
        # nombre vino del XML como si se capturó a mano — así Compra y
        # Proveedor siempre quedan vinculados, sin importar el flujo de
        # captura usado.
        if not self.proveedor_id and self.proveedor_nombre:
            self.proveedor = _resolver_o_crear_proveedor(self.proveedor_nombre, self.rfc_emisor)
        # Categoría: la que el proveedor ya tiene configurada (o aprendida).
        if not self.pk and self.categoria == 'SIN_CLASIFICAR' and self.proveedor_id \
                and self.proveedor.categoria_gasto:
            self.categoria = self.proveedor.categoria_gasto
        # Cuenta de pago por defecto: la cuenta pagadora de la unidad (la única con rol PAGO o,
        # sin ninguna, la única activa). Con ambigüedad se deja en blanco: nunca se adivina. Es
        # solo un default: al conciliar, el estado de cuenta reapunta si el cargo salió de otra.
        # Un proveedor que cobra descontando de los depósitos (Openpay) o directo de la cuenta
        # (BBVA) nunca se paga desde una cuenta: asignarla haría salir del banco dinero que ya salió.
        if not self.pk and self.unidad_negocio_id and not self.cuenta_pago_id and self.forma_pago == 'CUENTA' \
                and not (self.proveedor_id and self.proveedor.no_se_paga_desde_banco):
            from contabilidad.models import CuentaBancaria
            self.cuenta_pago = CuentaBancaria.pagadora(self.unidad_negocio_id)
        super().save(*args, **kwargs)
        if self.archivo_xml and self.pk:
            try:
                if not self.gastos.exists():
                    if self.archivo_xml.closed:
                        self.archivo_xml.open()
                    self.archivo_xml.seek(0)
                    tree = ET.parse(self.archivo_xml)
                    root = tree.getroot()
                    ns = {'cfdi': 'http://www.sat.gob.mx/cfd/4'}
                    if 'http://www.sat.gob.mx/cfd/3' in root.tag:
                        ns = {'cfdi': 'http://www.sat.gob.mx/cfd/3'}
                    conceptos = root.find('cfdi:Conceptos', ns)
                    if conceptos is not None:
                        for c in conceptos.findall('cfdi:Concepto', ns):
                            descripcion = c.attrib.get('Descripcion', '')[:255]
                            cantidad = Decimal(c.attrib.get('Cantidad', 1))
                            valor_unitario = Decimal(c.attrib.get('ValorUnitario', 0))
                            importe = Decimal(c.attrib.get('Importe', 0))
                            clave_sat = c.attrib.get('ClaveProdServ', '')
                            unidad = c.attrib.get('ClaveUnidad', '')
                            iva_linea = Decimal(0)
                            traslados_c = c.find('cfdi:Impuestos/cfdi:Traslados', ns)
                            if traslados_c is not None:
                                for t in traslados_c.findall('cfdi:Traslado', ns):
                                    if t.attrib.get('Impuesto') == '002':
                                        try:
                                            iva_linea += Decimal(t.attrib.get('Importe', 0))
                                        except Exception:
                                            iva_linea = impuestos.iva_de(importe)
                            Gasto.objects.create(compra=self, descripcion=descripcion, cantidad=cantidad, precio_unitario=valor_unitario, total_linea=importe + iva_linea, clave_sat=clave_sat, unidad_medida=unidad, fecha_gasto=self.fecha_emision, proveedor=self.proveedor_nombre, categoria=self.categoria)
            except Exception as e:
                print(f"Error procesando conceptos: {e}")

    def clean(self):
        super().clean()
        if self.forma_pago != 'CUENTA' and self.cuenta_pago_id:
            raise ValidationError({'cuenta_pago': "Una compra pagada en efectivo o por el dueño no lleva cuenta "
                                                  "bancaria: deja este campo vacío."})

    @property
    def proveedor_display(self):
        """Nombre del proveedor para mostrar/concatenar en reportes y pólizas:
        prioriza el del catálogo (normalizado) y cae al texto crudo de la
        factura si por alguna razón no quedó vinculado."""
        return self.proveedor.nombre if self.proveedor_id else self.proveedor_nombre

    def __str__(self): return f"{self.proveedor_display} - ${self.total}"

class Gasto(models.Model):
    CATEGORIAS = CATEGORIAS_GASTO
    compra = models.ForeignKey(Compra, related_name='gastos', on_delete=models.CASCADE)
    descripcion = models.CharField(max_length=255, verbose_name='Descripción')
    cantidad = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_linea = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    categoria = models.CharField(max_length=20, choices=CATEGORIAS, default='SIN_CLASIFICAR', verbose_name='Categoría')
    evento_relacionado = models.ForeignKey('Cotizacion', on_delete=models.SET_NULL, null=True, blank=True)
    clave_sat = models.CharField(max_length=20, blank=True, verbose_name='Clave SAT')
    unidad_medida = models.CharField(max_length=20, blank=True)
    fecha_gasto = models.DateField(blank=True, null=True, db_index=True)
    proveedor = models.CharField(max_length=200, blank=True)
    archivo_xml = models.FileField(upload_to='xml_gastos/', blank=True, null=True, storage=storage_privado_con_respaldo, verbose_name='Archivo XML')
    archivo_pdf = models.FileField(upload_to='pdf_gastos/', blank=True, null=True, storage=storage_privado_con_respaldo, verbose_name='Archivo PDF')
    def __str__(self): return f"{self.descripcion} (${self.total_linea})"


class PedidoProveedor(models.Model):
    """Lo que una venta confirmada necesita de un proveedor (Issue #587, fase 3).

    Lo mantiene al día `services_pedidos`: `cantidad` sigue siempre a la venta y
    `cantidad_pedida`/`fecha_pedida` guardan lo que se le dijo al proveedor, para
    avisar si cambió. Proveedor y costo vacíos salen de la pantalla Costos.
    No se borra: se cancela."""
    ESTADOS = [('POR_PEDIR', 'Por pedir'), ('PEDIDO', 'Ya se pidió'), ('CANCELADO', 'Cancelado')]

    cotizacion = models.ForeignKey(Cotizacion, on_delete=models.CASCADE, related_name='pedidos_proveedor',
                                   verbose_name='Venta')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name='pedidos_proveedor',
                                 verbose_name='Qué se pide')
    proveedor = models.ForeignKey(
        Proveedor, on_delete=models.PROTECT, null=True, blank=True, related_name='pedidos', verbose_name='Proveedor',
        help_text='A quién se le pide para esta venta. Vacío: el que tiene el producto en Costos.')
    cantidad = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Cantidad que pide la venta')
    cantidad_pedida = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                          verbose_name='Cantidad que se pidió')
    fecha_pedida = models.DateField(null=True, blank=True, verbose_name='Fecha para la que se pidió')
    hora_pedida = models.TimeField(null=True, blank=True, verbose_name='Hora límite que se le dijo')
    entrega_autorizada = models.DateField(
        null=True, blank=True, verbose_name='Puede entregar desde',
        help_text='Solo si le autorizas traerlo un día antes. Ese día no debe haber evento ni bloqueo. Vacío: el día del evento.')
    costo_pactado = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Costo pactado',
        help_text='Lo que le vas a pagar en total por esto, con IVA si te factura. Vacío: se calcula con Costos.')
    sin_factura = models.BooleanField(
        default=False, db_default=False, verbose_name='No va a facturar',
        help_text='Márcalo si aceptas seguir sin su factura. Ese IVA ya no se recupera, así que cuenta como costo, y se '
                  'le deja de pedir.')
    estado = models.CharField(max_length=10, choices=ESTADOS, default='POR_PEDIR', db_index=True, verbose_name='Estado')
    cancelado_por_venta = models.BooleanField(default=False, editable=False,
                                              verbose_name='Cancelado porque la venta ya no lo lleva')
    compras = models.ManyToManyField(
        Compra, blank=True, related_name='pedidos_proveedor', verbose_name='Facturas o compras',
        help_text='Marca lo que te cobró por esta venta. Con eso se calcula lo que de verdad te quedó.')
    notas = models.TextField(blank=True, verbose_name='Notas',
                             help_text='Lo que acordaste con el proveedor: anticipo, hora de llegada, menú.')
    pedido_en = models.DateTimeField(null=True, blank=True, verbose_name='Se pidió')
    pedido_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Lo pidió')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Actualizado por')

    class Meta:
        verbose_name = 'Pedido a proveedor'
        verbose_name_plural = 'Pedidos'
        ordering = ['cotizacion__fecha_evento', 'id']
        constraints = [models.UniqueConstraint(fields=['cotizacion', 'producto'], name='un_pedido_por_producto')]

    @property
    def proveedor_actual(self):
        return self.proveedor or self.producto.proveedor

    def costo_calculado(self, cantidad=None):
        unidad = self.producto.costo_unidad
        return None if unidad is None else impuestos.centavos(unidad * (self.cantidad if cantidad is None else cantidad))

    @property
    def costo_actual(self):
        """Lo que se le pagará en total; `None` si falta capturarlo."""
        return self.costo_calculado() if self.costo_pactado is None else self.costo_pactado

    @property
    def con_factura(self):
        return self.producto.costo_con_factura and not self.sin_factura

    @property
    def costo_neto(self):
        """El costo sin el IVA que se recupera."""
        costo = self.costo_actual
        return impuestos.sin_iva(costo) if costo is not None and self.con_factura else costo

    @property
    def hora_limite(self):
        """A más tardar a qué hora debe estar listo; `None` si la venta no tiene hora de inicio."""
        inicio = self.cotizacion.hora_inicio
        if not inicio:
            return None
        minutos = inicio.hour * 60 + inicio.minute - self.producto.minutos_antes
        # Un evento de madrugada: antes de medianoche sería otro día, así que se queda en su inicio.
        return inicio if minutos < 0 else inicio.replace(hour=minutos // 60, minute=minutos % 60)

    @property
    def entrega_antes(self):
        """El día antes que se le autorizó; deja de valer si el evento cambia de fecha."""
        vispera = self.cotizacion.fecha_evento - timedelta(days=1)
        return vispera if self.entrega_autorizada == vispera else None

    @property
    def cambio_la_hora(self):
        return None not in (self.hora_pedida, self.hora_limite) and self.hora_pedida != self.hora_limite

    @property
    def desactualizado(self):
        """Se le pidió otra cantidad, fecha u hora de la que hoy tiene la venta."""
        return self.estado == 'PEDIDO' and (
            self.cantidad_pedida != self.cantidad or self.fecha_pedida != self.cotizacion.fecha_evento
            or self.cambio_la_hora)

    def describir(self, cantidad=None):
        """«Taquiza para 80 personas» o «2 × Servicio de mesero»."""
        cantidad = self.cantidad if cantidad is None else cantidad
        if self.producto.cantidad_por_persona:
            return f'{self.producto.nombre} para {(cantidad * self.producto.factor_personas).normalize():f} personas'
        return self.producto.nombre if cantidad == 1 else f'{cantidad.normalize():f} × {self.producto.nombre}'

    def __str__(self):
        return f'COT-{self.cotizacion_id:03d} · {self.producto.nombre}'


class SolicitudProveedor(models.Model):
    """Un mensaje de Kooxi a un proveedor sobre una venta y lo que contestó (Issue #587, fase 5).

    La escribe y la mueve `services_proveedores_wa`. `lineas` y `huella` guardan lo que se le
    dijo, para no repetirlo y para no aceptar algo que ya cambió. No se borra."""
    CLASES = [('PEDIDO', 'Pedido'), ('CAMBIO', 'Cambio'), ('CANCELACION', 'Cancelación'),
              ('LLEGADA', 'Confirmar llegada'), ('FACTURA', 'Pedir factura')]
    ESTADOS = [('POR_ENVIAR', 'Por escribirle'), ('ENVIADA', 'Esperando respuesta'), ('ACEPTADA', 'Confirmó'),
               ('RECHAZADA', 'No puede'), ('OTRO_PRECIO', 'Pide otro precio'), ('SIN_RESPUESTA', 'No contestó'),
               ('PROBLEMA', 'Tiene un problema'), ('FALLIDA', 'No se pudo enviar'), ('SUSTITUIDA', 'Ya no aplica')]

    cotizacion = models.ForeignKey(Cotizacion, on_delete=models.CASCADE, related_name='solicitudes_proveedor',
                                   verbose_name='Venta')
    proveedor = models.ForeignKey(Proveedor, on_delete=models.PROTECT, related_name='solicitudes',
                                  verbose_name='Proveedor')
    clase = models.CharField(max_length=12, choices=CLASES, verbose_name='Para qué')
    estado = models.CharField(max_length=14, choices=ESTADOS, default='POR_ENVIAR', db_index=True, verbose_name='Estado')
    telefono = models.CharField(max_length=20, db_index=True, verbose_name='WhatsApp')
    lineas = models.JSONField(default=list, verbose_name='Qué se le pidió')
    huella = models.CharField(max_length=10, blank=True, verbose_name='Huella de lo pedido')
    fecha_evento = models.DateField(verbose_name='Fecha del evento')
    total = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Importe')
    costo_propuesto = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                          verbose_name='Importe que pidió')
    insistida = models.BooleanField(default=False, verbose_name='Se le pidió respetar lo pactado')
    respuesta = models.CharField(max_length=500, blank=True, verbose_name='Qué contestó')
    resuelta_por = models.CharField(max_length=20, blank=True, verbose_name='Quién lo resolvió')
    enviada_en = models.DateTimeField(null=True, blank=True, verbose_name='Enviado')
    vence_en = models.DateTimeField(null=True, blank=True, verbose_name='Plazo para contestar')
    respondida_en = models.DateTimeField(null=True, blank=True, verbose_name='Contestó')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado')

    class Meta:
        verbose_name = 'Solicitud a proveedor'
        verbose_name_plural = 'Solicitudes'
        ordering = ['-id']

    def __str__(self):
        return f'COT-{self.cotizacion_id:03d} · {self.proveedor} · {self.get_clase_display()}'

# ==========================================
# AGREGAR AL FINAL DE comercial/models.py
# ==========================================

class PlanPago(models.Model):

    cotizacion = models.OneToOneField(
        Cotizacion, on_delete=models.CASCADE,
        related_name='plan_pago',
        verbose_name="Cotización"
    )

    fecha_generacion = models.DateTimeField(auto_now_add=True, verbose_name='Fecha de generación')
    generado_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Generado por"
    )
    notas = models.TextField(blank=True, verbose_name="Notas / Condiciones especiales")
    activo = models.BooleanField(default=True)

    def total_plan(self):
        return self.parcialidades.aggregate(Sum('monto'))['monto__sum'] or Decimal('0.00')

    def parcialidades_pagadas(self):
        return self.parcialidades.filter(pagada=True).count()

    def parcialidades_pendientes(self):
        return self.parcialidades.filter(pagada=False).count()

    def siguiente_pago(self):
        """Retorna la próxima parcialidad pendiente."""
        return self.parcialidades.filter(pagada=False).order_by('fecha_limite').first()

    def __str__(self):
        return f"Plan de pagos COT-{self.cotizacion.id:03d} ({self.parcialidades.count()} parcialidades)"

    class Meta:
        verbose_name = "Plan de Pago"
        verbose_name_plural = "Planes"


class ParcialidadPago(models.Model):

    plan = models.ForeignKey(
        PlanPago, on_delete=models.CASCADE,
        related_name='parcialidades',
        verbose_name="Plan"
    )
    numero = models.PositiveIntegerField(verbose_name="# Parcialidad")
    concepto = models.CharField(max_length=100, verbose_name="Concepto",
                                 help_text="Ej: Anticipo, 2da parcialidad, Liquidación")
    monto = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Monto")
    porcentaje = models.DecimalField(max_digits=5, decimal_places=2, verbose_name="% del Total")
    fecha_limite = models.DateField(verbose_name="Fecha Límite de Pago")

    pagada = models.BooleanField(default=False, verbose_name="¿Pagada?")
    fecha_pago_real = models.DateField(null=True, blank=True, verbose_name="Fecha de Pago Real")
    pago_vinculado = models.ForeignKey(
        'Pago', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Pago Registrado",
        help_text="Vincular con el pago real cuando se reciba"
    )

    @property
    def dias_restantes(self):
        """Días que faltan para la fecha límite. Negativo = vencido."""
        from django.utils import timezone
        return (self.fecha_limite - timezone.now().date()).days

    @property
    def estado(self):
        if self.pagada:
            return 'PAGADA'
        if self.dias_restantes < 0:
            return 'VENCIDA'
        if self.dias_restantes <= 7:
            return 'URGENTE'
        return 'PENDIENTE'

    def __str__(self):
        estado = "Pagada" if self.pagada else "Pendiente"
        return f"#{self.numero} - ${self.monto:,.2f} - {self.fecha_limite} ({estado})"

    class Meta:
        verbose_name = "Parcialidad"
        verbose_name_plural = "Parcialidades"
        ordering = ['numero']
        unique_together = ['plan', 'numero']

# ==========================================
# RECORDATORIOS DE PAGO (WHATSAPP)
# ==========================================
class RecordatorioPago(models.Model):
    ESTADOS = [
        ('ENVIADO', 'Enviado'),
        ('FALLIDO', 'Fallido'),
        ('OMITIDO', 'Omitido (sin teléfono)'),
    ]

    parcialidad = models.ForeignKey(
        ParcialidadPago, on_delete=models.CASCADE,
        related_name='recordatorios',
        verbose_name="Parcialidad"
    )
    fecha_envio = models.DateTimeField(auto_now_add=True, verbose_name='Fecha de envío')
    estado = models.CharField(max_length=10, choices=ESTADOS, default='ENVIADO')
    mensaje_enviado = models.TextField(blank=True, verbose_name="Mensaje enviado")
    respuesta_api = models.TextField(blank=True, verbose_name="Respuesta API WhatsApp")
    error_detalle = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')

    class Meta:
        verbose_name = "Recordatorio de Pago"
        verbose_name_plural = "Recordatorios"
        ordering = ['-fecha_envio']

    def __str__(self):
        return f"Recordatorio {self.parcialidad} — {self.get_estado_display()}"

#PAGINA PARA CLIENTES


class PortalCliente(models.Model):
    """
    Token de acceso público para que el cliente vea su cotización,
    plan de pagos, contrato y estado de pagos sin necesidad de login.

    Acceso: código de cotización + últimos 4 dígitos del teléfono.
    URL: /mi-evento/<token>/
    """
    cotizacion = models.OneToOneField(
        Cotizacion, on_delete=models.CASCADE,
        related_name='portal', verbose_name="Cotización"
    )
    token = models.CharField(
        max_length=64, unique=True, db_index=True,
        verbose_name="Token de Acceso",
        help_text="Se genera automáticamente. No editar."
    )
    activo = models.BooleanField(default=True, verbose_name="Portal Activo")
    expira_en = models.DateTimeField(
        verbose_name="Expira el",
        help_text="Se calcula automáticamente. No editar directamente: usa la "
                  "acción «Regenerar token y extender acceso 90 días».",
    )
    visitas = models.PositiveIntegerField(default=0, verbose_name="Visitas")
    ultima_visita = models.DateTimeField(null=True, blank=True, verbose_name='Última visita')

    # Auditoría
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Creado por"
    )

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(32)
        if not self.pk and not self.expira_en:
            self.expira_en = self._expiracion_default()
        super().save(*args, **kwargs)

    def _expiracion_default(self):
        """90 días después del evento: token permanente = SEC-SESS-001.

        `fecha_evento` puede llegar como `date` o como cadena ISO cuando el
        objeto se construye a mano en tests o scripts sin pasar por un form.
        """
        from datetime import date, datetime, timedelta

        from django.utils import timezone

        fecha_evento = self.cotizacion.fecha_evento
        if isinstance(fecha_evento, str):
            fecha_evento = date.fromisoformat(fecha_evento)
        inicio = timezone.make_aware(datetime.combine(fecha_evento, datetime.min.time()))
        return inicio + timedelta(days=90)

    @property
    def vigente(self):
        """Activo y sin haber alcanzado su expiración."""
        from django.utils import timezone

        return self.activo and self.expira_en is not None and self.expira_en > timezone.now()

    def get_url(self):
        """Retorna la URL pública del portal."""
        return f"/mi-evento/{self.token}/"

    def get_full_url(self, request=None):
        """Retorna la URL completa con dominio.
        Usa ERP_PORTAL_URL como base cuando no hay request del que deducirla.
        """
        from django.conf import settings
        base = settings.ERP_PORTAL_URL
        if request:
            base = request.build_absolute_uri('/')[:-1]
        return f"{base}{self.get_url()}"

    def registrar_visita(self):
        """Incrementa contador de visitas."""
        from django.utils import timezone
        self.visitas += 1
        self.ultima_visita = timezone.now()
        self.save(update_fields=['visitas', 'ultima_visita'])

    def __str__(self):
        return f"Portal COT-{self.cotizacion.id:03d} ({self.visitas} visitas)"

    class Meta:
        verbose_name = "Portal del Cliente"
        verbose_name_plural = "Portales"

# ==========================================
# CONTENIDO DE LANDING PAGE
# ==========================================
def _exigir_autorizacion_medios(obj, *alcances):
    """Un contenido público ligado a un cliente solo se activa con su autorización vigente."""
    if not (obj.activo and obj.cotizacion_id):
        return
    from marketing.services.medios import faltantes

    faltan = faltantes(obj.cotizacion_id, alcances)
    if faltan:
        raise ValidationError({
            'cotizacion': 'No hay una autorización vigente del cliente para: ' + ', '.join(faltan) +
                          '. Regístrala en Marketing → Autorizaciones o deja el contenido inactivo.'})


class ImagenLanding(ImagenPublicaMixin, models.Model):
    SECCION_CHOICES = [
        ('HERO', 'Banner principal'),
        ('NOSOTROS', 'Quiénes Somos'),
        ('EVENTO', 'Servicio — Eventos'),
        ('PASADIA', 'Servicio — Pasadía'),
        ('HOSPEDAJE', 'Servicio — Hospedaje (retirado, ya no se muestra)'),
        ('GALERIA', 'Galería de fotos'),
        # Plano que el cotizador de Eventos le muestra al cliente antes de
        # confirmar: qué áreas de la quinta NO entran en el arrendamiento.
        # Mientras no haya ninguna cargada, el cotizador simplemente no
        # muestra el bloque (mismo criterio que el resto del catálogo).
        ('ZONAS_RESTRINGIDAS', 'Mapa de zonas restringidas (cotizador)'),
    ]
    CATEGORIA_GALERIA_CHOICES = [
        ('BODAS', 'Bodas'),
        ('EVENTOS', 'Eventos Sociales'),
        ('PASADIA', 'Pasadía'),
        ('ESPACIOS', 'Espacios'),
        ('GENERAL', 'General'),
    ]
    seccion = models.CharField(max_length=20, choices=SECCION_CHOICES, verbose_name="Sección")
    imagen = models.ImageField(upload_to='landing/', verbose_name="Imagen", validators=[validar_imagen_publica])
    posicion_vertical = models.CharField(
        max_length=10, choices=PosicionLanding.choices, default=PosicionLanding.CENTER,
        verbose_name="Enfoque vertical",
        help_text="Qué parte de la imagen se muestra: arriba, centro o abajo",
    )
    categoria_galeria = models.CharField(
        max_length=20, choices=CATEGORIA_GALERIA_CHOICES, default='GENERAL',
        blank=True, verbose_name="Categoría (galería)",
        help_text="Solo aplica a imágenes de la sección Galería",
    )
    mostrar_en_galeria = models.BooleanField(
        default=True, verbose_name="Mostrar también en Galería general",
        help_text="Además de su propia sección, muestra esta imagen en la Galería de fotos.",
    )
    titulo = models.CharField(max_length=120, blank=True, verbose_name="Título / descripción interna")
    alt_text = models.CharField(max_length=200, blank=True, verbose_name="Texto alternativo",
                                help_text="Describe la imagen para accesibilidad y SEO")
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden")
    activo = models.BooleanField(default=True)
    cotizacion = models.ForeignKey(
        'Cotizacion', on_delete=models.SET_NULL, null=True, blank=True, related_name='imagenes_landing',
        verbose_name="Evento del cliente que aparece",
        help_text="Solo si la foto muestra a un cliente o su evento: para publicarla (Activo) debe haber una "
                  "autorización de fotos vigente de esa cotización (Marketing → Autorizaciones).",
    )

    class Meta:
        ordering = ['seccion', 'orden']
        verbose_name = "Imagen de la página web"
        verbose_name_plural = "Imágenes"

    def clean(self):
        super().clean()
        _exigir_autorizacion_medios(self, 'FOTOS')

    def __str__(self):
        return f"{self.get_seccion_display()} — {self.titulo or 'Sin título'}"


class TestimonioLanding(models.Model):
    nombre = models.CharField(max_length=100, verbose_name="Nombre del cliente")
    evento = models.CharField(max_length=100, verbose_name="Tipo de evento",
                              help_text="Ej: Boda · 150 invitados")
    texto = models.TextField(verbose_name="Testimonio")
    estrellas = models.PositiveIntegerField(default=5, verbose_name="Estrellas (1-5)")
    activo = models.BooleanField(default=True)
    orden = models.PositiveIntegerField(default=0)
    cotizacion = models.ForeignKey(
        'Cotizacion', on_delete=models.SET_NULL, null=True, blank=True, related_name='testimonios_landing',
        verbose_name="Evento del cliente",
        help_text="Cotización del cliente que lo escribió. Para publicarlo (Activo) debe haber una autorización de "
                  "testimonio y de nombre vigente (Marketing → Autorizaciones).",
    )

    class Meta:
        ordering = ['orden']
        verbose_name = "Testimonio de cliente"
        verbose_name_plural = "Testimonios"

    def clean(self):
        super().clean()
        _exigir_autorizacion_medios(self, 'TESTIMONIO', 'NOMBRE')

    def __str__(self):
        return f"{self.nombre} — {self.evento}"


class EspacioLanding(ImagenPublicaMixin, models.Model):
    nombre = models.CharField(max_length=100, verbose_name="Nombre del espacio")
    imagen = models.ImageField(upload_to='landing/', verbose_name="Imagen", validators=[validar_imagen_publica])
    capacidad = models.CharField(max_length=80, verbose_name="Capacidad",
                                 help_text="Ej: Hasta 200 invitados")
    descripcion = models.CharField(max_length=200, blank=True, verbose_name="Descripción corta")
    posicion_vertical = models.CharField(
        max_length=10, choices=PosicionLanding.choices, default=PosicionLanding.CENTER,
        verbose_name="Enfoque vertical",
    )
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['orden']
        verbose_name = "Espacio"
        verbose_name_plural = "Instalaciones"

    def __str__(self):
        return f"{self.nombre} ({self.capacidad})"


class PreguntaFrecuente(models.Model):
    pregunta = models.CharField(max_length=200, verbose_name="Pregunta")
    respuesta = models.TextField(verbose_name="Respuesta")
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['orden']
        verbose_name = "Pregunta frecuente"
        verbose_name_plural = "Preguntas"

    # Lo deja el resumen semanal de Kooxi cuando no hay con qué contestar.
    MARCADOR_COMPLETAR = '[COMPLETAR]'

    def __str__(self):
        return self.pregunta

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.activo and self.MARCADOR_COMPLETAR in (self.respuesta or ''):
            raise ValidationError({'respuesta': f'Sustituye {self.MARCADOR_COMPLETAR} por la respuesta '
                                                'antes de activar la pregunta.'})


# ==========================================
# 10. DESCUENTOS
# ==========================================
class TipoEvento(models.Model):
    """Catálogo de tipos de evento (Boda, XV Años, etc.).
    Usado como condición de descuentos y para clasificar cotizaciones."""
    nombre = models.CharField(max_length=60, unique=True, verbose_name="Tipo de evento")
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden")
    activo = models.BooleanField(default=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Tipo de Evento"
        verbose_name_plural = "Tipos"
        ordering = ['orden', 'nombre']

    def __str__(self):
        return self.nombre


class GuiaTipoServicio(models.Model):
    """PDF de guía informativa que se manda automáticamente antes de la fecha
    de un Evento/Pasadía/Hospedaje confirmado (Issue #234). Uno por tipo de
    servicio; Arrendamiento de Mobiliario no aplica, no tiene un sitio físico
    al que llegar el día del evento."""
    TIPOS_CON_GUIA = [c for c in Cotizacion.TIPO_SERVICIO_CHOICES if c[0] != 'ARRENDAMIENTO']

    tipo_servicio = models.CharField(
        max_length=15, choices=TIPOS_CON_GUIA, unique=True, verbose_name="Tipo de servicio"
    )
    archivo_pdf = models.FileField(upload_to='guias_servicio/', verbose_name="PDF de la guía")
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Guía por tipo de servicio"
        verbose_name_plural = "Guías"

    def __str__(self):
        return f"Guía — {self.get_tipo_servicio_display()}"


class BloqueoFecha(models.Model):
    """Días en que la Quinta no se renta sin que exista una contratación:
    mantenimiento, reparaciones, uso propio. Bloquea igual que una cotización
    CONFIRMADA (cotizador, portal, agente de WhatsApp, admin) vía
    `comercial.disponibilidad`. El motivo y las notas son internos: al cliente
    solo se le dice que la fecha no está disponible.

    Nunca se borra: se desactiva para liberar las fechas."""
    MOTIVO_CHOICES = [
        ('MANTENIMIENTO', 'Mantenimiento'),
        ('REPARACION', 'Reparación'),
        ('USO_PROPIO', 'Uso propio'),
        ('OTRO', 'Otro'),
    ]

    fecha_inicio = models.DateField(verbose_name="Desde")
    fecha_fin = models.DateField(
        verbose_name="Hasta",
        help_text="Último día bloqueado (incluido). Para un solo día, la misma fecha que «Desde».",
    )
    motivo = models.CharField(max_length=15, choices=MOTIVO_CHOICES, default='MANTENIMIENTO',
                              verbose_name="Motivo")
    notas = models.TextField(blank=True, verbose_name="Notas internas",
                             help_text="Solo las ve el equipo; nunca se muestran al cliente.")
    activo = models.BooleanField(default=True, verbose_name="Activo",
                                 help_text="Desmárcalo para liberar las fechas (el registro se conserva).")

    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bloqueos_creados', verbose_name="Creado por",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bloqueos_actualizados', verbose_name="Actualizado por",
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Bloqueo de fecha"
        verbose_name_plural = "Bloqueos"
        ordering = ['-fecha_inicio']

    def __str__(self):
        return f"{self.get_motivo_display()} — {self.periodo_display()}"

    def periodo_display(self):
        if not self.fecha_inicio:
            return ''
        if not self.fecha_fin or self.fecha_fin == self.fecha_inicio:
            return self.fecha_inicio.strftime('%d/%m/%Y')
        return f"{self.fecha_inicio.strftime('%d/%m/%Y')} al {self.fecha_fin.strftime('%d/%m/%Y')}"

    def rango_ocupado(self):
        """[inicio, fin) con fin EXCLUSIVO, igual que `Cotizacion.rango_ocupado()`."""
        return self.fecha_inicio, self.fecha_fin + timedelta(days=1)

    def clean(self):
        super().clean()
        if not (self.fecha_inicio and self.fecha_fin):
            return
        if self.fecha_fin < self.fecha_inicio:
            raise ValidationError({'fecha_fin': "«Hasta» no puede ser anterior a «Desde»."})
        if not self.activo:
            return
        # Bloquear sobre una reservación ya apartada dejaría a un cliente que
        # pagó sin su fecha: primero se mueve o cancela la cotización.
        from .disponibilidad import cotizaciones_apartadas
        choques = list(cotizaciones_apartadas(*self.rango_ocupado()).order_by('fecha_evento')[:5])
        if choques:
            folios = ', '.join(
                f"COT-{c.id:03d} ({c.fecha_evento.strftime('%d/%m/%Y')})" for c in choques
            )
            raise ValidationError(
                f"Ya hay reservaciones confirmadas en esas fechas: {folios}. "
                "Muévelas o cancélalas antes de bloquear."
            )


class Temporada(models.Model):
    """Rango de fechas etiquetado (ej. 'Temporada Alta Verano 2026').
    Se usa como condición de vigencia de descuentos por fecha de evento."""
    nombre = models.CharField(max_length=100, verbose_name="Nombre")
    fecha_inicio = models.DateField(verbose_name="Fecha inicio")
    fecha_fin = models.DateField(verbose_name="Fecha fin")
    anio = models.IntegerField(db_index=True, verbose_name="Año")
    activo = models.BooleanField(default=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Temporada"
        verbose_name_plural = "Temporadas"
        ordering = ['-anio', 'fecha_inicio']

    def clean(self):
        super().clean()
        if self.fecha_inicio and self.fecha_fin and self.fecha_fin <= self.fecha_inicio:
            raise ValidationError({'fecha_fin': 'La fecha fin debe ser posterior a la fecha inicio.'})

    def contiene(self, fecha):
        """True si la fecha cae dentro del rango de la temporada."""
        return bool(fecha and self.fecha_inicio <= fecha <= self.fecha_fin)

    def __str__(self):
        return f"{self.nombre} ({self.anio})"


class Descuento(models.Model):
    """Regla de descuento configurable (manual o automática).

    El monto real aplicado a cada cotización se registra de forma
    inmutable en DescuentoAplicado; este modelo solo define la regla.
    """
    TIPO_VALOR_CHOICES = [
        ('PORCENTAJE', 'Porcentaje (%)'),
        ('MONTO_FIJO', 'Monto fijo (MXN)'),
    ]
    MODO_CHOICES = ModoDescuento.choices

    # Tipos de servicio válidos para la condición tipos_servicio.
    # Derivados de Cotizacion.TIPO_SERVICIO_CHOICES para no duplicar los códigos.
    TIPOS_SERVICIO_VALIDOS = {codigo for codigo, _ in Cotizacion.TIPO_SERVICIO_CHOICES}

    nombre = models.CharField(max_length=120, verbose_name="Nombre")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    tipo_valor = models.CharField(
        max_length=12, choices=TIPO_VALOR_CHOICES, default='PORCENTAJE',
        verbose_name="Tipo de valor",
    )
    valor = models.DecimalField(
        max_digits=10, decimal_places=2, verbose_name="Valor",
        help_text="Si es porcentaje, entre 0 y 100. Si es monto fijo, en MXN.",
    )
    modo = models.CharField(
        max_length=12, choices=MODO_CHOICES, default='MANUAL',
        verbose_name="Modo de aplicación",
    )
    activo = models.BooleanField(default=True, verbose_name="Activo")
    es_cortesia = models.BooleanField(
        default=False, verbose_name="¿Es cortesía/regalo?",
        help_text="Marca esta regla como cortesía (evento regalado) en vez de "
                   "promoción comercial. Solo cambia cómo se reporta/filtra el "
                   "descuento, no su cálculo.",
    )

    # ── Condiciones (todas opcionales, se evalúan con AND) ──────────────
    monto_minimo = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        verbose_name="Monto mínimo (subtotal)",
        help_text="El subtotal de la cotización debe ser mayor o igual a este monto.",
    )
    fecha_inicio = models.DateField(null=True, blank=True, verbose_name="Vigencia desde")
    fecha_fin = models.DateField(null=True, blank=True, verbose_name="Vigencia hasta")
    temporada = models.ForeignKey(
        'Temporada', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='descuentos', verbose_name="Temporada",
    )
    tipos_evento = models.ManyToManyField(
        'TipoEvento', blank=True, related_name='descuentos',
        verbose_name="Tipos de evento",
    )
    tipos_servicio = models.JSONField(
        default=list, blank=True, verbose_name="Tipos de servicio",
        help_text="Lista de: EVENTO, PASADIA, HOSPEDAJE, ARRENDAMIENTO. Vacío = todos.",
    )
    productos = models.ManyToManyField(
        'Producto', blank=True, related_name='descuentos_especificos',
        verbose_name="Productos / paquetes",
        help_text="Vacío = toda la cotización. Si eliges productos o paquetes, el "
                  "descuento se calcula solo sobre esos conceptos y solo aplica si "
                  "la cotización incluye al menos uno.",
    )

    acumulable = models.BooleanField(
        default=False, verbose_name="¿Acumulable?",
        help_text="Por default NO. Si es acumulable se suma aparte del ganador no-acumulable.",
    )
    prioridad = models.PositiveIntegerField(
        default=0, verbose_name="Prioridad",
        help_text="Mayor prioridad gana entre no-acumulables en competencia.",
    )
    max_usos = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="Máximo de usos",
        help_text="Tope de ventas confirmadas con este descuento. Vacío = ilimitado. "
                  "Una cotización que nunca se confirma no gasta usos.",
    )

    # ── Auditoría ───────────────────────────────────────────────────────
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='descuentos_creados', verbose_name="Creado por",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='descuentos_actualizados', verbose_name="Actualizado por",
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Descuento"
        verbose_name_plural = "Reglas"
        ordering = ['-prioridad', 'nombre']

    def clean(self):
        super().clean()
        if self.tipo_valor == 'PORCENTAJE':
            if self.valor is None or not (Decimal('0') < self.valor <= Decimal('100')):
                raise ValidationError({'valor': 'Un porcentaje debe ser mayor que 0 y hasta 100.'})
        else:
            if self.valor is None or self.valor <= 0:
                raise ValidationError({'valor': 'El monto fijo debe ser mayor que 0.'})

        if self.fecha_inicio and self.fecha_fin and self.fecha_fin < self.fecha_inicio:
            raise ValidationError({'fecha_fin': 'La vigencia hasta no puede ser anterior a la vigencia desde.'})

        if self.tipos_servicio:
            if not isinstance(self.tipos_servicio, list):
                raise ValidationError({'tipos_servicio': 'Debe ser una lista de códigos de servicio.'})
            invalidos = [t for t in self.tipos_servicio if t not in self.TIPOS_SERVICIO_VALIDOS]
            if invalidos:
                raise ValidationError({
                    'tipos_servicio': f'Valores inválidos: {invalidos}. Usa EVENTO, PASADIA, HOSPEDAJE, ARRENDAMIENTO.'
                })

    # Una aplicación cuenta como uso solo cuando la venta se concretó: así una
    # cotización abandonada no agota una promoción de "primeros N".
    ESTADOS_QUE_CUENTAN_USO = ('CONFIRMADA', 'EJECUTADA', 'CERRADA')

    @property
    def usos(self):
        """Ventas confirmadas con este descuento activo."""
        return self.aplicaciones.filter(
            activo=True, cotizacion__estado__in=self.ESTADOS_QUE_CUENTAN_USO,
        ).count()

    def usos_disponibles(self):
        """True si aún puede aplicarse (max_usos no alcanzado)."""
        return self.max_usos is None or self.usos < self.max_usos

    def __str__(self):
        if self.tipo_valor == 'PORCENTAJE':
            return f"{self.nombre} ({self.valor}%)"
        return f"{self.nombre} (${self.valor})"


class DescuentoAplicado(models.Model):
    """Registro INMUTABLE de auditoría: un descuento aplicado a una cotización.

    Nunca se edita ni se borra. Para anular su efecto se marca activo=False
    vía DescuentoService.revertir(), que revierte el monto en la cotización.
    """
    MODO_CHOICES = ModoDescuento.choices

    cotizacion = models.ForeignKey(
        Cotizacion, on_delete=models.CASCADE,
        related_name='descuentos_aplicados', verbose_name="Cotización",
    )
    descuento = models.ForeignKey(
        Descuento, on_delete=models.PROTECT,
        related_name='aplicaciones', verbose_name="Descuento",
    )
    monto_aplicado = models.DecimalField(
        max_digits=10, decimal_places=2, verbose_name="Monto aplicado (MXN)",
    )
    porcentaje_equivalente = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
        verbose_name="% equivalente",
        help_text="Porcentaje que representa el monto sobre el subtotal, para reporting.",
    )
    modo_aplicacion = models.CharField(
        max_length=12, choices=MODO_CHOICES, verbose_name="Modo de aplicación",
    )
    aplicado_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='descuentos_aplicados', verbose_name="Aplicado por",
    )
    fecha_aplicacion = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de aplicación")
    activo = models.BooleanField(default=True, verbose_name="Activo")
    notas = models.TextField(blank=True, verbose_name="Notas")

    class Meta:
        verbose_name = "Descuento Aplicado"
        verbose_name_plural = "Aplicados"
        ordering = ['-fecha_aplicacion']

    def __str__(self):
        estado = "activo" if self.activo else "revertido"
        return f"{self.descuento.nombre} → COT-{self.cotizacion_id:03d} (${self.monto_aplicado}, {estado})"


# ==========================================
# INTEGRACIÓN OPENPAY (LINK DE PAGO + WEBHOOK)
# ==========================================
class OpenpayTransaccion(models.Model):
    """
    Registro de cada cargo creado en Openpay y cada notificación de webhook.

    Para tarjeta: se crea al momento del cargo (síncrono) y ya viene con
    procesado=True/False según la respuesta inmediata.
    Para efectivo/SPEI: se crea al momento del cargo con procesado=False
    (status='in_progress'), y el webhook lo actualiza cuando el cliente
    efectivamente paga.

    El openpay_id único también da idempotencia: Openpay reintenta el envío
    del webhook si no recibe 200 OK a tiempo, así que el mismo evento puede
    llegar repetido sin que se duplique el Pago.
    """
    openpay_id = models.CharField(max_length=100, unique=True, db_index=True, verbose_name="ID de transacción en Openpay")
    event_type = models.CharField(max_length=50, blank=True, verbose_name="Tipo de evento", help_text="ej. charge.succeeded, charge.failed")
    metodo = models.CharField(max_length=20, blank=True, verbose_name="Método", help_text="card, store o bank_account")
    estado_openpay = models.CharField(max_length=30, blank=True, verbose_name="Estado reportado por Openpay")
    monto = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    cotizacion = models.ForeignKey(
        'Cotizacion', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='transacciones_openpay',
        verbose_name='Cotización',
    )
    pago = models.OneToOneField(
        'Pago', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='transaccion_openpay'
    )
    # Un cargo de depósito en garantía no crea Pago: se registra como
    # MovimientoDeposito (Issue #318, fase 3).
    DESTINOS = [('SERVICIO', 'Pago del servicio'), ('DEPOSITO', 'Depósito en garantía')]
    destino = models.CharField(max_length=10, choices=DESTINOS, default='SERVICIO')

    referencia_pago = models.CharField(
        max_length=100, blank=True,
        verbose_name="Referencia/CLABE mostrada al cliente",
        help_text="Solo aplica a efectivo/SPEI",
    )
    autorizacion = models.CharField(
        max_length=30, blank=True,
        verbose_name="Autorización",
        help_text="Número de autorización bancaria reportado por Openpay",
    )

    payload_crudo = models.JSONField(verbose_name="JSON recibido de Openpay")
    procesado = models.BooleanField(default=False)
    error_detalle = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')

    class Meta:
        verbose_name = "Transacción Openpay"
        verbose_name_plural = "Transacciones"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.openpay_id} - {self.metodo or self.event_type} [{'procesado' if self.procesado else 'pendiente'}]"


class Contracargo(models.Model):
    """
    Contracargo (chargeback) reportado por Openpay vía webhook.

    Ciclo de vida reportado por Openpay (confirmado con soporte, caso
    CS1234019, 2026-09-22 — la nomenclatura es contraintuitiva):
      - chargeback.created  → EN_DISPUTA: se inició la investigación con el
        banco. Aún no se decide a favor de quién.
      - chargeback.accepted → PERDIDO: el banco le dio la razón al
        CLIENTE — se descontó el dinero de la cuenta del comercio.
      - chargeback.rejected → GANADO: el banco le dio la razón al
        COMERCIO — el dinero se abonó de vuelta.

    No reinventa la reversión/reactivación contable: en vez de generar
    pólizas propias, crea `Pago` normales (`tipo='REEMBOLSO'` al entrar en
    disputa, `tipo='INGRESO'` si se gana) — el signal ya existente en
    `contabilidad/signals.py::crear_poliza_pago_cliente` genera la póliza
    correcta sola, con el mismo desglose fiscal proporcional que cualquier
    otro pago. `comunicacion/signals.py` suprime el email/WhatsApp al
    cliente para estos dos Pagos (no son un reembolso de cortesía ni un
    pago nuevo real) y `facturacion/signals.py` no genera una
    `SolicitudFactura` para el de reactivación (no es una venta nueva).
    """
    ESTADOS = [
        ('EN_DISPUTA', 'En disputa'),
        ('GANADO', 'Ganado (a favor del comercio)'),
        ('PERDIDO', 'Perdido (a favor del cliente)'),
    ]

    openpay_id = models.CharField(
        max_length=100, db_index=True, verbose_name="ID reportado por Openpay",
        help_text="Identificador del contracargo tal como lo manda el webhook.",
    )
    event_type = models.CharField(max_length=50, blank=True, verbose_name="Último evento recibido")
    estado = models.CharField(max_length=15, choices=ESTADOS, default='EN_DISPUTA')

    transaccion_openpay = models.ForeignKey(
        'OpenpayTransaccion', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='contracargos', verbose_name="Transacción original",
    )
    cotizacion = models.ForeignKey(
        'Cotizacion', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='contracargos',
        verbose_name='Cotización',
    )

    pago_reversion = models.OneToOneField(
        'Pago', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='contracargo_reversion',
        help_text="Pago tipo REEMBOLSO generado automáticamente al recibirse el contracargo.",
        verbose_name='Pago de reversión',
    )
    pago_reactivacion = models.OneToOneField(
        'Pago', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='contracargo_reactivacion',
        help_text="Pago tipo INGRESO generado automáticamente si se gana la disputa.",
        verbose_name='Pago de reactivación',
    )

    monto = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    motivo = models.CharField(max_length=255, blank=True, verbose_name="Motivo reportado por Openpay")

    fecha_recibido = models.DateTimeField(auto_now_add=True)
    fecha_limite_evidencia = models.DateField(
        null=True, blank=True,
        verbose_name="Límite para enviar evidencia",
        help_text="3 días hábiles desde la notificación (chargeback.created). "
                   "Pasada esta fecha, Openpay ya no puede disputar el contracargo.",
    )
    fecha_resolucion = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de resolución')

    evidencia_enviada = models.BooleanField(
        default=False,
        help_text="Se marca sola al enviar la evidencia a soporte@openpay.mx — "
                   "con un clic desde el admin o, si nadie lo hizo a tiempo, por "
                   "el envío automático de última instancia antes del plazo "
                   "(ver comercial.services_evidencia_contracargo).",
    )
    evidencia_pdf = models.FileField(
        upload_to='contracargos/evidencia/', blank=True, null=True,
        storage=storage_privado, verbose_name="PDF de evidencia armado",
        help_text="Generado automáticamente al entrar en disputa: datos de la "
                   "transacción, la cotización, los pagos y la bitácora de "
                   "comunicación con el cliente.",
    )
    evidencia_enviada_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name="Evidencia enviada por",
        help_text="Vacío si el envío fue automático (cron de última instancia, "
                   "sin intervención manual).",
    )
    fecha_evidencia_enviada = models.DateTimeField(null=True, blank=True)
    notas = models.TextField(blank=True)
    requiere_vinculacion_manual = models.BooleanField(
        default=False,
        verbose_name="Requiere vinculación manual",
        help_text="No se pudo resolver automáticamente la cotización/transacción "
                   "original — revisar el payload crudo.",
    )

    payload_crudo = models.JSONField(verbose_name="Último JSON recibido de Openpay")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Contracargo"
        verbose_name_plural = "Contracargos"
        ordering = ['-fecha_recibido']
        indexes = [
            models.Index(fields=['openpay_id']),
            models.Index(fields=['estado', 'fecha_recibido']),
        ]

    def __str__(self):
        return f"Contracargo {self.openpay_id} [{self.get_estado_display()}]"



class ReporteTerminal(models.Model):
    """Cobro con terminal reportado por WhatsApp (Issue #428, punto 3).

    Un mensaje «terminal 5000 cot 145» del encargado o de Dirección solo deja
    una PROPUESTA; el `Pago` nace cuando el mismo teléfono toca el botón con el
    token de un solo uso (10 min). El token se guarda con HMAC, nunca en claro.
    Sin borrado: queda como evidencia de quién reportó qué.
    """
    ESTADO_CHOICES = [
        ('PROPUESTO', 'Propuesto'),
        ('CONFIRMADO', 'Confirmado'),
        ('VENCIDO', 'Vencido'),
    ]
    telefono = models.CharField(max_length=20, db_index=True, verbose_name='Teléfono')
    rol = models.CharField(max_length=10, verbose_name='Rol')
    cotizacion = models.ForeignKey(Cotizacion, on_delete=models.PROTECT, related_name='reportes_terminal',
                                   verbose_name='Cotización')
    monto = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Monto')
    token_hash = models.CharField(max_length=64, unique=True, verbose_name='Token (HMAC)')
    estado = models.CharField(max_length=10, choices=ESTADO_CHOICES, default='PROPUESTO', db_index=True,
                              verbose_name='Estado')
    vence_en = models.DateTimeField(verbose_name='Vence')
    confirmado_en = models.DateTimeField(null=True, blank=True, verbose_name='Confirmado')
    pago = models.ForeignKey(Pago, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Pago creado')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Creado por')
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Actualizado por')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado')

    class Meta:
        verbose_name = 'Reporte de terminal'
        verbose_name_plural = 'Terminal'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'Terminal {self.pk}: COT-{self.cotizacion_id:03d} ${self.monto}'


class AccionWhatsApp(models.Model):
    """Orden de Dirección por WhatsApp (Fase 2b, Issue #433): bitácora de cada
    propuesta de dinero o de bloqueo de fechas y de cómo terminó.

    Kooxi solo PROPONE; la acción se ejecuta cuando el mismo teléfono toca
    [Confirmar] con el token de un solo uso (10 min, guardado con HMAC, nunca
    en claro). Sin borrado ni edición: es evidencia de quién ordenó qué.
    """
    TIPO_CHOICES = [
        ('DEVOLUCION_DEPOSITO', 'Devolución de depósito'),
        ('DESCUENTO', 'Descuento manual'),
        ('REEMBOLSO_EXTERNO', 'Reembolso hecho fuera del sistema'),
        ('BLOQUEO_FECHAS', 'Bloqueo de fechas'),
    ]
    ESTADO_CHOICES = [
        ('PROPUESTA', 'Propuesta'),
        ('CONFIRMADA', 'Confirmada'),
        ('CANCELADA', 'Cancelada'),
        ('VENCIDA', 'Vencida'),
        ('RECHAZADA', 'Rechazada'),
        ('FALLIDA', 'Fallida'),
    ]
    telefono = models.CharField(max_length=20, db_index=True, verbose_name='Teléfono')
    rol = models.CharField(max_length=10, verbose_name='Rol')
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, db_index=True, verbose_name='Tipo')
    cotizacion = models.ForeignKey(Cotizacion, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='acciones_whatsapp', verbose_name='Cotización')
    monto = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Monto')
    parametros = models.JSONField(default=dict, blank=True, verbose_name='Parámetros')
    resumen = models.TextField(blank=True, verbose_name='Lo que se le mostró a Dirección')
    token_hash = models.CharField(max_length=64, unique=True, null=True, blank=True, verbose_name='Token (HMAC)')
    estado = models.CharField(max_length=10, choices=ESTADO_CHOICES, default='PROPUESTA', db_index=True,
                              verbose_name='Estado')
    resultado = models.TextField(blank=True, verbose_name='Resultado o motivo')
    vence_en = models.DateTimeField(null=True, blank=True, verbose_name='Vence')
    resuelta_en = models.DateTimeField(null=True, blank=True, verbose_name='Resuelta')
    pago = models.ForeignKey(Pago, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Pago creado')
    movimiento_deposito = models.ForeignKey('MovimientoDeposito', null=True, blank=True, on_delete=models.PROTECT,
                                            related_name='+', verbose_name='Movimiento de depósito')
    descuento_aplicado = models.ForeignKey('DescuentoAplicado', null=True, blank=True, on_delete=models.PROTECT,
                                           related_name='+', verbose_name='Descuento aplicado')
    bloqueo = models.ForeignKey('BloqueoFecha', null=True, blank=True, on_delete=models.PROTECT,
                                related_name='+', verbose_name='Bloqueo creado')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Creado por')
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Actualizado por')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creada')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizada')

    class Meta:
        verbose_name = 'Orden de Dirección por WhatsApp'
        verbose_name_plural = 'Órdenes'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'Orden {self.pk}: {self.get_tipo_display()}'


class SolicitudCancelacion(models.Model):
    """Solicitud de cambio de fecha o cancelación (Fase 2c, Issue #432).

    Nunca cancela por sí sola: el cliente la pide (portal o Kooxi desde su
    número registrado), verifica con un código al correo registrado y Dirección
    decide con un botón. El token de los botones y el código se guardan con
    hash, nunca en claro. Sin borrado: es la evidencia de quién pidió y quién
    aprobó qué.
    """
    TIPO_CHOICES = [('CANCELACION', 'Cancelación'), ('CAMBIO_FECHA', 'Cambio de fecha')]
    CANAL_CHOICES = [('PORTAL', 'Portal'), ('WHATSAPP', 'WhatsApp')]
    ESTADO_CHOICES = [
        ('VERIFICANDO', 'Verificando'),
        ('ANALISIS', 'Esperando a Dirección'),
        ('APROBADA', 'Aprobada'),
        ('EJECUTANDO', 'Ejecutando'),
        ('EJECUTADA', 'Ejecutada'),
        ('RECHAZADA', 'Rechazada'),
        ('CONTRAOFERTA', 'Contraoferta'),
        ('ERROR', 'Con error'),
        ('VENCIDA', 'Vencida'),
    ]
    ESTADOS_ABIERTOS = ('VERIFICANDO', 'ANALISIS', 'APROBADA', 'EJECUTANDO', 'ERROR')

    cotizacion = models.ForeignKey(Cotizacion, on_delete=models.PROTECT, related_name='solicitudes_cancelacion',
                                   verbose_name='Cotización')
    tipo = models.CharField(max_length=12, choices=TIPO_CHOICES, verbose_name='Tipo')
    canal = models.CharField(max_length=10, choices=CANAL_CHOICES, verbose_name='Canal')
    telefono = models.CharField(max_length=20, blank=True, verbose_name='Teléfono del solicitante')
    motivo = models.CharField(max_length=500, blank=True, verbose_name='Motivo')
    fecha_nueva = models.DateField(null=True, blank=True, verbose_name='Fecha nueva')
    fuerza_mayor = models.BooleanField(default=False, verbose_name='Caso fortuito o fuerza mayor documentado')
    estado = models.CharField(max_length=12, choices=ESTADO_CHOICES, default='VERIFICANDO', db_index=True,
                              verbose_name='Estado')

    codigo_hash = models.CharField(max_length=128, blank=True, verbose_name='Hash del código')
    codigo_enviado_en = models.DateTimeField(null=True, blank=True, verbose_name='Código enviado el')
    codigo_destino = models.CharField(max_length=200, blank=True, verbose_name='Destino del código')
    intentos = models.PositiveSmallIntegerField(default=0, verbose_name='Intentos fallidos')
    bloqueada_hasta = models.DateTimeField(null=True, blank=True, verbose_name='Bloqueada hasta')
    verificada_en = models.DateTimeField(null=True, blank=True, verbose_name='Verificada el')

    analisis = models.JSONField(default=dict, blank=True, verbose_name='Análisis')
    monto_reembolso = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'),
                                          verbose_name='Reembolso propuesto')
    token_hash = models.CharField(max_length=64, blank=True, db_index=True, verbose_name='Token (HMAC)')
    token_vence_en = models.DateTimeField(null=True, blank=True, verbose_name='Token vence')

    resuelta_en = models.DateTimeField(null=True, blank=True, verbose_name='Resuelta el')
    resuelta_por = models.CharField(max_length=60, blank=True, verbose_name='Resuelta por')
    detalle_ejecucion = models.TextField(blank=True, verbose_name='Detalle de la ejecución')

    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Creado por')
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Actualizado por')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado')

    class Meta:
        verbose_name = 'Solicitud de cancelación'
        verbose_name_plural = 'Cancelaciones'
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['cotizacion'], name='una_solicitud_cancelacion_abierta',
                condition=models.Q(estado__in=('VERIFICANDO', 'ANALISIS', 'APROBADA', 'EJECUTANDO', 'ERROR')),
            ),
        ]

    def __str__(self):
        return f'{self.get_tipo_display()} de COT-{self.cotizacion_id:03d}'


class CatalogoPDF(models.Model):
    """El PDF vigente del catálogo de un servicio (Issue #563, Fase 3).

    Lo escribe solo `generar_catalogo_pdf` (programador, fuera de toda petición
    web); `/catalogo/descargar/<servicio>/` redirige a `archivo`, una ruta que
    guarda el servidor, nunca una que mande el visitante. `huella` resume los
    datos y el diseño: si no cambian, no se vuelve a generar.
    """
    SERVICIOS = [('EVENTO', 'Eventos'), ('PASADIA', 'Pasadía')]

    servicio = models.CharField(max_length=10, choices=SERVICIOS, unique=True, verbose_name='Servicio')
    archivo = models.CharField(max_length=255, verbose_name='Archivo')
    anterior = models.CharField(max_length=255, blank=True, verbose_name='Archivo anterior')
    huella = models.CharField(max_length=64, verbose_name='Huella')
    tamano = models.PositiveIntegerField(default=0, verbose_name='Tamaño (bytes)')
    generado_en = models.DateTimeField(verbose_name='Generado el')

    class Meta:
        verbose_name = 'PDF del catálogo'
        verbose_name_plural = 'Catálogos'

    def __str__(self):
        return f'Catálogo {self.get_servicio_display()} ({self.generado_en:%d/%m/%Y %H:%M})'
