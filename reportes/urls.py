"""
URLs del Módulo de Reportes
============================
ERP Quinta Ko'ox Tanil
"""
from django.urls import path

from . import views

app_name = 'reportes'

urlpatterns = [
    # Selector principal
    path('', views.selector_reportes, name='selector'),

    # Contabilidad
    path('balanza/', views.reporte_balanza, name='balanza'),
    path('estado-resultados/', views.reporte_estado_resultados, name='estado_resultados'),
    path('balance-general/', views.reporte_balance_general, name='balance_general'),
    path('libro-mayor/', views.reporte_libro_mayor, name='libro_mayor'),
    path('auxiliar/', views.reporte_auxiliar, name='auxiliar'),

    # Comercial
    path('cxc/', views.reporte_cxc, name='cxc'),
    path('cotizaciones/', views.reporte_cotizaciones, name='cotizaciones'),
    path('rentabilidad/', views.reporte_rentabilidad, name='rentabilidad'),
    path('pagos/', views.reporte_pagos, name='pagos'),

    # Facturación
    path('facturas/', views.reporte_facturas, name='facturas'),

    # Fase 5 (Issue #373)
    path('nomina/', views.reporte_nomina, name='nomina'),
    path('comisiones/', views.reporte_comisiones, name='comisiones'),
    path('gastos/', views.reporte_gastos, name='gastos'),
    path('impuestos/', views.reporte_impuestos, name='impuestos'),
    path('cierre/', views.reporte_cierre, name='cierre'),
    path('flujo/', views.reporte_flujo, name='flujo'),
    path('ocupacion/', views.reporte_ocupacion, name='ocupacion'),
    path('depositos/', views.reporte_depositos, name='depositos'),
    path('cumplimiento-costo/', views.reporte_cumplimiento_costo, name='cumplimiento_costo'),
    path('cortesias/', views.reporte_cortesias, name='cortesias'),
    path('conciliacion/', views.reporte_conciliacion, name='conciliacion'),
    path('kooxi/', views.reporte_kooxi, name='kooxi'),
]
