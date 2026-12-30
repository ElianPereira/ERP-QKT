"""
Personal eventual: quien trabaja solo el día de un evento, con alta en el IMSS y pago por BBVA.

`TurnoEvento` es una persona en un evento y guarda la evidencia de cada paso (contrato, alta, asistencia,
pago, baja, CFDI). `DispersionEventual` es un pago de BBVA a una o varias personas y `CuotaEventual`, lo
que se paga después al IMSS y al estado. Nada se borra: se cancela. La lógica vive en `services_eventuales`.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from core_erp.storages_qkt import storage_privado

CERO = Decimal('0.00')


class Auditoria(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Actualizado')
    created_by = models.ForeignKey(User, null=True, blank=True, editable=False, on_delete=models.SET_NULL,
                                   related_name='+', verbose_name='Creado por')
    updated_by = models.ForeignKey(User, null=True, blank=True, editable=False, on_delete=models.SET_NULL,
                                   related_name='+', verbose_name='Actualizado por')

    class Meta:
        abstract = True


def _dinero(nombre, **extra):
    return models.DecimalField(max_digits=10, decimal_places=2, default=CERO, verbose_name=nombre, **extra)


class ValoresEventuales(Auditoria):
    """Lo que cambia cada año. Se agrega un renglón con su fecha; el anterior se conserva."""
    vigente_desde = models.DateField(unique=True, verbose_name='Vigente desde')
    salario_minimo = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(1)],
                                         verbose_name='Salario mínimo general (por día)')
    salario_minimo_velador = models.DecimalField(
        max_digits=8, decimal_places=2, validators=[MinValueValidator(1)],
        verbose_name='Salario mínimo de velador (por día)', help_text='Es el que se usa para seguridad.')
    uma = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(1)],
                              verbose_name='UMA (por día)', help_text='Cambia cada 1 de febrero.')
    prima_riesgo = models.DecimalField(
        max_digits=8, decimal_places=7, validators=[MinValueValidator(0)], verbose_name='Prima de riesgo',
        help_text='La que te asignó el IMSS, como fracción: 1.13065 % se escribe 0.0113065.')
    impuesto_estatal = models.DecimalField(
        max_digits=6, decimal_places=5, validators=[MinValueValidator(0)], verbose_name='Impuesto estatal sobre nómina',
        help_text='Como fracción: 3.75 % se escribe 0.0375.')

    class Meta:
        verbose_name = 'Valores del año'
        verbose_name_plural = 'Valores'
        ordering = ['-vigente_desde']

    def __str__(self):
        return f'Valores desde el {self.vigente_desde:%d/%m/%Y}'

    def clean(self):
        for campo in ('prima_riesgo', 'impuesto_estatal'):
            if (getattr(self, campo) or 0) >= Decimal('0.2'):
                raise ValidationError({campo: 'Escríbelo como fracción, por ejemplo 0.0375 para 3.75 %.'})

    @classmethod
    def vigentes(cls, fecha):
        """Los de esa fecha; si es anterior al primer renglón, ese primero. None si no hay ninguno."""
        return cls.objects.filter(vigente_desde__lte=fecha).first() or cls.objects.last()


class DispersionEventual(Auditoria):
    """Un pago de nómina en BBVA. La póliza nace al quedar PAGADA (`contabilidad.signals`)."""
    ESTADOS = [('PREPARADA', 'Por pagar en BBVA'), ('PAGADA', 'Pagada'), ('CANCELADA', 'Cancelada')]
    CARGOS = [('UNO', 'Un solo cargo por el total'), ('POR_PERSONA', 'Un cargo por cada persona')]

    estado = models.CharField(max_length=10, choices=ESTADOS, default='PREPARADA', verbose_name='Estado')
    cuenta_bancaria = models.ForeignKey('contabilidad.CuentaBancaria', on_delete=models.PROTECT,
                                        related_name='+', verbose_name='Cuenta de la que sale')
    total = _dinero('Total')
    fecha_pago = models.DateField(null=True, blank=True, verbose_name='Fecha de pago')
    cargos = models.CharField(max_length=12, choices=CARGOS, default='UNO',
                              verbose_name='Cómo salió en tu cuenta')
    referencia = models.CharField(max_length=60, blank=True, verbose_name='Folio o referencia de BBVA')
    comprobante = models.FileField(upload_to='nomina/eventuales/', storage=storage_privado, blank=True,
                                   verbose_name='Comprobante')
    pagada_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   verbose_name='Registró el pago')

    class Meta:
        verbose_name = 'Dispersión'
        verbose_name_plural = 'Dispersiones'
        ordering = ['-id']

    def __str__(self):
        return f'Dispersión {self.folio}'

    @property
    def folio(self):
        return f'DIS-{self.pk:04d}'


class TurnoEvento(Auditoria):
    ESTADOS = [('ACTIVO', 'Activo'), ('NO_ASISTIO', 'No asistió'), ('CANCELADO', 'Cancelado')]
    ACTIVIDADES = [('LIMPIEZA', 'Limpieza'), ('SEGURIDAD', 'Seguridad y control de acceso'),
                   ('MONTAJE', 'Montaje y apoyo'), ('MESERO', 'Mesero'), ('COCINA', 'Cocina')]

    cotizacion = models.ForeignKey('comercial.Cotizacion', on_delete=models.PROTECT, related_name='turnos',
                                   verbose_name='Evento')
    empleado = models.ForeignKey('nomina.Empleado', on_delete=models.PROTECT, related_name='turnos',
                                 verbose_name='Persona')
    actividad = models.CharField(max_length=10, choices=ACTIVIDADES, verbose_name='Actividad')
    inicio = models.DateTimeField(verbose_name='Entrada')
    fin = models.DateTimeField(verbose_name='Salida')
    salario_diario = models.DecimalField(max_digits=8, decimal_places=2, verbose_name='Salario del día')
    estado = models.CharField(max_length=10, choices=ESTADOS, default='ACTIVO', verbose_name='Estado')

    # Resultado de `calculo_eventuales.calcular`; queda fijo al pagarse.
    jornada = models.CharField(max_length=8, blank=True, editable=False, verbose_name='Jornada')
    horas = _dinero('Horas', editable=False)
    horas_extra = _dinero('Horas extra', editable=False)
    dias_imss = models.PositiveSmallIntegerField(default=1, editable=False, verbose_name='Días cotizados')
    salario_base = _dinero('Salario base de cotización', editable=False)
    salario = _dinero('Salario', editable=False)
    descanso = _dinero('Descanso proporcional', editable=False)
    prima_dominical = _dinero('Prima dominical', editable=False)
    extra = _dinero('Pago de horas extra', editable=False)
    prestaciones = _dinero('Aguinaldo y vacaciones proporcionales', editable=False)
    isr = _dinero('ISR retenido', help_text='El que indique el contador. Con el salario mínimo suele ser cero.')
    neto = _dinero('A transferir', editable=False)
    imss = _dinero('IMSS mensual (estimado)', editable=False)
    rcv_infonavit = _dinero('Retiro, cesantía e Infonavit (estimado)', editable=False)
    impuesto_estatal = _dinero('Impuesto estatal (estimado)', editable=False)
    costo = _dinero('Costo total', editable=False)

    # Evidencia de cada paso.
    contrato_firmado = models.DateField(null=True, blank=True, verbose_name='Contrato firmado el')
    contrato_archivo = models.FileField(upload_to='nomina/eventuales/', storage=storage_privado, blank=True,
                                        verbose_name='Contrato firmado')
    alta_presentada = models.DateField(null=True, blank=True, verbose_name='Alta presentada el')
    alta_acuse = models.FileField(upload_to='nomina/eventuales/', storage=storage_privado, blank=True,
                                  verbose_name='Acuse del alta')
    asistencia_confirmada = models.BooleanField(default=False, verbose_name='Asistencia confirmada')
    dispersion = models.ForeignKey(DispersionEventual, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='turnos', verbose_name='Dispersión')
    baja_presentada = models.DateField(null=True, blank=True, verbose_name='Baja presentada el')
    baja_acuse = models.FileField(upload_to='nomina/eventuales/', storage=storage_privado, blank=True,
                                  verbose_name='Acuse de la baja')
    cfdi_fecha = models.DateField(null=True, blank=True, verbose_name='CFDI de nómina recibido el')
    cfdi_archivo = models.FileField(upload_to='nomina/eventuales/', storage=storage_privado, blank=True,
                                    verbose_name='CFDI de nómina')

    class Meta:
        verbose_name = 'Turno de evento'
        verbose_name_plural = 'Turnos'
        ordering = ['inicio', 'id']
        constraints = [
            models.UniqueConstraint(fields=['cotizacion', 'empleado'], condition=~models.Q(estado='CANCELADO'),
                                    name='nomina_turno_unico_por_evento'),
        ]

    def __str__(self):
        return f'{self.empleado.nombre} en COT-{self.cotizacion_id:03d}'

    @property
    def bruto(self):
        return self.salario + self.descanso + self.prima_dominical + self.extra + self.prestaciones

    @property
    def seguridad_social(self):
        return self.imss + self.rcv_infonavit

    @property
    def cuotas(self):
        return self.imss + self.rcv_infonavit + self.impuesto_estatal

    @property
    def jornada_texto(self):
        from .calculo_eventuales import ETIQUETA_JORNADA

        return ETIQUETA_JORNADA.get(self.jornada, '')

    @property
    def pagado(self):
        return bool(self.dispersion_id and self.dispersion.estado == 'PAGADA')


class CuotaEventual(Auditoria):
    """Lo que se paga después por esas altas. El importe es el de la línea que entrega el contador."""
    TIPOS = [('IMSS', 'IMSS del mes'), ('RCV', 'Retiro, cesantía e Infonavit (bimestre)'),
             ('ESTATAL', 'Impuesto estatal sobre nómina')]
    ESTADOS = [('PENDIENTE', 'Por pagar'), ('PAGADA', 'Pagada')]

    tipo = models.CharField(max_length=8, choices=TIPOS, verbose_name='Concepto')
    anio = models.PositiveSmallIntegerField(verbose_name='Año')
    mes = models.PositiveSmallIntegerField(verbose_name='Mes', help_text='En el bimestre, su segundo mes.')
    estimado = _dinero('Estimado')
    importe = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                  validators=[MinValueValidator(Decimal('0.01'))], verbose_name='Importe pagado')
    estado = models.CharField(max_length=10, choices=ESTADOS, default='PENDIENTE', verbose_name='Estado')
    fecha_pago = models.DateField(null=True, blank=True, verbose_name='Fecha de pago')
    cuenta_bancaria = models.ForeignKey('contabilidad.CuentaBancaria', null=True, blank=True,
                                        on_delete=models.PROTECT, related_name='+',
                                        verbose_name='Cuenta de la que salió')
    comprobante = models.FileField(upload_to='nomina/eventuales/', storage=storage_privado, blank=True,
                                   verbose_name='Comprobante')

    class Meta:
        verbose_name = 'Cuota del personal eventual'
        verbose_name_plural = 'Cuotas'
        ordering = ['-anio', '-mes', 'tipo']
        constraints = [models.UniqueConstraint(fields=['tipo', 'anio', 'mes'], name='nomina_cuota_unica')]

    def __str__(self):
        return f'{self.get_tipo_display()} {self.mes:02d}/{self.anio}'
