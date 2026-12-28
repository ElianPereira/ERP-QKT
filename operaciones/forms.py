from django import forms

from nomina.models import Empleado

from .constantes import HORA_SALIDA_NORMAL
from .models import AREAS, PlantillaChecklist, PuntoTarea

RETIRADOS = ('TURNOVER_HOSPEDAJE', 'TURNOVER_ARRENDAMIENTO')   # Ya no se venden; la plantilla existente se conserva.


class PlantillaChecklistForm(forms.ModelForm):
    dias_semana = forms.TypedMultipleChoiceField(
        choices=PlantillaChecklist.DIAS_SEMANA, coerce=int, required=False, label='Días de la semana',
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'qkt-dias'}))

    class Meta:
        model = PlantillaChecklist
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['dias_semana'] = self.instance.dias()
        if 'tipo' in self.fields:
            self.fields['tipo'].choices = [
                (v, t) for v, t in self.fields['tipo'].choices if v not in RETIRADOS or v == self.instance.tipo]

    def clean_dias_semana(self):
        return ','.join(str(d) for d in sorted(self.cleaned_data['dias_semana']))


class ActividadForm(forms.Form):
    """Una actividad de una sola vez, escrita aquí o tomada de una plantilla."""
    plantilla = forms.ModelChoiceField(
        PlantillaChecklist.objects.filter(activa=True), required=False, empty_label='Ninguna: la escribo aquí',
        label='Usar una plantilla')
    titulo = forms.CharField(max_length=150, required=False, label='Actividad',
                             widget=forms.TextInput(attrs={'placeholder': 'Podar los setos de la entrada'}))
    textos = forms.CharField(
        required=False, label='Qué hay que hacer', help_text='Un punto por renglón. Con plantilla, vacío usa los suyos.',
        widget=forms.Textarea(attrs={'rows': 5}))
    area = forms.ChoiceField(choices=AREAS, label='Área')
    responsable = forms.ModelChoiceField(Empleado.objects.filter(activo=True).order_by('nombre'), label='Responsable')
    fecha = forms.DateField(label='Día', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    hora_limite = forms.TimeField(label='Terminar antes de', initial=HORA_SALIDA_NORMAL,
                                  widget=forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'))
    pide_foto = forms.BooleanField(required=False, label='Pedir foto al terminar')

    def __init__(self, *args, hoy, **kwargs):
        self.hoy = hoy
        super().__init__(*args, **kwargs)
        self.fields['fecha'].widget.attrs['min'] = hoy.isoformat()

    def clean_fecha(self):
        if self.cleaned_data['fecha'] < self.hoy:
            raise forms.ValidationError('Elige hoy o un día que venga.')
        return self.cleaned_data['fecha']

    def clean_textos(self):
        textos = [t.strip() for t in self.cleaned_data['textos'].splitlines() if t.strip()]
        largo = PuntoTarea._meta.get_field('texto').max_length
        if any(len(t) > largo for t in textos):
            raise forms.ValidationError(f'Cada punto lleva hasta {largo} letras: divide el más largo.')
        return textos

    def clean(self):
        datos = super().clean()
        if not datos.get('plantilla') and not datos.get('titulo'):
            self.add_error('titulo', 'Escribe la actividad o elige una plantilla.')
        return datos
