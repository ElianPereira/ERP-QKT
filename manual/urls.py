from django.urls import path, re_path

from . import views

app_name = 'manual'

# `pdf/` va antes que la sección por nombre: ninguna sección puede llamarse «pdf».
urlpatterns = [
    path('', views.indice, name='indice'),
    path('pdf/', views.pdf, name='pdf'),
    # `descargamanual/` es la lista «Descargas» del admin: si esta ruta la atrapara, daría 404.
    re_path(r'^(?!descargamanual/)(?P<slug>[-a-zA-Z0-9_]+)/$', views.seccion, name='seccion'),
]
