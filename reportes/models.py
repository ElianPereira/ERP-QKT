"""
Modelos del Módulo de Reportes
==============================
Historial de reportes generados para auditoría.
ERP Quinta Ko'ox Tanil
"""
from django.contrib.auth.models import User
from django.db import models


class ReporteGenerado(models.Model):
    """
    Registro de auditoría de cada reporte generado.
    No almacena el PDF, solo el registro de quién lo pidió y cuándo.
    """
    TIPO_CHOICES = [
        # Contabilidad
        ('BALANZA', 'Balanza de Comprobación'),
        ('EDO_RESULTADOS', 'Estado de Resultados'),
        ('BALANCE_GRAL', 'Balance General'),
        ('LIBRO_MAYOR', 'Libro Mayor'),
        ('AUXILIAR', 'Auxiliar de Cuentas'),
        ('FLUJO', 'Flujo de Efectivo'),
        ('CONCILIACION', 'Conciliación Bancaria'),
        ('GASTOS', 'Gastos por Categoría'),
        ('IMPUESTOS', 'Impuestos del Mes'),
        ('CIERRE', 'Cierre Mensual'),
        # Comercial
        ('CXC_CARTERA', 'CxC / Antigüedad de Saldos'),
        ('COT_PERIODO', 'Cotizaciones por Período'),
        ('RENTABILIDAD', 'Rentabilidad por Evento'),
        ('PAGOS', 'Pagos Recibidos'),
        ('OCUPACION', 'Ocupación'),
        ('DEPOSITOS', 'Depósitos en Garantía'),
        ('CORTESIAS', 'Cortesías y Descuentos'),
        ('KOOXI', 'Agente Kooxi'),
        ('CUMPLIMIENTO', 'Costo de Cumplimiento'),
        # Nómina
        ('NOMINA', 'Nómina por Periodo'),
        ('COMISIONES', 'Comisiones por Periodo'),
        # Facturación
        ('FACTURAS', 'Facturas Emitidas'),
    ]
    FORMATO_CHOICES = [
        ('PDF', 'PDF'),
        ('HTML', 'Vista en Pantalla'),
        ('EXCEL', 'Excel'),
    ]

    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, verbose_name="Tipo de Reporte")
    formato = models.CharField(max_length=10, choices=FORMATO_CHOICES, default='PDF')
    fecha_inicio = models.DateField(verbose_name="Fecha Inicio del Período")
    fecha_fin = models.DateField(verbose_name="Fecha Fin del Período")
    parametros = models.JSONField(
        default=dict, blank=True,
        verbose_name="Parámetros",
        help_text="Filtros aplicados (unidad negocio, cuenta, listing, etc.)"
    )
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True,
        verbose_name="Generado por"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de Generación")

    class Meta:
        verbose_name = "Generado"
        verbose_name_plural = "Historial"
        permissions = [('generar_reportes', 'Puede abrir el Generador de reportes')]
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_tipo_display()} | {self.fecha_inicio} → {self.fecha_fin}"
