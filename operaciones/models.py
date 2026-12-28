"""
Módulo de organización de actividades (Issue #257).

El colaborador solo usa WhatsApp (decisión del propietario: no quieren otra
interfaz): recibe su lista, contesta LISTO y, si se le pide, manda una foto.
La supervisión vive en el ERP (`operaciones/views_tablero.py`): el encargado
revisa punto por punto, aprueba o regresa la actividad con lo que falta.
"""
from datetime import datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core_erp.storages_qkt import storage_privado

from .calendario import describir_cadencia, fechas_en_rango
from .constantes import HORAS_ANTES_ENVIO_OPERATIVO

AREAS = [
    ('GENERAL', 'General'),
    ('ALBERCA', 'Alberca'),
    ('JARDIN', 'Jardines'),
    ('BANOS', 'Baños'),
    ('COCINA', 'Cocina y barra'),
    ('HABITACIONES', 'Habitaciones'),
    ('SALON', 'Salón y mobiliario'),
    ('INSTALACIONES', 'Instalaciones y equipo'),
]


class PlantillaChecklist(models.Model):
    TIPO_CHOICES = [
        ('TURNOVER_EVENTO', 'Preparación — Evento'),
        ('TURNOVER_PASADIA', 'Preparación — Pasadía'),
        ('TURNOVER_HOSPEDAJE', 'Preparación — Hospedaje'),
        ('TURNOVER_ARRENDAMIENTO', 'Preparación — Arrendamiento'),
        ('MANTENIMIENTO_RECURRENTE', 'Mantenimiento recurrente'),
    ]
    CADENCIA_CHOICES = [
        ('DIARIA', 'Diaria'),
        ('SEMANAL', 'Semanal'),
        ('QUINCENAL', 'Quincenal (cada 2 semanas)'),
        ('DOS_MES', 'Dos veces al mes (día fijo y 15 días después)'),
        ('MENSUAL', 'Mensual'),
        ('BIMESTRAL', 'Cada 2 meses'),
        ('TRIMESTRAL', 'Cada 3 meses'),
        ('SEMESTRAL', 'Cada 6 meses'),
        ('ANUAL', 'Una vez al año'),
    ]
    CADENCIAS_POR_SEMANA = ('SEMANAL', 'QUINCENAL')
    CADENCIAS_POR_MES = ('DOS_MES', 'MENSUAL', 'BIMESTRAL', 'TRIMESTRAL', 'SEMESTRAL', 'ANUAL')
    DIAS_SEMANA = [
        (0, 'Lunes'), (1, 'Martes'), (2, 'Miércoles'), (3, 'Jueves'),
        (4, 'Viernes'), (5, 'Sábado'), (6, 'Domingo'),
    ]

    # Tipos de preparación: uno por tipo de servicio, mismo criterio que
    # comercial.Cotizacion.TIPO_SERVICIO_CHOICES. Un servicio puede tener varias
    # plantillas activas: así cada persona recibe solo lo suyo.
    TIPOS_TURNOVER = (
        'TURNOVER_EVENTO', 'TURNOVER_PASADIA',
        'TURNOVER_HOSPEDAJE', 'TURNOVER_ARRENDAMIENTO',
    )
    # tipo_servicio de Cotizacion -> tipo de PlantillaChecklist de turnover.
    TIPO_POR_SERVICIO = {
        'EVENTO': 'TURNOVER_EVENTO',
        'PASADIA': 'TURNOVER_PASADIA',
        'HOSPEDAJE': 'TURNOVER_HOSPEDAJE',
        'ARRENDAMIENTO': 'TURNOVER_ARRENDAMIENTO',
    }

    nombre = models.CharField(max_length=150)
    tipo = models.CharField(max_length=30, choices=TIPO_CHOICES)
    area = models.CharField(max_length=15, choices=AREAS, default='GENERAL', db_default='GENERAL', verbose_name='Área')
    encabezado = models.CharField(
        max_length=100, blank=True,
        help_text="Título del mensaje, ej. 'Preparación — Hospedaje'. Vacío usa el nombre.",
    )
    responsable_default = models.ForeignKey(
        'nomina.Empleado', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='plantillas_checklist', verbose_name='Responsable',
    )
    pide_foto = models.BooleanField(
        default=False, db_default=False, verbose_name='Pedir foto al terminar',
        help_text='El mensaje le pide mandar una foto por WhatsApp; la ves al revisar la actividad.',
    )
    dias_desplazamiento = models.SmallIntegerField(
        default=0, db_default=0, verbose_name='Días respecto al servicio',
        help_text='0 = el mismo día, antes de que empiece. -1 = un día antes. 1 = al día siguiente (limpieza de salida).',
    )
    duracion_estimada_horas = models.DecimalField(
        max_digits=4, decimal_places=1, default=2.0,
        help_text="Cuánto antes de la hora límite debe entrar el colaborador a preparar.",
        verbose_name='Duración estimada (horas)',
    )
    hora_limite_default = models.TimeField(
        null=True, blank=True,
        help_text="Vacía = 2:00 p.m. En la preparación del mismo día se usa la hora de inicio del servicio.",
        verbose_name='Hora límite',
    )
    cadencia = models.CharField(
        max_length=10, choices=CADENCIA_CHOICES, blank=True, verbose_name='Cada cuánto',
    )
    # `dias_semana` («0,3» = lunes y jueves) sustituye a `dia_semana`, que se conserva con el
    # primer día mientras la versión anterior siga atendiendo durante un deploy.
    dia_semana = models.IntegerField(
        null=True, blank=True, choices=DIAS_SEMANA, editable=False, verbose_name='Día de la semana',
    )
    dias_semana = models.CharField(max_length=13, blank=True, default='', db_default='', verbose_name='Días de la semana')
    dia_mes = models.IntegerField(
        null=True, blank=True,
        help_text="Del 1 al 28. Con dos veces al mes, del 1 al 13: la segunda cae 15 días después (1 y 16).",
        verbose_name='Día del mes',
    )
    fecha_inicio = models.DateField(
        null=True, blank=True, verbose_name='Empieza el',
        help_text='Desde esta fecha se cuentan las semanas y los meses. Vacía = empieza hoy.',
    )
    activa = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Plantilla de checklist"
        verbose_name_plural = "Plantillas"
        ordering = ['tipo', 'nombre']

    def __str__(self):
        return self.nombre

    def es_turnover(self):
        return self.tipo in self.TIPOS_TURNOVER

    def dias(self) -> list:
        """Días de la semana elegidos (0 = lunes)."""
        if self.dias_semana:
            return sorted(int(d) for d in self.dias_semana.split(','))
        return [] if self.dia_semana is None else [self.dia_semana]

    def fechas(self, desde, hasta) -> list:
        """Fechas en que toca este mantenimiento entre `desde` y `hasta` (incluidas)."""
        if self.es_turnover():
            return []
        return fechas_en_rango(self.cadencia, self.dias(), self.dia_mes, self.fecha_inicio, desde, hasta)

    def describir(self) -> str:
        """«Cada 2 semanas, lunes» o «1 día antes del servicio»."""
        if not self.es_turnover():
            return describir_cadencia(self.cadencia, self.dias(), self.dia_mes)
        n = self.dias_desplazamiento
        if n == 0:
            return 'Antes de cada servicio'
        return f"{abs(n)} día{'s' if abs(n) != 1 else ''} {'antes' if n < 0 else 'después'} del servicio"

    def clean(self):
        if self.es_turnover():
            return
        errores = {}
        if not self.cadencia:
            errores['cadencia'] = 'Elige cada cuánto se hace.'
        elif self.cadencia in self.CADENCIAS_POR_SEMANA and not self.dias():
            errores['dias_semana'] = 'Elige al menos un día de la semana.'
        elif self.cadencia in self.CADENCIAS_POR_MES:
            tope = 13 if self.cadencia == 'DOS_MES' else 28
            if self.dia_mes is None or not 1 <= self.dia_mes <= tope:
                errores['dia_mes'] = f'Elige un día del 1 al {tope}.'
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        if self.dias_semana:
            self.dia_semana = self.dias()[0]
        if self.fecha_inicio is None and self.cadencia in ('QUINCENAL', 'BIMESTRAL', 'TRIMESTRAL', 'SEMESTRAL', 'ANUAL'):
            self.fecha_inicio = timezone.localdate()
        super().save(*args, **kwargs)

    def titulo_mensaje(self):
        return self.encabezado or self.nombre


class ItemChecklist(models.Model):
    plantilla = models.ForeignKey(PlantillaChecklist, on_delete=models.CASCADE, related_name='items')
    orden = models.PositiveIntegerField(
        default=1, help_text="Orden de ejecución física, no alfabético.",
    )
    texto = models.CharField(
        max_length=300,
        help_text="Verbo + objeto + criterio de terminado. Ej. 'Tallar y trapear "
                   "los 2 baños — sin manchas ni cabello en el piso'.",
    )

    class Meta:
        verbose_name = "Tarea del checklist"
        verbose_name_plural = "Tareas del checklist"
        ordering = ['plantilla', 'orden']

    def __str__(self):
        return f"{self.orden}. {self.texto}"


class TareaQuerySet(models.QuerySet):
    def vigentes(self):
        """Las que sí se van a hacer: ni canceladas ni de una venta cancelada."""
        return self.filter(cancelada_en__isnull=True).exclude(cotizacion__estado='CANCELADA')


class TareaProgramada(models.Model):
    ESTADO_ENVIO = [
        ('NO_APLICA', 'No aplica'),
        ('PENDIENTE', 'Pendiente'),
        ('ENVIADO', 'Enviado'),
        ('FALLIDO', 'Fallido'),
    ]

    REVISION = [
        ('PENDIENTE', 'Sin revisar'),
        ('APROBADA', 'Aprobada'),
        ('CORREGIR', 'Por corregir'),
    ]
    # Situación que se pinta en el tablero (se calcula, no se guarda).
    SITUACIONES = {
        'CANCELADA': 'No se hará',
        'APROBADA': 'Aprobada',
        'CORREGIR': 'Por corregir',
        'POR_REVISAR': 'Por revisar',
        'ATRASADA': 'Atrasada',
        'EN_CURSO': 'En curso',
        'PROGRAMADA': 'Programada',
    }

    # Sin plantilla = actividad única capturada en el tablero: lleva su propio título.
    plantilla = models.ForeignKey(PlantillaChecklist, on_delete=models.PROTECT, related_name='tareas',
                                  null=True, blank=True)
    titulo_propio = models.CharField(max_length=150, blank=True, default='', db_default='', verbose_name='Actividad')
    area = models.CharField(max_length=15, choices=AREAS, default='GENERAL', db_default='GENERAL', verbose_name='Área')
    pide_foto = models.BooleanField(default=False, db_default=False, verbose_name='Pide foto')
    cotizacion = models.ForeignKey(
        'comercial.Cotizacion', on_delete=models.CASCADE, null=True, blank=True,
        related_name='tareas_operativas',
        help_text="La cotización cuyo servicio se está preparando.",
        verbose_name='Cotización',
    )
    responsable = models.ForeignKey(
        'nomina.Empleado', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='tareas_programadas',
    )
    fecha = models.DateField(help_text="Día en que se ejecuta la tarea.")
    hora_entrada = models.TimeField(help_text="Hora de entrada del colaborador ese día.")
    hora_limite = models.TimeField(help_text="Hora límite para tener todo listo.", verbose_name='Hora límite')
    requiere_tiempo_extra = models.BooleanField(default=False)

    # Tres envíos independientes por tarea: el aviso de horario especial (solo
    # si requiere_tiempo_extra), el checklist operativo al responsable, y el
    # resumen anticipado al propietario. Cada uno se reintenta por su cuenta.
    estado_aviso_horario = models.CharField(max_length=10, choices=ESTADO_ENVIO, default='NO_APLICA')
    estado_operativo = models.CharField(max_length=10, choices=ESTADO_ENVIO, default='PENDIENTE')
    estado_resumen_propietario = models.CharField(max_length=10, choices=ESTADO_ENVIO, default='PENDIENTE')

    # «Listo» por WhatsApp (Issue #428): el responsable avisa que terminó.
    completada_en = models.DateTimeField(null=True, blank=True, verbose_name='Completada')
    completada_por_telefono = models.CharField(max_length=20, blank=True, verbose_name='Completada desde el teléfono')
    completada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='La marcó como terminada')
    recordatorio_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name='Recordatorio enviado')

    # Supervisión: quien revisa aprueba o regresa la actividad.
    revision = models.CharField(max_length=10, choices=REVISION, default='PENDIENTE', db_default='PENDIENTE',
                                verbose_name='Revisión')
    revisada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='Revisada por')
    revisada_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name='Revisada')
    nota_revision = models.CharField(max_length=300, blank=True, default='', db_default='', verbose_name='Nota de la revisión')
    correcciones = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name='Veces que se regresó')

    # «No se hará»: nunca se borra, queda con quién y por qué.
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name='Cancelada')
    cancelada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='Cancelada por')
    motivo_cancelacion = models.CharField(max_length=200, blank=True, default='', db_default='', verbose_name='Motivo')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='Creada por')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Creado el')
    updated_at = models.DateTimeField(auto_now=True, null=True, verbose_name='Actualizado')

    objects = TareaQuerySet.as_manager()

    class Meta:
        verbose_name = "Tarea programada"
        verbose_name_plural = "Tareas"
        ordering = ['-fecha', 'hora_entrada']
        unique_together = [('plantilla', 'cotizacion', 'fecha')]
        indexes = [
            models.Index(fields=['fecha', 'responsable']),
            models.Index(fields=['estado_operativo']),
            models.Index(fields=['estado_resumen_propietario']),
            models.Index(fields=['estado_aviso_horario']),
        ]

    def __str__(self):
        quien = self.responsable.nombre if self.responsable else 'sin asignar'
        return f"{self.titulo} — {self.fecha} ({quien})"

    @property
    def titulo(self) -> str:
        return self.titulo_propio or (self.plantilla.titulo_mensaje() if self.plantilla else 'Actividad')

    @property
    def limite(self) -> datetime:
        """Fecha y hora límite, sin zona (hora de Mérida), como se guardan sus partes."""
        return datetime.combine(self.fecha, self.hora_limite)

    @property
    def a_tiempo(self) -> bool:
        """Terminada antes de su hora límite."""
        if not self.completada_en:
            return False
        return timezone.localtime(self.completada_en).replace(tzinfo=None, second=0, microsecond=0) <= self.limite

    def situacion(self, ahora: datetime) -> str:
        """Clave de SITUACIONES a la hora local `ahora` (sin zona)."""
        if self.cancelada_en or (self.cotizacion and self.cotizacion.estado == 'CANCELADA'):
            return 'CANCELADA'
        if self.completada_en:
            return 'APROBADA' if self.revision == 'APROBADA' else 'POR_REVISAR'
        if self.revision == 'CORREGIR':
            return 'CORREGIR'
        if ahora > self.limite:
            return 'ATRASADA'
        return 'EN_CURSO' if ahora >= datetime.combine(self.fecha, self.hora_entrada) else 'PROGRAMADA'

    def textos(self, solo_mal: bool = False) -> list:
        """Lo que hay que hacer. Una tarea anterior a los puntos propios lee los de su plantilla."""
        puntos = list(self.puntos.all())
        if not puntos and self.plantilla_id:
            return list(self.plantilla.items.values_list('texto', flat=True))
        return [p.texto for p in puntos if not solo_mal or p.resultado == 'MAL']

    def copiar_puntos(self, textos=None) -> None:
        """Copia los puntos a la tarea: cambiar la plantilla después no altera lo ya asignado ni su revisión."""
        if self.puntos.exists():
            return
        if textos is None:
            textos = self.plantilla.items.values_list('texto', flat=True) if self.plantilla_id else []
        PuntoTarea.objects.bulk_create(
            [PuntoTarea(tarea=self, orden=i, texto=t) for i, t in enumerate(textos, start=1)])

    def hora_envio_operativo(self) -> datetime:
        """Momento en que debe salir el checklist: HORAS_ANTES_ENVIO_OPERATIVO antes de la entrada."""
        return datetime.combine(self.fecha, self.hora_entrada) - timedelta(hours=HORAS_ANTES_ENVIO_OPERATIVO)


class PuntoTarea(models.Model):
    """Un punto de la lista tal como se asignó ese día, con lo que vio quien revisó."""
    RESULTADOS = [('BIEN', 'Bien'), ('MAL', 'Falta')]

    tarea = models.ForeignKey(TareaProgramada, on_delete=models.CASCADE, related_name='puntos', verbose_name='Tarea')
    orden = models.PositiveIntegerField(default=1, verbose_name='Orden')
    texto = models.CharField(max_length=300, verbose_name='Punto')
    resultado = models.CharField(max_length=4, choices=RESULTADOS, blank=True, default='', verbose_name='Resultado')
    fallas = models.PositiveSmallIntegerField(default=0, verbose_name='Veces que faltó')

    class Meta:
        verbose_name = 'Punto de la tarea'
        verbose_name_plural = 'Puntos'
        ordering = ['orden', 'id']
        indexes = [models.Index(fields=['fallas'], condition=Q(fallas__gt=0), name='op_punto_con_fallas')]

    def __str__(self):
        return self.texto


class FotoTarea(models.Model):
    """Foto que el colaborador mandó por WhatsApp como evidencia."""
    tarea = models.ForeignKey(TareaProgramada, on_delete=models.CASCADE, related_name='fotos', verbose_name='Tarea')
    archivo = models.FileField(upload_to='operaciones/fotos/', storage=storage_privado, verbose_name='Archivo')
    media_id = models.CharField(max_length=191, blank=True, verbose_name='ID del archivo en Meta')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Recibida')

    class Meta:
        verbose_name = 'Foto de la tarea'
        verbose_name_plural = 'Fotos'
        ordering = ['id']

    def __str__(self):
        return f'Foto {self.pk} — {self.tarea}'


class EjecucionCron(models.Model):
    """Una corrida de una tarea del programador único (Issue #423).

    La ranura (`programada_para`) es el momento del horario que la corrida
    cubre, no cuándo arrancó: el `UniqueConstraint` sobre (tarea, ranura) es lo
    que impide que dos procesos corran la misma. Es la bitácora: no se edita y
    solo `purgar_ejecuciones_cron` borra lo de más de 45 días.
    """
    ESTADO_CHOICES = [
        ('EN_CURSO', 'En curso'),
        ('EXITO', 'Éxito'),
        ('ERROR', 'Error'),
    ]

    tarea = models.CharField(max_length=60, verbose_name='Tarea', db_index=True)
    programada_para = models.DateTimeField(verbose_name='Ranura programada')
    inicio = models.DateTimeField(verbose_name='Inicio')
    fin = models.DateTimeField(null=True, blank=True, verbose_name='Fin')
    estado = models.CharField(max_length=10, choices=ESTADO_CHOICES, default='EN_CURSO', verbose_name='Estado')
    salida = models.TextField(blank=True, default='', verbose_name='Salida')
    error = models.TextField(blank=True, default='', verbose_name='Error')

    class Meta:
        verbose_name = 'Ejecución'
        verbose_name_plural = 'Ejecuciones'
        ordering = ['-inicio']
        constraints = [
            models.UniqueConstraint(fields=['tarea', 'programada_para'], name='uniq_ejecucioncron_tarea_ranura'),
        ]
        indexes = [models.Index(fields=['tarea', '-programada_para'])]

    def __str__(self):
        return f'{self.tarea} · {self.programada_para:%Y-%m-%d %H:%M}'

    @property
    def duracion(self):
        return (self.fin - self.inicio) if self.fin else None


class ContadorLimite(models.Model):
    """Contadores del rate limit y candados de una sola vez (Issue #543, PR 1).

    Vive aparte de la caché de Django para que ningún *cull* por volumen borre
    un candado de cobro ni regale intentos de login. Se escribe con una sola
    sentencia `INSERT … ON CONFLICT DO UPDATE … RETURNING`
    (`core_erp/contadores.py`) y se purga con `purgar_contadores` del
    programador. `expira` va en segundos desde la época para no depender de la
    zona horaria del motor.
    """
    clave = models.CharField(max_length=250, primary_key=True, verbose_name='Clave')
    conteo = models.PositiveIntegerField(default=0, verbose_name='Conteo')
    expira = models.BigIntegerField(db_index=True, verbose_name='Expira (época)')

    class Meta:
        db_table = 'qkt_contador'
        verbose_name = 'Contador'
        verbose_name_plural = 'Contadores'

    def __str__(self):
        return f'{self.clave} = {self.conteo}'
