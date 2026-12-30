"""Datos inventados para la prueba de carga local. NUNCA contra producción.

    python manage.py shell < docs/rendimiento/sembrar_datos_carga.py

Crea el usuario «carga» (grupo Encargado, sin 2FA: no es superusuario) y 300 clientes con
una cotización cada uno, para que las listas del admin tengan qué paginar.
"""
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management import call_command

from comercial.models import Cliente, Cotizacion

_db = settings.DATABASES['default']
if 'sqlite' not in _db['ENGINE'] and _db.get('HOST') not in ('127.0.0.1', 'localhost'):
    raise SystemExit('Solo contra una base local.')

call_command('crear_grupos_permisos')
usuario, _ = User.objects.get_or_create(username='carga', defaults={'is_staff': True})
usuario.is_staff = True
usuario.set_password('carga-local-123')
usuario.save()
usuario.groups.add(Group.objects.get(name='Encargado'))

hoy = date.today()
existentes = Cliente.objects.filter(nombre__startswith='Carga ').count()
for i in range(existentes, 300):
    cliente = Cliente.objects.create(nombre=f'Carga {i:03d}', tipo_persona='FISICA', telefono=f'99900{i:05d}')
    Cotizacion.objects.create(
        cliente=cliente, nombre_evento=f'Evento de carga {i}', fecha_evento=hoy + timedelta(days=10 + i),
        num_personas=50, incluye_refrescos=False, incluye_cerveza=False, incluye_licor_nacional=False,
        incluye_licor_premium=False, incluye_cocteleria_basica=False, incluye_cocteleria_premium=False)
print('Listo: usuario «carga» / carga-local-123 y', Cotizacion.objects.count(), 'cotizaciones.')
