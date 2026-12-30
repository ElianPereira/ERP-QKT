from datetime import datetime, timedelta
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from core_erp.validadores import FIRMAS_IMAGEN_O_PDF, validar_archivo

from .models import DispersionEventual, Empleado, TurnoEvento
from .services_eventuales import cuentas_de_pago

FIRMAS_CFDI = {**FIRMAS_IMAGEN_O_PDF, b'<?xml': 'xml', b'\xef\xbb\xbf<?xm': 'xml', b'<cfdi': 'xml', b'PK\x03\x04': 'zip'}
MAX_ARCHIVO = 10 * 1024 * 1024


class ArchivoField(forms.FileField):
    """Evidencia: se valida por su firma y se renombra, para no guardar nombres con datos personales."""

    def __init__(self, *, firmas=FIRMAS_IMAGEN_O_PDF, prefijo='evidencia', **kwargs):
        self.firmas, self.prefijo = firmas, prefijo
        super().__init__(required=False, **kwargs)

    def clean(self, data, initial=None):
        archivo = super().clean(data, initial)
        if archivo:
            archivo.name = f'{self.prefijo}.{validar_archivo(archivo, self.firmas, MAX_ARCHIVO)}'
        return archivo


def _fecha(**kwargs):
    return forms.DateField(widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
                           initial=timezone.localdate, **kwargs)


def _hora(**kwargs):
    return forms.TimeField(widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'class': 'form-control'}), **kwargs)


def _pesos(**kwargs):
    return forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0'), localize=False,
                              widget=forms.NumberInput(attrs={'inputmode': 'decimal', 'step': '0.01', 'min': '0'}),
                              **kwargs)


# Orden en que se le piden a la persona: quién es, IMSS y SAT, a dónde se le paga, dónde vive.
GRUPOS_PERSONA = [
    ('Quién es', ['nombre', 'nombre_legal', 'puesto', 'telefono', 'tipo_identificacion', 'numero_identificacion']),
    ('Para el IMSS y el SAT', ['curp', 'nss', 'rfc']),
    ('A dónde se le paga', ['banco', 'clabe']),
    ('Dónde vive', ['calle_numero', 'colonia', 'codigo_postal', 'municipio', 'estado']),
    ('A quién llamar en una emergencia', ['emergencia_nombre', 'emergencia_parentesco', 'emergencia_telefono']),
]
CAMPOS_PERSONA = [campo for _, campos in GRUPOS_PERSONA for campo in campos]


class PersonaForm(forms.ModelForm):
    class Meta:
        model = Empleado
        fields = CAMPOS_PERSONA
        labels = {'nombre': 'Cómo le dicen', 'nombre_legal': 'Nombre completo', 'puesto': 'Qué hace',
                  'nss': 'Número de Seguridad Social (NSS)', 'telefono': 'WhatsApp'}
        help_texts = {
            'nombre': 'Con este nombre aparece en las listas.', 'nombre_legal': 'Igual que en su constancia del SAT.',
            'nss': 'Es suyo aunque nunca haya cotizado. Lo saca gratis en la app IMSS Digital con su CURP.',
            'rfc': 'Está en su Constancia de Situación Fiscal.',
            'clabe': '18 dígitos, de una cuenta a su nombre. No sirve el número de tarjeta.',
            'codigo_postal': 'El de su constancia del SAT: con ese se timbra su nómina.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['puesto'].choices = [c for c in Empleado._meta.get_field('puesto').choices if c[0] != 'VENTAS']
        for campo in ('curp', 'nss', 'rfc', 'clabe', 'numero_identificacion'):
            self.fields[campo].widget.attrs['autocomplete'] = 'off'
        for campo in ('nss', 'clabe', 'codigo_postal', 'telefono', 'emergencia_telefono'):
            self.fields[campo].widget.attrs['inputmode'] = 'numeric'

    def grupos(self):
        return [(titulo, [self[c] for c in campos]) for titulo, campos in GRUPOS_PERSONA]


class HorarioForm(forms.Form):
    fecha = _fecha(label='Día')
    entrada = _hora(label='Entrada')
    salida = _hora(label='Salida', help_text='Si es de madrugada, se toma como del día siguiente.')

    @staticmethod
    def de_turno(turno):
        inicio, fin = timezone.localtime(turno.inicio), timezone.localtime(turno.fin)
        return {'fecha': inicio.date(), 'entrada': inicio.time(), 'salida': fin.time()}

    def clean(self):
        d = super().clean()
        if all(d.get(c) is not None for c in ('fecha', 'entrada', 'salida')):
            dia = d['fecha'] + timedelta(days=1 if d['salida'] <= d['entrada'] else 0)
            d['inicio'] = timezone.make_aware(datetime.combine(d['fecha'], d['entrada']))
            d['fin'] = timezone.make_aware(datetime.combine(dia, d['salida']))
        return d


class TurnoForm(HorarioForm):
    empleado = forms.ModelChoiceField(Empleado.objects.none(), label='Persona', empty_label='Elige…')
    actividad = forms.ChoiceField(choices=TurnoEvento.ACTIVIDADES, label='Qué va a hacer')
    recibe = _pesos(required=False, label='Cuánto quieres que reciba',
                    help_text='Vacío: el mínimo de ley. Incluye descanso, domingo, aguinaldo y vacaciones.')
    field_order = ['empleado', 'actividad', 'fecha', 'entrada', 'salida', 'recibe']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['empleado'].queryset = Empleado.objects.filter(activo=True, contratacion='EVENTUAL').order_by(
            'nombre')
        self.fields['empleado'].label_from_instance = lambda e: e.nombre


class AjusteForm(HorarioForm):
    """Cambiar horario o pago antes del evento."""
    recibe = _pesos(required=False, label='Cuánto quieres que reciba', help_text='Vacío: el mínimo de ley.')


class AsistenciaForm(HorarioForm):
    isr = _pesos(required=False, label='ISR a retener', help_text='Solo si el contador te dio una cantidad.')


class EvidenciaForm(forms.Form):
    fecha = _fecha(label='Fecha')
    archivo = ArchivoField(label='Archivo (PDF o foto)')

    def __init__(self, *args, cfdi=False, prefijo='evidencia', **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['archivo'].prefijo = prefijo
        if cfdi:
            self.fields['archivo'].firmas = FIRMAS_CFDI
            self.fields['archivo'].label = 'Archivo (XML, PDF o ZIP)'


class CuentaField(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        from contabilidad.models import CuentaBancaria

        super().__init__(CuentaBancaria.objects.none(), empty_label='Elige…', **kwargs)

    def __deepcopy__(self, memo):
        campo = super().__deepcopy__(memo)
        campo.queryset = cuentas_de_pago()
        return campo


class PagoForm(forms.ModelForm):
    comprobante = ArchivoField(label='Comprobante (PDF o foto)', prefijo='comprobante')

    class Meta:
        model = DispersionEventual
        fields = ['fecha_pago', 'cargos', 'referencia', 'comprobante']
        widgets = {'fecha_pago': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})}
        help_texts = {'cargos': 'Míralo en tus movimientos de BBVA. Así el estado de cuenta se concilia solo.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha_pago'].required = True
        self.initial['fecha_pago'] = self.initial.get('fecha_pago') or timezone.localdate()


class CuotaForm(forms.Form):
    importe = _pesos(label='Importe de la línea de pago')
    fecha = _fecha(label='Fecha de pago')
    cuenta = CuentaField(label='Cuenta')
    comprobante = ArchivoField(label='Comprobante (PDF o foto)', prefijo='comprobante')

    def clean_importe(self):
        importe = self.cleaned_data['importe']
        if importe <= 0:
            raise ValidationError('Escribe lo que pagaste.')
        return importe
