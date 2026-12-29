from django.urls import path

from . import views_tablero as views

app_name = 'operaciones'

urlpatterns = [
    path('actividades/', views.tablero, name='tablero'),
    path('actividades/nueva/', views.nueva, name='nueva'),
    path('actividades/desempeno/', views.desempeno, name='desempeno'),
    path('actividades/<int:pk>/', views.actividad, name='actividad'),
    path('actividades/<int:pk>/accion/', views.accion, name='accion'),
]
