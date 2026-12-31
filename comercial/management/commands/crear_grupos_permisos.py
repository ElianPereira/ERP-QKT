"""
Crea los 4 grupos de acceso por puesto (SEC-AUTHZ-001a, Issue #199) y les asigna
los permisos de modelo correspondientes.

Idempotente: usa get_or_create en Group y group.permissions.set(...), así que
correrlo varias veces no duplica nada. No es destructivo, se corre igual en
dev y en producción como parte del despliegue.

Encargado = quien opera la Quinta; Ventas = la vendedora; Contabilidad = el contador;
Staff = los empleados, que solo ven sus propios recibos. Se llamaban Ventas, Vendedor, Contabilidad y
Nómina hasta el 30/12/2026 (los renombró `comercial.0153`, con sus usuarios).

Dirección no es un grupo Django: sigue siendo `is_superuser`, ya el patrón
usado en `importar_historico_view` y `migrar_archivos_privados_view` — un
superusuario pasa cualquier `has_perm`/`permission_required` sin necesitar
permisos explícitos.

`cumplimiento` (Issue #403) tampoco se liga a ningún grupo: por decisión
por defecto solo lo ve Dirección (superusuario). Para abrirlo a un área,
agregar 'cumplimiento' a la lista de apps del grupo correspondiente.

`legal.SolicitudARCO` no se liga a ningún grupo de aquí: conserva su permiso
independiente `legal.ver_identificacion_arco`, asignado a mano por el
propietario a quien gestione ARCO.
"""
from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

VERBOS_ESTANDAR = ('view', 'add', 'change', 'delete')

# grupo -> apps completas a las que accede (todos los modelos, CRUD estándar)
GRUPOS_APPS = {
    'Encargado': ['comercial', 'comunicacion', 'operaciones'],
    'Contabilidad': ['contabilidad', 'facturacion'],
}
# Consulta de otra área que un grupo necesita para su trabajo, además de sus apps completas.
CONSULTA_ADICIONAL = {
    'Encargado': {('reportes', 'reportegenerado'): ('=generar_reportes',)},
    'Contabilidad': {
        ('reportes', 'reportegenerado'): ('=generar_reportes',),
        # Compras (con sus renglones) y el reporte «Gastos por categoría».
        ('comercial', 'compra'): ('view',),
        ('comercial', 'gasto'): ('view',),
        # Recibos de nómina y el reporte «Nómina por periodo».
        ('nomina', 'recibonomina'): ('view',),
    },
}

# Excepciones dentro de un área: (app_label, modelo) -> verbos permitidos,
# en vez de los 4 estándar.
EXCEPCIONES = {
    # De las ventas, el Encargado ve el precio, lo pagado y el saldo; no los costos.
    ('comercial', 'costosbarra'): (),
    # Sube y clasifica facturas; la forma de pago reescribe la póliza y es de Dirección (CompraAdmin).
    ('comercial', 'compra'): ('view', 'add', 'change'),
    # Abre el reporte «Gastos por categoría»: Dirección y el contador.
    ('comercial', 'gasto'): (),
    # Da de alta insumos con su costo; después ya no lo ve (InsumoAdmin).
    ('comercial', 'insumo'): ('view', 'add', 'change'),
    # Avisos a Dirección (márgenes, metas) y preguntas al contador.
    ('comunicacion', 'hallazgo'): (),
    ('comunicacion', 'consultacfdi'): (),
    # La firma de un contrato es evidencia: nadie la edita ni la borra.
    ('comercial', 'firmacontrato'): ('view',),
    # Los movimientos del depósito son evidencia contable: se crean desde
    # las pantallas de recepción y liquidación, nunca a mano.
    ('comercial', 'movimientodeposito'): ('view',),
    # Los pedidos nacen de la venta; pedir, pactar costo y ligar la factura es de Dirección.
    ('comercial', 'pedidoproveedor'): ('view',),
    # Lleva lo que se le paga a cada proveedor: solo Dirección.
    ('comercial', 'solicitudproveedor'): (),
    # Operaciones: el encargado asigna y revisa; nada se borra (una actividad se marca «No se hará»).
    ('operaciones', 'plantillachecklist'): ('view', 'add', 'change'),
    ('operaciones', 'tareaprogramada'): ('view', 'add', 'change'),
    ('operaciones', 'puntotarea'): ('view',),
    ('operaciones', 'fototarea'): ('view',),
    # Bitácora del programador y contadores internos: solo Dirección.
    ('operaciones', 'ejecucioncron'): (),
    ('operaciones', 'contadorlimite'): (),
}


# Grupos con lista explícita (app, modelo) -> verbos, sin recorrer apps completas (Issue #505).
# Ventas: personal de ventas con acceso mínimo. Nunca `delete`; sin Descuento, CostosBarra,
# Compra, contabilidad, facturación, nómina, marketing, indicadores, cumplimiento ni reportes.
# Los productos (y sus tres vistas por línea de negocio) solo en lectura; los costos y márgenes
# los oculta el admin a este grupo (ventas.permisos.es_vendedor).
GRUPOS_EXPLICITOS = {
    'Ventas': {
        ('comercial', 'cliente'): ('view', 'add', 'change'),
        ('comercial', 'cotizacion'): ('view', 'add', 'change'),
        ('comercial', 'itemcotizacion'): ('view', 'add', 'change'),
        ('comercial', 'pago'): ('view', 'add'),
        ('comunicacion', 'visita'): ('view', 'add', 'change'),
        # Contesta los chats de WhatsApp y pausa/reactiva a Kooxi; nunca los borra.
        ('comunicacion', 'conversacionwhatsapp'): ('view', 'change'),
        ('comercial', 'producto'): ('view',),
        ('comercial', 'productoeventos'): ('view',),
        ('comercial', 'productopasadia'): ('view',),
        ('comercial', 'bloqueofecha'): ('view',),
        ('comunicacion', 'horariovisita'): ('view',),
        ('ventas', 'comisioncontratacion'): ('=ver_mis_comisiones',),
    },
    # Staff: ningún permiso de modelo, solo su pantalla «Mis recibos» (nomina/views_recibos.py).
    'Staff': {('nomina', 'recibonomina'): ('=ver_mis_recibos',)},
}


class Command(BaseCommand):
    help = "Crea los grupos Encargado/Ventas/Contabilidad/Staff y asigna sus permisos de modelo."

    def _permisos_explicitos(self, mapa):
        permisos = []
        for (app_label, model_name), verbos in mapa.items():
            for verbo in verbos:
                codename = verbo[1:] if verbo.startswith('=') else f'{verbo}_{model_name}'
                try:
                    permisos.append(Permission.objects.get(
                        content_type__app_label=app_label, content_type__model=model_name, codename=codename))
                except Permission.DoesNotExist:
                    self.stderr.write(self.style.WARNING(
                        f'  Permiso {app_label}.{codename} no existe (¿migraciones al día?), se omite.'))
        return permisos

    def handle(self, *args, **options):
        for nombre_grupo, mapa in GRUPOS_EXPLICITOS.items():
            grupo, creado = Group.objects.get_or_create(name=nombre_grupo)
            permisos = self._permisos_explicitos(mapa)
            grupo.permissions.set(permisos)
            self.stdout.write(self.style.SUCCESS(
                f'{"Creado" if creado else "Actualizado"} grupo "{nombre_grupo}" con {len(permisos)} permisos.'))

        for nombre_grupo, apps_del_grupo in GRUPOS_APPS.items():
            grupo, creado = Group.objects.get_or_create(name=nombre_grupo)
            permisos = self._permisos_explicitos(CONSULTA_ADICIONAL.get(nombre_grupo, {}))

            for app_label in apps_del_grupo:
                app_config = apps.get_app_config(app_label)
                for modelo in app_config.get_models():
                    model_name = modelo._meta.model_name
                    verbos = EXCEPCIONES.get((app_label, model_name), VERBOS_ESTANDAR)
                    for verbo in verbos:
                        codename = f'{verbo}_{model_name}'
                        try:
                            permiso = Permission.objects.get(
                                content_type__app_label=app_label, codename=codename,
                            )
                        except Permission.DoesNotExist:
                            self.stderr.write(self.style.WARNING(
                                f'  Permiso {app_label}.{codename} no existe (¿migraciones al día?), se omite.'
                            ))
                            continue
                        permisos.append(permiso)

            grupo.permissions.set(permisos)
            accion = 'Creado' if creado else 'Actualizado'
            self.stdout.write(self.style.SUCCESS(
                f'{accion} grupo "{nombre_grupo}" con {len(permisos)} permisos.'
            ))
