"""
Modelos del Módulo de Contabilidad
==================================
Sistema de contabilidad con partida doble, catálogo SAT 2024,
múltiples unidades de negocio y conciliación bancaria.

ERP Quinta Ko'ox Tanil
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum
from django.utils import timezone

from core_erp.storages_qkt import storage_privado
from facturacion.choices import RegimenFiscal

# Catálogo de régimenes fiscales SAT: fuente única en facturacion.choices.RegimenFiscal
# (antes había una copia local que había divergido: le faltaban los códigos
# 609/628/629/630 y difería en 4 etiquetas respecto al catálogo de facturación).
REGIMEN_FISCAL_SAT_CHOICES = RegimenFiscal.choices


# ==========================================
# 1. CATÁLOGO DE CUENTAS (SAT 2024)
# ==========================================

class CuentaContable(models.Model):
    """
    Catálogo de cuentas contables basado en el código agrupador SAT 2024.
    Estructura jerárquica: 1 dígito = rubro, 2 = grupo, 3+ = cuenta/subcuenta.
    """
    NATURALEZA_CHOICES = [
        ('D', 'Deudora'),
        ('A', 'Acreedora'),
    ]

    TIPO_CHOICES = [
        ('ACTIVO', '1 - Activo'),
        ('PASIVO', '2 - Pasivo'),
        ('CAPITAL', '3 - Capital'),
        ('INGRESO', '4 - Ingresos'),
        ('COSTO', '5 - Costos'),
        ('GASTO', '6 - Gastos'),
        ('ORDEN', '8 - Cuentas de orden'),
    ]

    codigo_sat = models.CharField(
        max_length=20,
        unique=True,
        verbose_name="Código SAT",
        help_text="Código agrupador SAT (ej: 102.01)"
    )
    nombre = models.CharField(max_length=200, verbose_name="Nombre de la cuenta")
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, verbose_name="Tipo")
    naturaleza = models.CharField(
        max_length=1,
        choices=NATURALEZA_CHOICES,
        verbose_name="Naturaleza",
        help_text="D=Deudora (aumenta con cargo), A=Acreedora (aumenta con abono)"
    )
    nivel = models.PositiveSmallIntegerField(
        default=1,
        verbose_name="Nivel jerárquico",
        help_text="1=Rubro, 2=Grupo, 3=Cuenta, 4+=Subcuenta"
    )
    padre = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='subcuentas',
        verbose_name="Cuenta padre"
    )
    permite_movimientos = models.BooleanField(
        default=True,
        verbose_name="¿Permite movimientos?",
        help_text="False para cuentas de acumulación (solo totalizan subcuentas)"
    )
    activa = models.BooleanField(default=True, verbose_name="Activa")

    # Metadatos
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Cuenta contable"
        verbose_name_plural = "Catálogo"
        ordering = ['codigo_sat']
        indexes = [
            models.Index(fields=['codigo_sat']),
            models.Index(fields=['tipo', 'activa']),
        ]

    def __str__(self):
        return f"{self.codigo_sat} - {self.nombre}"

    def clean(self):
        if self.padre and self.padre == self:
            raise ValidationError("Una cuenta no puede ser su propio padre.")

    @property
    def saldo_actual(self):
        """Calcula el saldo actual de la cuenta (debe - haber o viceversa según naturaleza)."""
        movimientos = self.movimientos.filter(
            poliza__estado='APLICADA'
        ).aggregate(
            total_debe=Sum('debe'),
            total_haber=Sum('haber')
        )
        debe = movimientos['total_debe'] or Decimal('0.00')
        haber = movimientos['total_haber'] or Decimal('0.00')

        if self.naturaleza == 'D':
            return debe - haber
        else:
            return haber - debe


# ==========================================
# 2. UNIDADES DE NEGOCIO (CENTROS DE COSTO)
# ==========================================

class UnidadNegocio(models.Model):
    """
    Permite separar la contabilidad por línea de negocio.
    Útil para reportes de rentabilidad por segmento.
    """
    clave = models.CharField(
        max_length=20,
        unique=True,
        verbose_name="Clave",
        help_text="Identificador corto (ej: QUINTA)"
    )
    nombre = models.CharField(max_length=100, verbose_name="Nombre")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    regimen_fiscal = models.CharField(
        max_length=3,
        choices=REGIMEN_FISCAL_SAT_CHOICES,
        default='612',
        verbose_name="Régimen fiscal SAT"
    )
    activa = models.BooleanField(default=True)
    rfc = models.CharField(max_length=13, blank=True, verbose_name="RFC")
    razon_social = models.CharField(max_length=500, blank=True, verbose_name="Razón Social")

    class Meta:
        verbose_name = "Unidad de negocio"
        verbose_name_plural = "Unidades"
        ordering = ['clave']

    def __str__(self):
        return f"{self.clave} - {self.nombre}"


# ==========================================
# 3. CUENTAS BANCARIAS
# ==========================================

class CuentaBancaria(models.Model):
    """
    Cuentas bancarias de la empresa para control de saldos y conciliación.
    Cada cuenta bancaria se liga a una cuenta contable de Bancos (102.xx).
    """
    nombre = models.CharField(
        max_length=100,
        verbose_name="Nombre descriptivo",
        help_text="Ej: BBVA Principal, Santander Nómina"
    )
    banco = models.CharField(max_length=50, verbose_name="Banco")
    numero_cuenta = models.CharField(max_length=20, blank=True, verbose_name="Número de cuenta")
    clabe = models.CharField(
        max_length=18,
        unique=True,
        verbose_name="CLABE interbancaria"
    )
    cuenta_contable = models.OneToOneField(
        CuentaContable,
        on_delete=models.PROTECT,
        related_name='cuenta_bancaria',
        verbose_name="Cuenta contable",
        help_text="Debe ser una subcuenta de Bancos (102.xx)",
        null=True,
        blank=True
    )
    unidad_negocio = models.ForeignKey(
        UnidadNegocio,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Unidad de negocio",
        help_text="Si la cuenta es exclusiva de una unidad"
    )
    saldo_inicial = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Saldo inicial",
        help_text="Saldo al momento de dar de alta la cuenta"
    )
    fecha_saldo_inicial = models.DateField(
        null=True,
        blank=True,
        verbose_name="Fecha del saldo inicial"
    )
    activa = models.BooleanField(default=True)
    ROLES = [('AMBOS', 'Ingresos y egresos'), ('COBRO', 'Ingresos'), ('PAGO', 'Egresos')]
    rol = models.CharField(
        max_length=5, choices=ROLES, default='AMBOS', verbose_name="Uso por defecto",
        help_text="Es una preferencia, no una restricción: cualquier cuenta puede recibir o pagar. "
                  "Solo decide a qué cuenta se asignan por defecto los pagos nuevos; el estado de "
                  "cuenta del banco manda y corrige la cuenta si fue otra.")
    password_estado_cifrada = models.BinaryField(
        null=True, blank=True, editable=False, verbose_name="Contraseña del estado de cuenta",
        help_text="Cifrada con Fernet (la llave de la e.firma). Solo se escribe desde el admin, por un "
                  "superusuario; nunca se vuelve a mostrar.")

    # Metadatos
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Cuenta bancaria"
        verbose_name_plural = "Bancos"
        ordering = ['banco', 'nombre']

    def __str__(self):
        return f"{self.banco} - {self.nombre}"

    @classmethod
    def pagadora(cls, unidad_id):
        """Cuenta desde la que se paga por defecto en una unidad: la única activa con rol PAGO;
        si no hay ninguna PAGO, la única activa (una sola cuenta = comportamiento de siempre);
        con ambigüedad, None (nunca se adivina). Se cuentan todas las activas, aunque alguna no
        tenga cuenta contable; solo la elegida debe poder asentar."""
        if not unidad_id:
            return None
        activas = list(cls.objects.filter(unidad_negocio_id=unidad_id, activa=True))
        pago = [c for c in activas if c.rol == 'PAGO']
        if pago:
            elegida = pago[0] if len(pago) == 1 else None
        else:
            elegida = activas[0] if len(activas) == 1 else None
        return elegida if elegida and elegida.cuenta_contable_id else None

    def operaba_en(self, anio, mes):
        """¿La cuenta ya existía en ese mes? Usa la fecha del saldo inicial (su apertura) y, si no la tiene,
        la de alta; es verdadera si esa fecha es menor o igual al último día del mes."""
        import calendar
        from datetime import date

        from django.utils import timezone
        desde = self.fecha_saldo_inicial
        if desde is None and self.created_at:
            desde = timezone.localtime(self.created_at).date()
        return desde is None or desde <= date(anio, mes, calendar.monthrange(anio, mes)[1])

    @property
    def saldo_actual(self):
        """Calcula saldo actual: inicial + movimientos contables."""
        if not self.cuenta_contable:
            return self.saldo_inicial
        return self.saldo_inicial + self.cuenta_contable.saldo_actual

    def saldo_a_fecha(self, fecha):
        """
        Saldo según libros considerando solo pólizas aplicadas con fecha <= fecha dada.
        Necesario para conciliar un mes específico sin que movimientos posteriores
        (ya capturados en el sistema pero de meses futuros) contaminen el cálculo.
        """
        if not self.cuenta_contable:
            return self.saldo_inicial
        movimientos = self.cuenta_contable.movimientos.filter(
            poliza__estado='APLICADA',
            poliza__fecha__lte=fecha,
        ).aggregate(total_debe=Sum('debe'), total_haber=Sum('haber'))
        debe = movimientos['total_debe'] or Decimal('0.00')
        haber = movimientos['total_haber'] or Decimal('0.00')
        if self.cuenta_contable.naturaleza == 'D':
            return self.saldo_inicial + (debe - haber)
        else:
            return self.saldo_inicial + (haber - debe)


# ==========================================
# 4. PÓLIZAS CONTABLES
# ==========================================

class Poliza(models.Model):
    """
    Encabezado de póliza contable.
    Agrupa movimientos que deben cuadrar (suma debe = suma haber).
    """
    TIPO_CHOICES = [
        ('I', 'Ingreso'),
        ('E', 'Egreso'),
        ('D', 'Diario'),
    ]

    ESTADO_CHOICES = [
        ('BORRADOR', 'Borrador'),
        ('APLICADA', 'Aplicada'),
        ('CANCELADA', 'Cancelada'),
    ]

    ORIGEN_CHOICES = [
        ('MANUAL', 'Captura manual'),
        ('PAGO_CLIENTE', 'Pago de cliente'),
        ('COMPRA', 'Compra/Gasto'),
        ('NOMINA', 'Nómina'),
        ('COMISION_OPENPAY', 'Comisión Openpay'),
        ('COMISION_TPV', 'Comisión terminal (TPV)'),
        ('DEPOSITO_GARANTIA', 'Depósito en garantía'),
        ('BANCO', 'Movimiento bancario (regla de conciliación)'),
        ('AJUSTE', 'Ajuste contable'),
        ('APERTURA', 'Saldo de apertura'),
        ('COMISION_VENTAS', 'Comisiones y pagos a ventas'),
        ('ARQUEO', 'Arqueo de caja'),
        ('IMPUESTOS', 'Pago de impuestos'),
    ]

    tipo = models.CharField(
        max_length=1,
        choices=TIPO_CHOICES,
        verbose_name="Tipo de póliza"
    )
    folio = models.PositiveIntegerField(verbose_name="Folio")
    fecha = models.DateField(verbose_name="Fecha de póliza")
    concepto = models.CharField(max_length=500, verbose_name="Concepto")

    unidad_negocio = models.ForeignKey(
        UnidadNegocio,
        on_delete=models.PROTECT,
        verbose_name="Unidad de negocio"
    )

    estado = models.CharField(
        max_length=10,
        choices=ESTADO_CHOICES,
        default='BORRADOR',
        verbose_name="Estado"
    )
    origen = models.CharField(
        max_length=20,
        choices=ORIGEN_CHOICES,
        default='MANUAL',
        verbose_name="Origen"
    )

    # Referencias opcionales a documentos origen
    content_type = models.ForeignKey(
        'contenttypes.ContentType',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Tipo de documento origen"
    )
    object_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="ID del documento origen"
    )

    # Auditoría
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='polizas_creadas',
        verbose_name="Creado por"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')
    cancelada_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='polizas_canceladas',
        verbose_name="Cancelada por"
    )
    fecha_cancelacion = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de cancelación')
    motivo_cancelacion = models.TextField(blank=True, verbose_name="Motivo de cancelación")
    aplicada_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='polizas_aplicadas',
        verbose_name="Aplicada por",
        help_text="Quién autorizó el paso de borrador a definitiva."
    )
    fecha_aplicacion = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de aplicación')

    class Meta:
        verbose_name = "Póliza contable"
        verbose_name_plural = "Pólizas"
        ordering = ['-fecha', '-folio']
        indexes = [
            models.Index(fields=['fecha', 'tipo']),
            models.Index(fields=['estado']),
            models.Index(fields=['unidad_negocio', 'fecha']),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()}-{self.folio} | {self.fecha} | {self.concepto[:50]}"

    @property
    def total_debe(self):
        if not self.pk:
            # Una póliza sin guardar no puede tener movimientos todavía (el
            # inline de Movimientos se guarda después, ya con FK a esta
            # póliza) — acceder a self.movimientos antes de eso lanza
            # ValueError, no hay nada que sumar.
            return Decimal('0.00')
        return self.movimientos.aggregate(t=Sum('debe'))['t'] or Decimal('0.00')

    @property
    def total_haber(self):
        if not self.pk:
            return Decimal('0.00')
        return self.movimientos.aggregate(t=Sum('haber'))['t'] or Decimal('0.00')

    @property
    def esta_cuadrada(self):
        """Verifica que la póliza cuadre (debe = haber)."""
        return abs(self.total_debe - self.total_haber) < Decimal('0.01')

    def clean(self):
        if self.estado == 'APLICADA' and not self.esta_cuadrada:
            raise ValidationError(
                f"La póliza no cuadra. Debe: ${self.total_debe}, Haber: ${self.total_haber}"
            )

    @property
    def requiere_autorizacion_direccion(self):
        """Las pólizas de regularización de saldos mueven el histórico contra
        una cuenta de ajuste, sin operación real detrás. No las aplica quien
        concilia: las autoriza Dirección (`is_superuser`, el mismo criterio que
        el resto del ERP — ver `crear_grupos_permisos`)."""
        return self.origen == 'APERTURA'

    def aplicar(self, usuario):
        """Aplica la póliza (la hace definitiva)."""
        if not self.esta_cuadrada:
            raise ValidationError("No se puede aplicar una póliza que no cuadra.")
        if self.estado != 'BORRADOR':
            raise ValidationError("Solo se pueden aplicar pólizas en borrador.")
        self.estado = 'APLICADA'
        self.aplicada_por = usuario
        self.fecha_aplicacion = timezone.now()
        self.save()

    def cancelar(self, usuario, motivo):
        """Cancela la póliza con motivo y usuario."""
        if self.estado == 'CANCELADA':
            raise ValidationError("La póliza ya está cancelada.")
        self.estado = 'CANCELADA'
        self.cancelada_por = usuario
        self.fecha_cancelacion = timezone.now()
        self.motivo_cancelacion = motivo
        self.save()

    @classmethod
    def siguiente_folio(cls, tipo, fecha):
        """Obtiene el siguiente folio disponible para el tipo y mes."""
        ultimo = cls.objects.filter(
            tipo=tipo,
            fecha__year=fecha.year,
            fecha__month=fecha.month
        ).aggregate(max_folio=models.Max('folio'))['max_folio']
        return (ultimo or 0) + 1


# ==========================================
# 5. MOVIMIENTOS CONTABLES (LÍNEAS DE PÓLIZA)
# ==========================================

class MovimientoContable(models.Model):
    """
    Línea individual de una póliza.
    Cada movimiento afecta una cuenta con cargo (debe) o abono (haber).
    """
    poliza = models.ForeignKey(
        Poliza,
        on_delete=models.CASCADE,
        related_name='movimientos',
        verbose_name="Póliza"
    )
    cuenta = models.ForeignKey(
        CuentaContable,
        on_delete=models.PROTECT,
        related_name='movimientos',
        verbose_name="Cuenta contable"
    )
    concepto = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Concepto del movimiento",
        help_text="Detalle adicional (opcional si es igual al de la póliza)"
    )
    debe = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Debe (Cargo)"
    )
    haber = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Haber (Abono)"
    )
    referencia = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Referencia",
        help_text="Número de cheque, transferencia, factura, etc."
    )

    class Meta:
        verbose_name = "Movimiento contable"
        verbose_name_plural = "Movimientos"
        ordering = ['id']
        indexes = [
            models.Index(fields=['cuenta', 'poliza']),
        ]

    def __str__(self):
        """Etiqueta identificable de un renglón de póliza.

        Es la que ve quien concilia en el buscador de asientos del estado de
        cuenta, así que tiene que distinguir dos asientos del mismo importe:
        lleva folio, fecha y concepto además del monto y la cuenta. Antes era
        solo `"{tipo} ${monto} → {codigo_sat}"` y con varias pólizas del mismo
        importe el único discriminante visible era la cuenta del catálogo SAT.
        """
        tipo = "Cargo" if self.debe > 0 else "Abono"
        monto = self.debe if self.debe > 0 else self.haber
        partes = []
        if self.poliza_id:
            partes.append(f"{self.poliza.tipo}-{str(self.poliza.folio).zfill(4)}")
            partes.append(self.poliza.fecha.strftime('%d/%m/%Y'))
        partes.append(f"{tipo} ${monto:,.2f}")
        partes.append(self.cuenta.codigo_sat)
        concepto = (self.concepto or '').strip()
        if not concepto and self.poliza_id:
            concepto = (self.poliza.concepto or '').strip()
        if concepto:
            partes.append(concepto if len(concepto) <= 60 else concepto[:57] + '...')
        return ' · '.join(partes)

    def clean(self):
        if self.debe > 0 and self.haber > 0:
            raise ValidationError("Un movimiento no puede tener cargo y abono simultáneamente.")
        if self.debe == 0 and self.haber == 0:
            raise ValidationError("El movimiento debe tener un monto en debe o haber.")
        if not self.cuenta.permite_movimientos:
            raise ValidationError(f"La cuenta {self.cuenta} no permite movimientos directos.")


class PolizaEliminada(models.Model):
    """Bitácora de pólizas borradas por Dirección (excepción explícita a la
    soft-deactivation). Guarda una foto completa de la póliza y sus
    movimientos al momento de borrarla; es inmutable desde el admin."""
    tipo = models.CharField(max_length=1, verbose_name="Tipo de póliza")
    folio = models.PositiveIntegerField(verbose_name="Folio")
    fecha = models.DateField(verbose_name="Fecha de póliza")
    concepto = models.CharField(max_length=500, verbose_name="Concepto")
    origen = models.CharField(max_length=20, verbose_name="Origen")
    estado = models.CharField(max_length=10, verbose_name="Estado al borrarse")
    total = models.DecimalField(max_digits=14, decimal_places=2, verbose_name="Total (debe)")
    detalle = models.JSONField(verbose_name="Detalle", help_text="Póliza y movimientos tal como estaban.")
    motivo = models.TextField(verbose_name="Motivo")
    eliminada_por = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name='polizas_eliminadas', verbose_name="Eliminada por",
    )
    eliminada_el = models.DateTimeField(auto_now_add=True, verbose_name="Eliminada el")

    class Meta:
        verbose_name = "Póliza eliminada"
        verbose_name_plural = "Eliminadas"
        ordering = ['-eliminada_el']

    def __str__(self):
        return f"{self.tipo}-{str(self.folio).zfill(4)} | {self.fecha} | {self.concepto[:50]}"


# ==========================================
# 6. CONCILIACIÓN BANCARIA
# ==========================================

class ConciliacionBancaria(models.Model):
    """
    Conciliación mensual entre el saldo del banco y el saldo en libros.

    La conciliación es **del periodo del estado de cuenta**, no del histórico
    completo de la cuenta: `diferencia_arrastrada` absorbe lo que ya venía
    descuadrado antes de la fecha de inicio del periodo, para que `diferencia`
    señale únicamente lo que está mal en este estado de cuenta. Sin esa
    separación, el saldo de libros (que `saldo_a_fecha()` acumula desde el
    origen de la cuenta) se compara contra el saldo puntual de un solo estado
    de cuenta y arrastra a la diferencia toda póliza anterior al primer estado
    de cuenta cargado.
    """
    ESTADO_CHOICES = [
        ('PENDIENTE', 'Pendiente'),
        ('EN_PROCESO', 'En proceso'),
        ('CONCILIADA', 'Conciliada'),
    ]

    cuenta_bancaria = models.ForeignKey(
        CuentaBancaria,
        on_delete=models.PROTECT,
        related_name='conciliaciones',
        verbose_name="Cuenta bancaria"
    )
    mes = models.PositiveSmallIntegerField(verbose_name="Mes")
    anio = models.PositiveSmallIntegerField(verbose_name="Año")

    saldo_segun_banco = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Saldo según estado de cuenta"
    )
    saldo_segun_libros = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Saldo según libros"
    )

    # Partidas en conciliación
    cargos_banco_no_registrados = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Cargos del banco no registrados",
        help_text="Comisiones, intereses cobrados, etc."
    )
    abonos_banco_no_registrados = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Abonos del banco no registrados",
        help_text="Intereses ganados, depósitos no identificados"
    )
    cargos_empresa_no_cobrados = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Salidas registradas que el banco no ha cobrado",
        help_text="Pagos ya asentados en pólizas (cheques, transferencias) que "
                  "todavía no aparecen en el estado de cuenta."
    )
    abonos_empresa_no_abonados = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Depósitos en tránsito",
        help_text="Cobros ya asentados en pólizas que el banco todavía no acredita."
    )

    diferencia_arrastrada = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Diferencia arrastrada de periodos anteriores",
        help_text="Distancia que ya existía entre libros y banco ANTES del primer "
                  "día de este estado de cuenta. No se origina en este periodo: "
                  "viene de pólizas anteriores al primer estado de cuenta cargado "
                  "o de asientos sobre la cuenta de bancos sin respaldo bancario."
    )
    fecha_inicio_periodo = models.DateField(
        null=True,
        blank=True,
        verbose_name="Primer día conciliado",
        help_text="Fecha del primer movimiento del estado de cuenta."
    )
    fecha_corte = models.DateField(
        null=True,
        blank=True,
        verbose_name="Fecha de corte",
        help_text="Fecha de corte impresa por el banco, que es la usada para "
                  "calcular el saldo según libros. No es necesariamente el "
                  "último día del mes: distintas cuentas BBVA cortan en días "
                  "distintos."
    )

    diferencia = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Diferencia del periodo"
    )
    estado = models.CharField(
        max_length=15,
        choices=ESTADO_CHOICES,
        default='PENDIENTE'
    )
    notas = models.TextField(blank=True, verbose_name="Notas")

    # Auditoría
    conciliada_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Conciliada por"
    )
    fecha_conciliacion = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de conciliación')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Conciliación bancaria"
        verbose_name_plural = "Conciliaciones"
        unique_together = ['cuenta_bancaria', 'mes', 'anio']
        ordering = ['-anio', '-mes']

    def __str__(self):
        return f"{self.cuenta_bancaria} - {self.mes:02d}/{self.anio}"

    @property
    def saldo_libros_ajustado(self):
        """Saldo de libros llevado a la realidad del banco: se le quita el
        descuadre heredado y se le aplican los movimientos que el banco ya
        registró y las pólizas todavía no."""
        return (
            self.saldo_segun_libros
            - self.diferencia_arrastrada
            - self.cargos_banco_no_registrados
            + self.abonos_banco_no_registrados
        )

    @property
    def saldo_banco_ajustado(self):
        """Saldo del banco llevado a la realidad de los libros: se le aplican
        los movimientos que las pólizas ya registraron y el banco todavía no.

        Los depósitos en tránsito SUMAN al banco (el dinero ya se registró en
        libros y el banco aún no lo acredita) y las salidas no cobradas RESTAN.
        Hasta este cambio los dos signos estaban invertidos; nunca se notó
        porque ningún código llenaba esas dos partidas y siempre valían cero.
        """
        return (
            self.saldo_segun_banco
            + self.abonos_empresa_no_abonados
            - self.cargos_empresa_no_cobrados
        )

    def calcular_diferencia(self):
        """
        Calcula la diferencia del periodo entre saldo banco y saldo libros,
        ambos ajustados. Si es 0, la conciliación cuadra.
        """
        self.diferencia = self.saldo_libros_ajustado - self.saldo_banco_ajustado
        return self.diferencia

    @property
    def cuadra(self):
        return abs(self.diferencia) < Decimal('0.01')

    def save(self, *args, **kwargs):
        self.calcular_diferencia()
        super().save(*args, **kwargs)


# ==========================================
# 7. CONFIGURACIÓN DE CUENTAS POR MÓDULO
# ==========================================

class ConfiguracionContable(models.Model):
    """
    Mapeo de cuentas contables por defecto para cada tipo de operación.
    Permite configurar qué cuentas usar en las pólizas automáticas.
    """
    OPERACION_CHOICES = [
        # ═══════════════════════════════════════════
        # COMERCIAL - INGRESOS
        # ═══════════════════════════════════════════
        ('PAGO_CLIENTE_EFECTIVO', 'Pago cliente - Efectivo'),
        ('PAGO_CLIENTE_TRANSFERENCIA', 'Pago cliente - Transferencia'),
        ('PAGO_CLIENTE_TARJETA', 'Pago cliente - Tarjeta'),
        ('INGRESO_EVENTOS', 'Ingreso por eventos'),
        ('IVA_TRASLADADO', 'IVA trasladado'),
        ('ANTICIPO_CLIENTES', 'Anticipo de clientes'),
        ('ISR_RETENIDO_CLIENTES', 'ISR retenido por clientes'),
        ('OTROS_INGRESOS_CLIENTE', 'Otros ingresos de cliente (propinas, comisiones, etc.)'),
        ('DEPOSITOS_GARANTIA', 'Depósitos en garantía de clientes'),

        # ═══════════════════════════════════════════
        # HOSPEDAJE DIRECTO
        # ═══════════════════════════════════════════
        ('IMPUESTO_HOSPEDAJE', 'Impuesto al hospedaje'),

        # ═══════════════════════════════════════════
        # COMPRAS/GASTOS - GENERALES
        # ═══════════════════════════════════════════
        ('PROVEEDORES', 'Proveedores'),
        ('IVA_ACREDITABLE', 'IVA acreditable'),
        ('ISR_RETENIDO_PROVEEDORES', 'ISR retenido a proveedores (por enterar)'),
        ('IVA_RETENIDO_PROVEEDORES', 'IVA retenido a proveedores (por enterar)'),
        ('PAGOS_PROVISIONALES_ISR', 'Pagos provisionales de ISR (RESICO, acreditables en la anual)'),
        ('GASTOS_GENERALES', 'Gastos por clasificar (compras sin categoría)'),

        # ═══════════════════════════════════════════
        # COMPRAS/GASTOS - POR CATEGORÍA
        # ═══════════════════════════════════════════
        ('GASTO_INSUMOS', 'Costo - Insumos para eventos'),
        ('GASTO_SERVICIOS', 'Gastos - Servicios (agua, luz, internet)'),
        ('GASTO_MANTENIMIENTO', 'Gastos - Mantenimiento y reparaciones'),
        ('GASTO_PUBLICIDAD', 'Gastos - Publicidad y marketing'),
        ('GASTO_EQUIPO', 'Gastos - Equipo y mobiliario'),
        ('GASTO_VEHICULOS', 'Gastos - Vehículos y combustible'),
        ('GASTO_OFICINA', 'Gastos - Oficina y papelería'),
        ('GASTO_IMPUESTOS', 'Gastos - Impuestos y derechos'),
        ('GASTO_SEGUROS', 'Gastos - Seguros y fianzas'),
        ('GASTO_BANCARIOS', 'Gastos financieros - Comisiones bancarias y de cobro'),
        ('COMISIONES_POR_COMPROBAR', 'Comisiones Openpay por comprobar'),
        # Una operación por categoría (`contabilidad.categorias_gasto`)
        ('COSTO_ALIMENTOS', 'Costo - Alimentos'),
        ('GASTOS_BEBIDAS', 'Costo - Bebidas'),
        ('GASTOS_NOMINA_EXT', 'Costo - Staff externo de eventos'),
        ('COSTO_RENTA_EVENTOS', 'Costo - Renta de mobiliario y equipo para eventos'),
        ('COSTO_SERVICIOS_EVENTOS', 'Costo - Servicios subcontratados para eventos'),
        ('COSTO_PERSONAL_EVENTOS', 'Costo - Personal eventual de eventos'),
        ('COSTO_CUOTAS_EVENTOS', 'Costo - Cuotas e impuestos del personal eventual'),
        ('GASTO_LUZ', 'Gastos - Energía eléctrica'),
        ('GASTO_AGUA', 'Gastos - Agua'),
        ('GASTO_GAS', 'Gastos - Gas'),
        ('GASTO_TELEFONO', 'Gastos - Teléfono e internet'),
        ('GASTO_JARDINERIA', 'Gastos - Jardinería'),
        ('GASTO_LIMPIEZA', 'Gastos - Limpieza'),
        ('GASTO_SEGURIDAD', 'Gastos - Vigilancia y sistemas de seguridad'),
        ('GASTO_HONORARIOS', 'Gastos - Honorarios profesionales'),
        ('GASTO_CONTABLES', 'Gastos - Servicios contables'),
        ('GASTO_SOFTWARE', 'Gastos - Software y suscripciones'),
        ('GASTO_FOTOGRAFIA', 'Gastos - Fotografía y video'),
        ('GASTO_OTROS', 'Gastos - Otros gastos'),
        ('ACTIVO_MOBILIARIO', 'Activo fijo - Mobiliario y equipo'),
        ('ACTIVO_CONSTRUCCIONES', 'Activo fijo - Construcciones y mejoras al inmueble'),
        # Compras sin CFDI: subcuenta no deducible de su grupo
        ('NO_DEDUCIBLE_COSTO', 'No deducible - Costo'),
        ('NO_DEDUCIBLE_OPERACION', 'No deducible - Gastos de operación'),
        ('NO_DEDUCIBLE_VENTA', 'No deducible - Gastos de venta'),
        ('NO_DEDUCIBLE_FINANCIERO', 'No deducible - Gastos financieros'),
        ('NO_DEDUCIBLE_OTROS', 'No deducible - Otros gastos'),
        ('COMISIONES_VENTA', 'No deducible - Comisiones y pagos a ventas'),

        # ═══════════════════════════════════════════
        # NÓMINA
        # ═══════════════════════════════════════════
        ('SUELDOS_SALARIOS', 'Sueldos y salarios'),
        ('IMSS_PATRONAL', 'IMSS patronal'),

        # ═══════════════════════════════════════════
        # BANCOS Y CAJA
        # ═══════════════════════════════════════════
        ('BANCO_PRINCIPAL', 'Banco principal'),
        ('BANCO_SECUNDARIO', 'Banco secundario'),
        ('CAJA', 'Caja'),
        ('FALTANTES_CAJA', 'No deducible - Faltantes de caja'),
        ('SOBRANTES_CAJA', 'Otros ingresos - Sobrantes de caja'),

        # ═══════════════════════════════════════════
        # REGULARIZACIÓN / APERTURA
        # ═══════════════════════════════════════════
        ('AJUSTE_APERTURA', 'Ajuste de apertura / resultados de ejercicios anteriores'),

        # ═══════════════════════════════════════════
        # MOVIMIENTOS BANCARIOS SIN DOCUMENTO (reglas de conciliación)
        # ═══════════════════════════════════════════
        ('RETIROS_DUENO', 'Retiros del dueño (traspasos a cuentas propias)'),
        ('APORTACIONES_DUENO', 'Aportaciones del dueño (traspasos desde cuentas propias)'),
        ('INVERSIONES', 'Inversiones (dinero enviado a o recuperado de una inversión)'),
        ('GASTO_NO_DEDUCIBLE', 'No deducible - Gastos de administración (sin CFDI)'),
        ('PARTIDAS_POR_IDENTIFICAR', 'Partidas bancarias por identificar'),
        ('TRASPASOS_EN_TRANSITO', 'Traspasos entre cuentas propias (en tránsito)'),
    ]

    operacion = models.CharField(
        max_length=50,
        choices=OPERACION_CHOICES,
        unique=True,
        verbose_name="Tipo de operación"
    )
    cuenta = models.ForeignKey(
        CuentaContable,
        on_delete=models.PROTECT,
        verbose_name="Cuenta contable"
    )
    descripcion = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Descripción"
    )
    activa = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Configuración contable"
        verbose_name_plural = "Configuración"
        ordering = ['operacion']

    def __str__(self):
        return f"{self.get_operacion_display()} → {self.cuenta.codigo_sat}"

    def clean(self):
        """BANCO_PRINCIPAL es la cuenta de cobro por defecto (Pago sin cuenta, Openpay, terminal):
        debe ser la cuenta contable de una cuenta bancaria activa, y no una marcada solo para egresos."""
        super().clean()
        if self.operacion != 'BANCO_PRINCIPAL' or not self.activa or not self.cuenta_id:
            return
        banco = CuentaBancaria.objects.filter(cuenta_contable_id=self.cuenta_id, activa=True).first()
        if banco is None:
            raise ValidationError({'cuenta': 'El Banco principal debe ser la cuenta contable de una cuenta '
                                             'bancaria activa (Bancos).'})
        if banco.rol == 'PAGO':
            raise ValidationError({'cuenta': f'«{banco}» está marcada solo para egresos: el Banco principal '
                                             'recibe los cobros (Openpay, terminal, clientes).'})

    @classmethod
    def obtener_cuenta(cls, operacion):
        """Obtiene la cuenta configurada para una operación."""
        try:
            config = cls.objects.get(operacion=operacion, activa=True)
            return config.cuenta
        except cls.DoesNotExist:
            return None


# ==========================================
# 6. SALDO DE APERTURA (REGULARIZACIÓN)
# ==========================================

class SaldoApertura(models.Model):
    """
    Saldo certificado por el contador para una cuenta bancaria a una fecha
    de corte. Se usa una sola vez por cuenta para cerrar el histórico y
    arrancar la contabilidad regularizada.

    No se debe editar después de generar la póliza de apertura
    (aplicado=True). Si hay error, se cancela y se crea uno nuevo.
    """
    cuenta_bancaria = models.ForeignKey(
        'CuentaBancaria',
        on_delete=models.PROTECT,
        related_name='saldos_apertura',
        verbose_name="Cuenta"
    )
    fecha_corte = models.DateField(verbose_name="Fecha de corte")
    saldo_certificado = models.DecimalField(
        max_digits=14, decimal_places=2,
        verbose_name="Saldo certificado",
        help_text="Saldo real según estado de cuenta bancario a la fecha de corte."
    )
    notas = models.TextField(blank=True, verbose_name="Notas / soporte")
    certificado_por = models.ForeignKey(
        User, on_delete=models.PROTECT,
        related_name='saldos_certificados',
        verbose_name="Certificado por"
    )
    aplicado = models.BooleanField(default=False, verbose_name="Póliza generada")
    poliza = models.OneToOneField(
        'Poliza', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='saldo_apertura', verbose_name="Póliza de apertura"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    class Meta:
        verbose_name = "Saldo de apertura"
        verbose_name_plural = "Apertura"
        unique_together = ['cuenta_bancaria', 'fecha_corte']
        ordering = ['-fecha_corte']

    def __str__(self):
        return f"{self.cuenta_bancaria} @ {self.fecha_corte} = ${self.saldo_certificado:,.2f}"

    def clean(self):
        if self.aplicado:
            raise ValidationError("No se puede editar un saldo de apertura ya aplicado. Cancélalo desde la póliza asociada.")

# ==========================================
# 7. ESTADOS DE CUENTA BANCARIOS (CONCILIACIÓN)
# ==========================================

class EstadoCuentaBancario(models.Model):
    """
    Archivo de estado de cuenta bancario cargado. Es el documento fuente de una
    conciliación: el parseo genera los MovimientoEstadoCuenta, y de ahí se arma
    la ConciliacionBancaria preliminar.
    """
    ORIGEN_CHOICES = [
        ('MANUAL', 'Carga manual'),
        ('API', 'Descarga automática (futuro)'),
        ('CORREO', 'Correo del banco'),
    ]
    FORMATO_CHOICES = [
        ('PDF', 'PDF'),
        ('XML', 'XML'),
    ]
    ESTADO_CHOICES = [
        ('SUBIDO', 'Subido, sin procesar'),
        ('PROCESADO', 'Procesado (movimientos extraídos)'),
        ('ERROR', 'Error al procesar'),
        ('CONCILIADO', 'Conciliación confirmada'),
    ]

    cuenta_bancaria = models.ForeignKey(
        'CuentaBancaria', on_delete=models.PROTECT, related_name='estados_cuenta'
    )
    banco = models.CharField(max_length=20, default='BBVA', verbose_name="Banco")
    periodo_mes = models.PositiveSmallIntegerField(verbose_name="Mes")
    periodo_anio = models.PositiveSmallIntegerField(verbose_name="Año")
    archivo = models.FileField(
        upload_to='estados_cuenta/%Y/%m/', verbose_name="Archivo", storage=storage_privado,
    )
    formato = models.CharField(max_length=5, choices=FORMATO_CHOICES, verbose_name="Formato")
    origen = models.CharField(max_length=10, choices=ORIGEN_CHOICES, default='MANUAL')

    saldo_inicial_estado = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    saldo_final_estado = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    fecha_corte_real = models.DateField(
        null=True, blank=True, verbose_name="Fecha de corte real",
        help_text="La que imprime el propio banco en el PDF ('Fecha de Corte'). No asumir "
                   "fin de mes calendario — algunas cuentas BBVA cortan a mitad de mes "
                   "(ej. Libretón Básico corta el día 14). La conciliación usa esta fecha, "
                   "no el fin del mes de periodo_mes/periodo_anio."
    )

    estado = models.CharField(max_length=12, choices=ESTADO_CHOICES, default='SUBIDO')
    error_detalle = models.TextField(blank=True, verbose_name="Detalle del error de procesamiento")

    cargado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado el')

    conciliacion = models.OneToOneField(
        'ConciliacionBancaria', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='estado_cuenta_origen',
        verbose_name='Conciliación',
    )

    class Meta:
        verbose_name = "Estado de cuenta bancario"
        verbose_name_plural = "Estados"
        unique_together = ['cuenta_bancaria', 'periodo_mes', 'periodo_anio']
        ordering = ['-periodo_anio', '-periodo_mes']

    def __str__(self):
        corte = self.fecha_corte_real.strftime('%d/%m/%Y') if self.fecha_corte_real else f"{self.periodo_mes:02d}/{self.periodo_anio}"
        return f"{self.cuenta_bancaria} - corte {corte} [{self.estado}]"


class MovimientoEstadoCuenta(models.Model):
    """
    Línea de movimiento extraída del estado de cuenta (cargo o abono, vista del banco).
    Se intenta emparejar automáticamente contra un MovimientoContable existente del
    sistema; el usuario confirma o corrige el emparejamiento manualmente antes de
    dar por buena la conciliación.
    """
    estado_cuenta = models.ForeignKey(
        EstadoCuentaBancario, on_delete=models.CASCADE, related_name='movimientos'
    )
    fecha = models.DateField()
    descripcion = models.CharField(max_length=300, blank=True, verbose_name='Descripción')
    referencia = models.CharField(max_length=100, blank=True)
    cargo = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    abono = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    saldo_parcial = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)

    movimiento_contable = models.ForeignKey(
        'MovimientoContable', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='movimientos_banco_emparejados'
    )
    periodo_devengo = models.DateField(
        null=True, blank=True,
        verbose_name="Periodo de devengo",
        help_text="Mes contable real del gasto (primer día del mes). Distinto de "
                   "'fecha' cuando el banco cobra a mes vencido — ej. comisión SPEI de "
                   "banca por internet (Contrato de Banca en Línea BBVA, Cláusula Cuarta: "
                   "'a mes vencido'). 'fecha' sigue siendo la fecha real del cargo, para "
                   "conciliar contra el estado de cuenta.",
    )
    match_automatico = models.BooleanField(default=False, verbose_name="Emparejado automáticamente")
    confirmado = models.BooleanField(
        default=False,
        verbose_name="Confirmado",
        help_text="El usuario revisó y confirmó (o corrigió) este emparejamiento."
    )

    class Meta:
        verbose_name = "Movimiento de estado de cuenta"
        verbose_name_plural = "Movimientos de estado de cuenta"
        ordering = ['fecha', 'id']

    @property
    def periodo_contable(self):
        """Mes que debe usar cualquier reporte que agrupe este movimiento por
        periodo: periodo_devengo si se reclasificó (cobro a mes vencido), o
        el mes de 'fecha' en el caso normal."""
        return self.periodo_devengo or self.fecha.replace(day=1)

    def clean(self):
        if self.cargo > 0 and self.abono > 0:
            raise ValidationError("Un movimiento de estado de cuenta no puede tener cargo y abono simultáneamente.")


# ==========================================
# 9. REGLAS DE CONCILIACIÓN (asientos desde el estado de cuenta)
# ==========================================
def normalizar_texto_banco(texto):
    """Mayúsculas, sin acentos y con espacios colapsados: el PDF de BBVA y lo
    que captura una persona no escriben igual «Traspaso» / «TRASPASO»."""
    import unicodedata
    sin_acentos = unicodedata.normalize('NFKD', texto or '').encode('ascii', 'ignore').decode('ascii')
    return ' '.join(sin_acentos.upper().split())


class ReglaConciliacion(models.Model):
    """
    Regla que convierte un movimiento del estado de cuenta sin asiento en una
    póliza: «si el concepto del banco dice X (y/o va a la cuenta Y), la otra
    mitad del asiento es la cuenta Z».

    Existe porque buena parte de la actividad bancaria no tiene documento en el
    ERP que genere su póliza (traspasos del dueño, comisiones de BBVA, gastos
    con tarjeta sin CFDI). Las reglas de origen SISTEMA vienen sembradas; las
    APRENDIDAS nacen al clasificar un movimiento a mano con «recordar».
    """
    TIPO_CHOICES = [
        ('CARGO', 'Cargos (sale dinero)'),
        ('ABONO', 'Abonos (entra dinero)'),
        ('AMBOS', 'Cargos y abonos'),
    ]
    ORIGEN_CHOICES = [
        ('SISTEMA', 'Sistema'),
        ('APRENDIDA', 'Aprendida al clasificar'),
        ('MANUAL', 'Capturada a mano'),
    ]

    nombre = models.CharField(max_length=120, verbose_name="Nombre")
    tipo_movimiento = models.CharField(
        max_length=5, choices=TIPO_CHOICES, default='AMBOS', verbose_name="Aplica a",
    )
    patrones = models.CharField(
        max_length=300, blank=True, verbose_name="Textos a buscar",
        help_text="Separados por «|». Basta con que el concepto del banco contenga uno, "
                  "como palabra completa (sin distinguir mayúsculas ni acentos): «INS» calza con "
                  "«INS bolis» pero no con «INSURGENTES». Termina en * para aceptar cualquier "
                  "final de la palabra: «TRASPAS*» calza con TRASPASO y con Traspasi. "
                  "Ej: INSUMO*|INS",
    )
    cuenta_tercero = models.CharField(
        max_length=20, blank=True, verbose_name="Cuenta o CLABE del tercero",
        help_text="Número de cuenta que aparece en el concepto (destino u origen). "
                  "Más confiable que el texto: no depende de cómo se escriba el concepto.",
    )
    operacion = models.CharField(
        max_length=50, blank=True, choices=ConfiguracionContable.OPERACION_CHOICES,
        verbose_name="Operación contable",
        help_text="La cuenta sale de la Configuración contable. Usa esto o «Cuenta contrapartida».",
    )
    cuenta = models.ForeignKey(
        CuentaContable, on_delete=models.PROTECT, null=True, blank=True,
        related_name='reglas_conciliacion', verbose_name="Cuenta contrapartida",
    )
    prioridad = models.PositiveSmallIntegerField(
        default=100, verbose_name="Prioridad", help_text="Se evalúan de menor a mayor.",
    )
    aplicar_automaticamente = models.BooleanField(
        default=True, verbose_name="Aplicar sola",
        help_text="Si no, la póliza queda en borrador para revisión.",
    )
    origen = models.CharField(max_length=10, choices=ORIGEN_CHOICES, default='MANUAL', verbose_name="Origen")
    activa = models.BooleanField(default=True, verbose_name="Activa")

    created_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name='reglas_conciliacion_creadas', verbose_name="Creada por",
    )
    updated_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name='reglas_conciliacion_editadas', verbose_name="Editada por",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creada")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizada")

    class Meta:
        verbose_name = "Regla de conciliación"
        verbose_name_plural = "Reglas"
        ordering = ['prioridad', 'id']

    def __str__(self):
        return self.nombre

    def clean(self):
        if not self.patrones.strip() and not self.cuenta_tercero.strip():
            raise ValidationError("Indica al menos un texto a buscar o la cuenta del tercero.")
        if not self.operacion and not self.cuenta_id:
            raise ValidationError("Indica la operación contable o la cuenta contrapartida.")
        if self.cuenta_id and not self.cuenta.permite_movimientos:
            raise ValidationError({'cuenta': "La cuenta debe ser de detalle (permitir movimientos)."})

    @property
    def lista_patrones(self):
        return [normalizar_texto_banco(p) for p in self.patrones.split('|') if p.strip()]

    @staticmethod
    def _regex_patron(patron):
        """Palabra completa, o prefijo si termina en «*». Las abreviaciones
        cortas (INS, PUB, NOM) no pueden buscarse como texto suelto: «INS»
        calzaría con «INSURGENTES» o con el nombre de un cliente. El límite
        solo mira letras: BBVA pega el concepto a los dígitos de la referencia
        («0595539TRASPASO A QKT»)."""
        import re
        if patron.endswith('*') and len(patron) > 1:
            return re.compile(r'(?<![A-Z])' + re.escape(patron[:-1]))
        return re.compile(r'(?<![A-Z])' + re.escape(patron) + r'(?![A-Z])')

    def coincide(self, movimiento):
        if self.tipo_movimiento == 'CARGO' and not movimiento.cargo > 0:
            return False
        if self.tipo_movimiento == 'ABONO' and not movimiento.abono > 0:
            return False
        texto = normalizar_texto_banco(f"{movimiento.descripcion} {movimiento.referencia}")
        if self.cuenta_tercero.strip() and self.cuenta_tercero.strip() not in texto:
            return False
        patrones = self.lista_patrones
        return not patrones or any(self._regex_patron(p).search(texto) for p in patrones)

    def cuenta_contrapartida(self):
        """La cuenta explícita manda; si no, la configurada para la operación."""
        if self.cuenta_id:
            return self.cuenta
        return ConfiguracionContable.obtener_cuenta(self.operacion) if self.operacion else None


# ==========================================
# 9. DESCARGA MASIVA DE CFDI (SAT)
# ==========================================

class CredencialSAT(models.Model):
    """e.firma (FIEL) con la que el ERP firma las peticiones al SAT.

    El .key y la contraseña se guardan cifrados (Fernet, llave en
    `ERP_SAT_FIEL_CIFRADO_SECRET`); el .cer es público. Se desactiva, nunca se borra.
    """
    rfc = models.CharField(max_length=13, unique=True, verbose_name="RFC")
    nombre = models.CharField(max_length=200, blank=True, verbose_name="Titular")
    cer = models.BinaryField(editable=False, verbose_name="Certificado (.cer)")
    key_cifrada = models.BinaryField(editable=False, verbose_name="Llave privada cifrada")
    password_cifrada = models.BinaryField(editable=False, verbose_name="Contraseña cifrada")
    vigente_hasta = models.DateField(verbose_name="Vigente hasta")
    activa = models.BooleanField(default=True, verbose_name="Activa")
    historial_desde = models.DateField(
        null=True, blank=True, verbose_name="Traer historial desde",
        help_text="Por defecto se descarga desde 35 días antes de cargar la e.firma. Pon aquí una fecha "
                  "anterior para traer más historial: se pide por tramos de un mes y lo que falle se reintenta.")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='credenciales_sat', verbose_name="Cargada por")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creada")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizada")

    class Meta:
        verbose_name = "e.firma del SAT"
        verbose_name_plural = "Firmas"
        ordering = ['rfc']

    def __str__(self):
        return f"{self.rfc} (vence {self.vigente_hasta:%d/%m/%Y})"

    @property
    def vencida(self):
        return self.vigente_hasta <= timezone.localdate()


class SolicitudDescargaSAT(models.Model):
    """Una petición al Servicio de Descarga Masiva (emitidas o recibidas)."""
    TIPO_CHOICES = [('EMITIDAS', 'Emitidas'), ('RECIBIDAS', 'Recibidas')]
    ESTADO_CHOICES = [
        ('PENDIENTE', 'Por enviar'),
        ('ENVIADA', 'Enviada al SAT'),
        ('EN_PROCESO', 'SAT preparando paquetes'),
        ('TERMINADA', 'Lista para descargar'),
        ('DESCARGADA', 'Descargada'),
        ('SIN_INFORMACION', 'Sin comprobantes'),
        ('ERROR', 'Con error'),
    ]
    FINALES = ('DESCARGADA', 'SIN_INFORMACION', 'ERROR')

    credencial = models.ForeignKey(CredencialSAT, on_delete=models.PROTECT, related_name='solicitudes',
                                   verbose_name="e.firma")
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, verbose_name="Tipo")
    desde = models.DateField(verbose_name="Desde")
    hasta = models.DateField(verbose_name="Hasta")
    estado = models.CharField(max_length=15, choices=ESTADO_CHOICES, default='PENDIENTE', db_index=True,
                              verbose_name="Estado")
    id_solicitud_sat = models.CharField(max_length=40, blank=True, verbose_name="Folio SAT")
    paquetes = models.JSONField(default=list, blank=True, verbose_name="Paquetes")
    paquetes_descargados = models.JSONField(default=list, blank=True, verbose_name="Paquetes descargados")
    numero_cfdis = models.PositiveIntegerField(default=0, verbose_name="CFDI según SAT")
    importados = models.PositiveIntegerField(default=0, verbose_name="Importados")
    vinculados = models.PositiveIntegerField(default=0, verbose_name="Vinculados")
    duplicados = models.PositiveIntegerField(default=0, verbose_name="Duplicados")
    omitidos = models.PositiveIntegerField(default=0, verbose_name="Omitidos")
    errores = models.PositiveIntegerField(default=0, verbose_name="Con error")
    codigo_sat = models.CharField(max_length=10, blank=True, verbose_name="Código SAT")
    mensaje = models.TextField(blank=True, verbose_name="Mensaje")
    intentos = models.PositiveIntegerField(default=0, verbose_name="Intentos")
    terminada_en = models.DateTimeField(
        null=True, blank=True, verbose_name="Lista desde",
        help_text="Cuándo el SAT dejó listos los paquetes; vencen a las 72 horas.")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='descargas_sat', verbose_name="Creada por")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creada")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizada")

    class Meta:
        verbose_name = "Descarga del SAT"
        verbose_name_plural = "Descargas"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_tipo_display()} {self.desde:%d/%m/%Y} – {self.hasta:%d/%m/%Y}"

    @property
    def terminada(self):
        return self.estado in self.FINALES


class CfdiSAT(models.Model):
    """Comprobante bajado del SAT. Bitácora única y llave de idempotencia (UUID)."""
    DIRECCION_CHOICES = [('RECIBIDO', 'Recibido (compra)'), ('EMITIDO', 'Emitido (venta)')]
    RESULTADO_CHOICES = [
        ('IMPORTADO', 'Importado como compra'),
        ('VINCULADO', 'Ligado a solicitud de factura'),
        ('SIN_VINCULAR', 'Emitido sin solicitud'),
        ('OMITIDO', 'Omitido'),
        ('ERROR', 'Con error (se reintenta)'),
    ]

    uuid = models.CharField(max_length=36, unique=True, verbose_name="Folio fiscal")
    direccion = models.CharField(max_length=10, choices=DIRECCION_CHOICES, verbose_name="Dirección")
    resultado = models.CharField(max_length=15, choices=RESULTADO_CHOICES, db_index=True, verbose_name="Resultado")
    detalle = models.CharField(max_length=300, blank=True, verbose_name="Detalle")
    tipo_comprobante = models.CharField(max_length=2, blank=True, verbose_name="Tipo")
    rfc_emisor = models.CharField(max_length=13, blank=True, verbose_name="RFC emisor")
    rfc_receptor = models.CharField(max_length=13, blank=True, verbose_name="RFC receptor")
    nombre_contraparte = models.CharField(max_length=300, blank=True, verbose_name="Contraparte")
    total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'), verbose_name="Total")
    fecha = models.DateField(null=True, blank=True, verbose_name="Fecha")
    archivo_xml = models.FileField(upload_to='cfdi_sat/', storage=storage_privado, blank=True, null=True,
                                   verbose_name="XML")
    compra = models.ForeignKey('comercial.Compra', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='cfdi_sat', verbose_name="Compra")
    solicitud_factura = models.ForeignKey('facturacion.SolicitudFactura', on_delete=models.SET_NULL, null=True,
                                          blank=True, related_name='cfdi_sat', verbose_name="Solicitud de factura")
    descarga = models.ForeignKey(SolicitudDescargaSAT, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='comprobantes', verbose_name="Descarga")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Descargado")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado")

    class Meta:
        verbose_name = "Comprobante del SAT"
        verbose_name_plural = "Comprobantes"
        ordering = ['-fecha', '-created_at']

    def __str__(self):
        return f"{self.uuid[:8]}… {self.get_direccion_display()}"


class CorreoEstadoCuenta(models.Model):
    """Bitácora de cada correo del banco que llega al webhook (Issue #401).

    Es también la idempotencia (`message_id` único) y la red de seguridad: el
    `.eml` se guarda antes de procesar, así que si algo falla el correo no se
    pierde y `reprocesar_estados_correo` lo completa. Nunca se borra.
    """
    RESULTADO_CHOICES = [
        ('PENDIENTE', 'Por procesar'),
        ('PROCESANDO', 'Procesando'),
        ('PROCESADO', 'Procesado'),
        ('DUPLICADO', 'Duplicado'),
        ('IGNORADO', 'Ignorado'),
        ('ERROR', 'Con error'),
    ]
    MAX_INTENTOS = 8

    message_id = models.CharField(max_length=255, unique=True, verbose_name="Message-ID")
    remitente = models.CharField(max_length=255, blank=True, verbose_name="Remitente")
    asunto = models.CharField(max_length=500, blank=True, verbose_name="Asunto")
    recibido_en = models.DateTimeField(default=timezone.now, verbose_name="Recibido")
    archivo_eml = models.FileField(
        upload_to='estados_cuenta_correo/%Y/%m/', storage=storage_privado, verbose_name="Correo (.eml)")
    resultado = models.CharField(max_length=10, choices=RESULTADO_CHOICES, default='PENDIENTE',
                                 db_index=True, verbose_name="Resultado")
    detalle = models.TextField(blank=True, verbose_name="Detalle")
    advertencia = models.TextField(blank=True, verbose_name="Advertencia")
    intentos = models.PositiveSmallIntegerField(default=0, verbose_name="Intentos")
    estado_cuenta = models.ForeignKey(
        EstadoCuentaBancario, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='correos', verbose_name="Estado de cuenta")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")

    class Meta:
        verbose_name = "Correo de estado de cuenta"
        verbose_name_plural = "Correos"
        ordering = ['-recibido_en']

    def __str__(self):
        return f"{self.asunto[:60] or self.message_id} [{self.resultado}]"


class AbonoIdentificado(models.Model):
    """Bitácora de cada abono del estado de cuenta que se intentó atribuir a una cotización.

    Un cliente que transfiere directo a la cuenta deja un abono sin Pago. El
    servicio `services_abonos` lo identifica por el folio en el concepto (crea el
    Pago), o lo propone a Dirección (nombre o monto), o lo deja sin identificar.
    La huella (SHA-256 de cuenta + fecha + importe + descripción) es la llave
    estable: los renglones del estado de cuenta cambian de pk al reprocesarse.
    Sin borrado: es evidencia de quién registró qué.
    """
    CAPA_CHOICES = [
        ('FOLIO', 'Folio en el concepto'),
        ('NOMBRE', 'Nombre y monto'),
        ('MONTO', 'Solo monto'),
        ('NINGUNA', 'Sin pista'),
    ]
    ESTADO_CHOICES = [
        ('REGISTRADO', 'Registrado'),
        ('PROPUESTO', 'Por confirmar'),
        ('DESCARTADO', 'Descartado'),
        ('SIN_IDENTIFICAR', 'Sin identificar'),
        ('ERROR', 'Con error'),
    ]
    cuenta_bancaria = models.ForeignKey(
        CuentaBancaria, on_delete=models.PROTECT, related_name='abonos_identificados', verbose_name="Cuenta bancaria")
    fecha = models.DateField(verbose_name="Fecha")
    importe = models.DecimalField(max_digits=14, decimal_places=2, verbose_name="Importe")
    descripcion = models.CharField(max_length=300, blank=True, verbose_name="Descripción")
    huella = models.CharField(max_length=64, unique=True, verbose_name="Huella")
    movimiento = models.ForeignKey(
        MovimientoEstadoCuenta, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name="Movimiento del banco")
    cotizacion = models.ForeignKey(
        'comercial.Cotizacion', on_delete=models.PROTECT, null=True, blank=True, related_name='abonos_identificados',
        verbose_name="Cotización")
    capa = models.CharField(max_length=8, choices=CAPA_CHOICES, default='NINGUNA', verbose_name="Cómo se identificó")
    estado = models.CharField(max_length=15, choices=ESTADO_CHOICES, default='SIN_IDENTIFICAR', db_index=True,
                              verbose_name="Estado")
    motivo = models.CharField(max_length=300, blank=True, verbose_name="Motivo")
    pago = models.ForeignKey(
        'comercial.Pago', on_delete=models.PROTECT, null=True, blank=True, related_name='+', verbose_name="Pago creado")
    token_hash = models.CharField(max_length=64, blank=True, db_index=True, verbose_name="Token (HMAC)")
    token_vence = models.DateTimeField(null=True, blank=True, verbose_name="El botón vence")
    decidido_por_telefono = models.CharField(max_length=20, blank=True, verbose_name="Decidido desde")
    decidido_en = models.DateTimeField(null=True, blank=True, verbose_name="Decidido")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")

    class Meta:
        verbose_name = "Abono identificado"
        verbose_name_plural = "Abonos"
        ordering = ['-fecha', '-id']

    def __str__(self):
        return f"Abono {self.fecha} ${self.importe} [{self.estado}]"



# ==========================================
# ARQUEO DE CAJA
# ==========================================
class ArqueoCaja(models.Model):
    """
    Conteo físico del efectivo contra el saldo de Caja según libros a esa fecha. La diferencia se
    regulariza con una póliza solo cuando Dirección aplica el arqueo y dice qué fue. Mientras está en
    BORRADOR el saldo de libros se recalcula en cada guardado; al aplicarlo queda sellado. Nunca se
    borra: se cancela (y con él, su póliza).
    """
    ESTADOS = [('BORRADOR', 'Borrador'), ('APLICADO', 'Aplicado'), ('CANCELADO', 'Cancelado')]
    CLASIFICACIONES = [
        ('RETIRO_DUENO', 'Faltante: retiro del dueño'),
        ('FALTANTE', 'Faltante sin explicar'),
        ('APORTACION_DUENO', 'Sobrante: aportación del dueño'),
        ('SOBRANTE', 'Sobrante sin explicar'),
    ]
    PARA_FALTANTE = ('RETIRO_DUENO', 'FALTANTE')
    PARA_SOBRANTE = ('APORTACION_DUENO', 'SOBRANTE')
    # Billetes y monedas que se cuentan, en pesos.
    DENOMINACIONES = ('1000', '500', '200', '100', '50', '20', '10', '5', '2', '1', '0.50')

    fecha = models.DateField(default=timezone.localdate, verbose_name="Fecha del conteo")
    contado = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Efectivo contado",
                                  help_text="Lo que hay físicamente en caja. Si llenas el desglose, se calcula solo.")
    desglose = models.JSONField(default=dict, blank=True, verbose_name="Desglose por denominación")
    saldo_libros = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'),
                                       verbose_name="Saldo según libros")
    por_entregar = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Efectivo aún en manos de ventas",
        help_text="Cobros en efectivo de la vendedora que todavía no entrega (Ventas → Entregas): están en libros "
                  "pero no en la caja.")
    diferencia = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'),
                                     verbose_name="Diferencia",
                                     help_text="Contado + por entregar − libros: negativa = falta dinero.")
    clasificacion = models.CharField(max_length=20, choices=CLASIFICACIONES, blank=True,
                                     verbose_name="¿Qué fue la diferencia?")
    estado = models.CharField(max_length=10, choices=ESTADOS, default='BORRADOR', db_index=True, verbose_name="Estado")
    poliza = models.ForeignKey(Poliza, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                               verbose_name="Póliza de ajuste")
    notas = models.TextField(blank=True, verbose_name="Notas")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name="Contó")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name="Actualizado por")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")
    aplicado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                     verbose_name="Aplicado por")
    aplicado_en = models.DateTimeField(null=True, blank=True, verbose_name="Aplicado el")
    cancelado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                      verbose_name="Cancelado por")
    cancelado_en = models.DateTimeField(null=True, blank=True, verbose_name="Cancelado el")
    motivo_cancelacion = models.CharField(max_length=300, blank=True, verbose_name="Motivo de cancelación")

    class Meta:
        verbose_name = "Arqueo de caja"
        verbose_name_plural = "Arqueos"
        ordering = ['-fecha', '-id']

    def __str__(self):
        return f"Arqueo {self.fecha:%d/%m/%Y} · ${self.contado}"

    def clean(self):
        super().clean()
        if self.contado is not None and self.contado < 0:
            raise ValidationError({'contado': "El efectivo contado no puede ser negativo."})
        if self.fecha and self.fecha > timezone.localdate():
            raise ValidationError({'fecha': "No se puede arquear una fecha futura."})

    def save(self, *args, **kwargs):
        if self.estado == 'BORRADOR' and self.fecha:
            from .services_caja import efectivo_por_entregar, saldo_caja
            self.saldo_libros = saldo_caja(self.fecha)
            self.por_entregar = efectivo_por_entregar(self.fecha)
            self.diferencia = (self.contado or Decimal('0.00')) + self.por_entregar - self.saldo_libros
        super().save(*args, **kwargs)


# Declaraciones de impuestos (acuses del SAT y líneas de captura): viven aparte por tamaño.
from .models_cierre import CierreMensual  # noqa: E402, F401
from .models_impuestos import (  # noqa: E402, F401
    ConceptoDeclaracion,
    CorreoImpuesto,
    DeclaracionImpuesto,
    LineaCaptura,
)
