from django.urls import path

from . import views_eventuales as v

app_name = 'eventuales'

urlpatterns = [
    path('', v.inicio, name='inicio'),
    path('evento/<int:pk>/', v.evento, name='evento'),
    path('persona/nueva/', v.persona, name='persona_nueva'),
    path('persona/<int:pk>/', v.persona, name='persona'),
    path('turno/<int:pk>/<str:accion>/', v.accion_turno, name='accion'),
    path('turno/<int:pk>/pdf/<str:tipo>/', v.documento, name='documento'),
    path('pagos/', v.pagos, name='pagos'),
    path('pagos/<int:pk>/', v.pago, name='pago'),
    path('pagos/<int:pk>/excel/', v.pago_excel, name='pago_excel'),
    path('cuotas/', v.cuotas, name='cuotas'),
]
