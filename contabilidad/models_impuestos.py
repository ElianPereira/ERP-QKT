"""
Declaraciones de impuestos y sus líneas de captura
==================================================
El contador presenta la declaración mensual en el SAT y manda el acuse (PDF) con la línea de captura.
Aquí queda el registro de lo declarado, de la línea vigente y de su pago. Lo calcula el contador;
el ERP solo lee el acuse, avisa a Dirección, vigila el vencimiento y asienta el pago.

Nunca se borra: una declaración se sustituye (complementaria) o se cancela; una línea se vence o se
sustituye por la nueva que manda el contador.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from core_erp.storages_qkt import storage_privado

CERO = Decimal('0.00')
MESES = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
         'noviembre', 'diciembre')


class DeclaracionImpuesto(models.Model):
    TIPO_CHOICES = [('NORMAL', 'Normal'), ('COMPLEMENTARIA', 'Complementaria')]
    ESTADO_CHOICES = [
        ('POR_REVISAR', 'Por revisar'),
        ('POR_PAGAR', 'Por pagar'),
        ('VENCIDA', 'Línea vencida'),
        ('PAGADA', 'Pagada'),
        ('SIN_PAGO', 'Sin pago'),
        ('SUSTITUIDA', 'Sustituida'),
        ('CANCELADA', 'Cancelada'),
    ]
    ORIGEN_CHOICES = [('CORREO', 'Correo'), ('ADMIN', 'Carga manual')]
    ABIERTAS = ('POR_PAGAR', 'VENCIDA')

    rfc = models.CharField(max_length=13, verbose_name="RFC")
    ejercicio = models.PositiveSmallIntegerField(verbose_name="Ejercicio")
    mes = models.PositiveSmallIntegerField(verbose_name="Mes")
    tipo = models.CharField(max_length=15, choices=TIPO_CHOICES, default='NORMAL', verbose_name="Tipo")
    numero_operacion = models.CharField(max_length=30, unique=True, null=True, blank=True,
                                        verbose_name="Número de operación")
    fecha_presentacion = models.DateTimeField(null=True, blank=True, verbose_name="Presentada el")
    vencimiento = models.DateField(null=True, blank=True, verbose_name="Vencimiento de la obligación",
                                   help_text="Después de esta fecha el pago genera actualización y recargos.")
    importe_a_pagar = models.DecimalField(max_digits=14, decimal_places=2, default=CERO,
                                          verbose_name="Importe a pagar")
    estado = models.CharField(max_length=12, choices=ESTADO_CHOICES, default='POR_REVISAR', db_index=True,
                              verbose_name="Estado")
    origen = models.CharField(max_length=10, choices=ORIGEN_CHOICES, default='ADMIN', verbose_name="Origen")
    acuse = models.FileField(upload_to='impuestos/acuses/%Y/', storage=storage_privado, blank=True,
                             verbose_name="Acuse (PDF)")
    lectura = models.JSONField(default=dict, blank=True, verbose_name="Lectura del acuse")
    motivo_revision = models.TextField(blank=True, verbose_name="Motivo de revisión")
    comparacion = models.JSONField(default=dict, blank=True, verbose_name="Comparación con el ERP")
    avisos_enviados = models.JSONField(default=list, blank=True, verbose_name="Avisos enviados")
    sustituida_por = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='sustituye', verbose_name="Sustituida por")

    fecha_pago = models.DateField(null=True, blank=True, verbose_name="Pagada el")
    importe_pagado = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True,
                                         verbose_name="Importe pagado")
    cuenta_bancaria = models.ForeignKey('contabilidad.CuentaBancaria', on_delete=models.PROTECT, null=True,
                                        blank=True, related_name='+', verbose_name="Pagada desde")
    comprobante_pago = models.FileField(upload_to='impuestos/comprobantes/%Y/', storage=storage_privado,
                                        blank=True, verbose_name="Comprobante de pago")
    poliza_pago = models.ForeignKey('contabilidad.Poliza', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+', verbose_name="Póliza del pago")
    pago_registrado_por = models.CharField(max_length=120, blank=True, verbose_name="Pago registrado por")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name="Creado por")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name="Actualizado por")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")

    class Meta:
        verbose_name = "Declaración de impuestos"
        verbose_name_plural = "Declaraciones"
        ordering = ['-ejercicio', '-mes', '-created_at']

    def __str__(self):
        return f"{self.periodo_texto} · {self.get_tipo_display()} · ${self.importe_a_pagar:,.2f}"

    @property
    def periodo_texto(self):
        if 1 <= (self.mes or 0) <= 12:
            return f"{MESES[self.mes - 1]} {self.ejercicio}"
        return f"{self.mes}/{self.ejercicio}"

    @property
    def linea_vigente(self):
        return self.lineas.filter(estado='VIGENTE').order_by('-vigencia', '-id').first()

    def dias_para_vencer(self, hoy=None):
        if not self.vencimiento:
            return None
        return (self.vencimiento - (hoy or timezone.localdate())).days


class ConceptoDeclaracion(models.Model):
    IMPUESTO_CHOICES = [
        ('ISR_RESICO', 'ISR RESICO'),
        ('IVA', 'IVA'),
        ('RET_ISR', 'Retenciones de ISR'),
        ('RET_IVA', 'Retenciones de IVA'),
        ('OTRO', 'Otro'),
    ]
    declaracion = models.ForeignKey(DeclaracionImpuesto, on_delete=models.CASCADE, related_name='conceptos',
                                    verbose_name="Declaración")
    impuesto = models.CharField(max_length=12, choices=IMPUESTO_CHOICES, verbose_name="Impuesto")
    descripcion = models.CharField(max_length=200, blank=True, verbose_name="Concepto según el acuse")
    a_cargo = models.DecimalField(max_digits=14, decimal_places=2, default=CERO, verbose_name="A cargo")
    a_favor = models.DecimalField(max_digits=14, decimal_places=2, default=CERO, verbose_name="A favor")
    a_pagar = models.DecimalField(max_digits=14, decimal_places=2, default=CERO, verbose_name="Cantidad a pagar")

    class Meta:
        verbose_name = "Concepto declarado"
        verbose_name_plural = "Conceptos"
        ordering = ['id']

    def __str__(self):
        return f"{self.get_impuesto_display()}: ${self.a_pagar:,.2f}"


class LineaCaptura(models.Model):
    ESTADO_CHOICES = [
        ('VIGENTE', 'Vigente'),
        ('PAGADA', 'Pagada'),
        ('VENCIDA', 'Vencida'),
        ('SUSTITUIDA', 'Sustituida'),
    ]
    declaracion = models.ForeignKey(DeclaracionImpuesto, on_delete=models.PROTECT, related_name='lineas',
                                    verbose_name="Declaración")
    linea = models.CharField(max_length=20, unique=True, verbose_name="Línea de captura")
    importe = models.DecimalField(max_digits=14, decimal_places=2, verbose_name="Importe")
    vigencia = models.DateField(null=True, blank=True, verbose_name="Vigente hasta")
    estado = models.CharField(max_length=10, choices=ESTADO_CHOICES, default='VIGENTE', verbose_name="Estado")
    documento = models.FileField(upload_to='impuestos/lineas/%Y/', storage=storage_privado, blank=True,
                                 verbose_name="Documento")
    nueva_solicitada_en = models.DateTimeField(null=True, blank=True,
                                               verbose_name="Línea nueva solicitada al contador el")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")

    class Meta:
        verbose_name = "Línea de captura"
        verbose_name_plural = "Líneas"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.linea_legible} · ${self.importe:,.2f}"

    @property
    def linea_legible(self):
        return ' '.join(self.linea[i:i + 4] for i in range(0, len(self.linea), 4))


class CorreoImpuesto(models.Model):
    """Bitácora de cada correo con acuses que llega al webhook. El `.eml` se guarda antes de
    procesar, así un fallo no pierde el correo. Nunca se borra."""
    RESULTADO_CHOICES = [
        ('PENDIENTE', 'Por procesar'),
        ('PROCESANDO', 'Procesando'),
        ('PROCESADO', 'Procesado'),
        ('DUPLICADO', 'Duplicado'),
        ('IGNORADO', 'Ignorado'),
        ('ERROR', 'Con error'),
    ]
    MAX_INTENTOS = 5

    message_id = models.CharField(max_length=255, unique=True, verbose_name="Message-ID")
    remitente = models.CharField(max_length=255, blank=True, verbose_name="Remitente")
    asunto = models.CharField(max_length=500, blank=True, verbose_name="Asunto")
    recibido_en = models.DateTimeField(default=timezone.now, verbose_name="Recibido")
    archivo_eml = models.FileField(upload_to='impuestos/correo/%Y/%m/', storage=storage_privado,
                                   verbose_name="Correo (.eml)")
    resultado = models.CharField(max_length=10, choices=RESULTADO_CHOICES, default='PENDIENTE', db_index=True,
                                 verbose_name="Resultado")
    detalle = models.TextField(blank=True, verbose_name="Detalle")
    intentos = models.PositiveSmallIntegerField(default=0, verbose_name="Intentos")
    declaraciones = models.ManyToManyField(DeclaracionImpuesto, blank=True, related_name='correos',
                                           verbose_name="Declaraciones")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")

    class Meta:
        verbose_name = "Correo de impuestos"
        verbose_name_plural = "Buzón"
        ordering = ['-recibido_en']

    def __str__(self):
        return f"{self.asunto[:60] or self.message_id} [{self.resultado}]"
