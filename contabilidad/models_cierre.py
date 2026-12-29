"""
Cierre mensual para el contador
===============================
Un registro por mes: las notas de Dirección, el PDF que se le envió al contador y lo que él contestó. Las
cifras no se capturan: salen de los libros (`services_cierre`). Al enviar se sella un resumen, para poder
comparar lo que contestó el contador contra lo que de verdad vio, aunque los libros cambien después.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models

from core_erp.storages_qkt import storage_privado

from .models_impuestos import MESES


class CierreMensual(models.Model):
    ESTADO_CHOICES = [('BORRADOR', 'Por enviar'), ('ENVIADO', 'Enviado')]
    WHATSAPP_CHOICES = [('', 'No enviado'), ('AVISADO', 'Avisado: el PDF sale cuando conteste'),
                        ('ENVIADO', 'PDF enviado')]
    RESPUESTA_CHOICES = [('', 'Sin respuesta'), ('CONFORME', 'Todo correcto'), ('OBSERVACIONES', 'Con observaciones')]

    anio = models.PositiveSmallIntegerField(verbose_name="Año")
    mes = models.PositiveSmallIntegerField(verbose_name="Mes", choices=[(i, m.capitalize()) for i, m in
                                                                        enumerate(MESES, 1)])
    estado = models.CharField(max_length=10, choices=ESTADO_CHOICES, default='BORRADOR', db_index=True,
                              verbose_name="Estado")
    notas = models.TextField(blank=True, verbose_name="Notas para el contador",
                             help_text="Lo que debe saber de este mes: dudas, movimientos raros, qué revisar. Sale "
                                       "en la última sección del PDF.")

    archivo = models.FileField(upload_to='cierres/%Y/', storage=storage_privado, blank=True,
                               verbose_name="PDF enviado")
    version = models.PositiveSmallIntegerField(default=0, verbose_name="Versión enviada")
    resumen = models.JSONField(default=dict, blank=True, verbose_name="Cifras enviadas")
    enviado_en = models.DateTimeField(null=True, blank=True, verbose_name="Enviado el")
    enviado_a = models.EmailField(blank=True, verbose_name="Enviado a")
    enviado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name="Enviado por")
    whatsapp = models.CharField(max_length=10, choices=WHATSAPP_CHOICES, blank=True, default='',
                                verbose_name="WhatsApp al contador")

    respuesta = models.CharField(max_length=15, choices=RESPUESTA_CHOICES, blank=True, default='',
                                 verbose_name="Respuesta del contador")
    respondido_en = models.DateTimeField(null=True, blank=True, verbose_name="Contestó el")
    contador_ingresos = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True,
                                            verbose_name="Ingresos según el contador")
    contador_egresos = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True,
                                           verbose_name="Costos y gastos según el contador")
    observaciones_contador = models.TextField(
        blank=True, verbose_name="Observaciones del contador",
        help_text="Kooxi anota aquí lo que contesta por WhatsApp. Sale en el cierre del mes siguiente.")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name="Creado por")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name="Actualizado por")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Actualizado el")

    class Meta:
        verbose_name = "Cierre mensual"
        verbose_name_plural = "Cierres"
        ordering = ['-anio', '-mes']
        constraints = [models.UniqueConstraint(fields=['anio', 'mes'], name='cierre_unico_por_mes')]

    def __str__(self):
        return f"Cierre de {self.periodo_texto}"

    @property
    def periodo_texto(self):
        return f"{MESES[self.mes - 1]} {self.anio}" if 1 <= (self.mes or 0) <= 12 else f"{self.mes}/{self.anio}"

    def clean(self):
        if self.anio and not 2020 <= self.anio <= 2100:
            raise ValidationError({'anio': "Año no válido."})

    def comparacion_resultado(self):
        """[(concepto, ERP enviado, contador, ERP − contador)] de lo que ya contestó el contador."""
        if not self.resumen:
            return []
        filas = []
        for nombre, clave, valor in (('Ingresos', 'ingresos', self.contador_ingresos),
                                     ('Costos y gastos', 'egresos', self.contador_egresos)):
            if valor is not None:
                erp = Decimal(self.resumen[clave])
                filas.append((nombre, erp, valor, erp - valor))
        if len(filas) == 2:
            filas.append(('Resultado', *(ing - egr for ing, egr in zip(filas[0][1:], filas[1][1:]))))
        return filas
