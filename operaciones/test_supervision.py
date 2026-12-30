"""Cadencias, tareas de preparación por persona, supervisión y desempeño de las actividades de la Quinta."""
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from comercial.models import Cliente, Cotizacion
from comunicacion import services_agente
from comunicacion.models import MensajeWhatsApp
from core_erp.test_utils import login_superuser_con_totp
from nomina.models import Empleado

from . import services
from . import services_supervision as supervision
from .calendario import describir_cadencia, fechas_en_rango
from .forms import PlantillaChecklistForm
from .models import FotoTarea, ItemChecklist, PlantillaChecklist, PuntoTarea, TareaProgramada

TEL = '525555550009'
OK = type('Comm', (), {'estado': 'ENVIADO', 'proveedor_id': ''})()


class CadenciaTest(SimpleTestCase):
    def _fechas(self, cadencia, dias=(), dia_mes=None, inicio=None, desde=date(2027, 1, 1), hasta=date(2027, 2, 28)):
        return fechas_en_rango(cadencia, list(dias), dia_mes, inicio, desde, hasta)

    def test_quincenal_es_una_semana_si_y_una_no(self):
        # 6/ene/2027 es miércoles: el primer lunes en o después es el 11.
        self.assertEqual(self._fechas('QUINCENAL', [0], inicio=date(2027, 1, 6)),
                         [date(2027, 1, 11), date(2027, 1, 25), date(2027, 2, 8), date(2027, 2, 22)])

    def test_quincenal_con_dos_dias_los_pone_en_la_misma_semana(self):
        self.assertEqual(self._fechas('QUINCENAL', [0, 3], inicio=date(2027, 1, 4), hasta=date(2027, 1, 31)),
                         [date(2027, 1, 4), date(2027, 1, 7), date(2027, 1, 18), date(2027, 1, 21)])

    def test_quincenal_cruza_el_anio_sin_perder_la_cuenta(self):
        fechas = self._fechas('QUINCENAL', [4], inicio=date(2026, 12, 4), desde=date(2026, 12, 1))
        self.assertEqual({(b - a).days for a, b in zip(fechas, fechas[1:])}, {14})

    def test_dos_veces_al_mes(self):
        self.assertEqual(self._fechas('DOS_MES', dia_mes=1, hasta=date(2027, 2, 28)),
                         [date(2027, 1, 1), date(2027, 1, 16), date(2027, 2, 1), date(2027, 2, 16)])

    def test_cada_tres_meses_empieza_en_la_primera_que_toca(self):
        self.assertEqual(self._fechas('TRIMESTRAL', dia_mes=5, inicio=date(2027, 1, 10), hasta=date(2027, 12, 31)),
                         [date(2027, 2, 5), date(2027, 5, 5), date(2027, 8, 5), date(2027, 11, 5)])

    def test_anual_y_antes_de_empezar(self):
        self.assertEqual(self._fechas('ANUAL', dia_mes=5, inicio=date(2027, 3, 1), hasta=date(2028, 12, 31)),
                         [date(2027, 3, 5), date(2028, 3, 5)])
        self.assertEqual(self._fechas('DIARIA', inicio=date(2027, 2, 27)), [date(2027, 2, 27), date(2027, 2, 28)])

    def test_descripcion(self):
        self.assertEqual(describir_cadencia('QUINCENAL', [0, 3], None), 'Cada 2 semanas: lunes y jueves')
        self.assertEqual(describir_cadencia('DOS_MES', [], 1), 'Días 1 y 16 de cada mes')
        self.assertEqual(describir_cadencia('SEMANAL', [], None), 'Sin programar')


class Base(TestCase):
    def setUp(self):
        self.hoy = timezone.localdate()
        self.ana = Empleado.objects.create(nombre='Ana Pech', telefono=TEL)
        self.luis = Empleado.objects.create(nombre='Luis Chan', telefono='525555550010')
        self.jefe = User.objects.create_superuser('jefe', 'jefe@example.com', 'x')
        self.avisos = patch.object(supervision, '_enviar_aviso', return_value=OK).start()
        self.recordatorios = patch.object(services, '_enviar_aviso', return_value=OK).start()
        self.wa = patch.object(services, 'enviar_whatsapp', return_value=OK).start()
        self.addCleanup(patch.stopall)

    def plantilla(self, **k):
        datos = dict(nombre='Alberca', tipo='MANTENIMIENTO_RECURRENTE', cadencia='DIARIA', responsable_default=self.ana)
        p = PlantillaChecklist.objects.create(**{**datos, **k})
        ItemChecklist.objects.create(plantilla=p, orden=1, texto='Aspirar el fondo')
        ItemChecklist.objects.create(plantilla=p, orden=2, texto='Medir el cloro')
        return p

    def tarea(self, terminada=None, **k):
        datos = dict(titulo_propio='Podar', responsable=self.ana, fecha=self.hoy, hora_entrada=time(8), hora_limite=time(12),
                     estado_operativo='ENVIADO')
        t = TareaProgramada.objects.create(**{**datos, **k})
        t.copiar_puntos(['Setos parejos', 'Pasto recogido'])
        if terminada:
            t.completada_en = timezone.make_aware(datetime.combine(t.fecha, terminada))
            t.save()
        return t

    def a_las(self, hora, dia=None):
        return datetime.combine(dia or self.hoy, hora)


class PlantillaTest(Base):
    def test_quincenal_se_genera_solo_su_dia_y_una_vez(self):
        p = self.plantilla(cadencia='QUINCENAL', dias_semana=str(self.hoy.weekday()), fecha_inicio=self.hoy)
        self.assertEqual(services.generar_tareas_mantenimiento(self.hoy), 1)
        self.assertEqual(services.generar_tareas_mantenimiento(self.hoy), 0)
        self.assertEqual(services.generar_tareas_mantenimiento(self.hoy + timedelta(days=7)), 0)
        self.assertEqual(services.generar_tareas_mantenimiento(self.hoy + timedelta(days=14)), 1)
        self.assertEqual([x.texto for x in p.tareas.first().puntos.all()], ['Aspirar el fondo', 'Medir el cloro'])

    def test_plantilla_anterior_con_un_solo_dia_sigue_igual(self):
        p = self.plantilla(cadencia='SEMANAL', dia_semana=3)
        self.assertEqual(p.fechas(date(2027, 1, 4), date(2027, 1, 10)), [date(2027, 1, 7)])

    def _form(self, **k):
        datos = {'nombre': 'X', 'tipo': 'MANTENIMIENTO_RECURRENTE', 'area': 'GENERAL', 'duracion_estimada_horas': '2',
                 'dias_desplazamiento': '0', 'cadencia': 'QUINCENAL', 'activa': 'on'}
        return PlantillaChecklistForm({**datos, **k})

    def test_el_formulario_exige_el_dia_y_guarda_varios(self):
        self.assertIn('dias_semana', self._form().errors)
        self.assertIn('dia_mes', self._form(cadencia='DOS_MES', dia_mes='20').errors)
        form = self._form(dias_semana=['3', '0'])
        self.assertTrue(form.is_valid(), form.errors)
        p = form.save()
        self.assertEqual((p.dias_semana, p.dia_semana, p.fecha_inicio), ('0,3', 0, self.hoy))

    def test_los_servicios_retirados_no_se_ofrecen(self):
        opciones = {v for v, _ in PlantillaChecklistForm().fields['tipo'].choices}
        self.assertNotIn('TURNOVER_HOSPEDAJE', opciones)
        self.assertIn('TURNOVER_PASADIA', opciones)

    def test_un_responsable_que_ya_no_trabaja_no_recibe_la_tarea(self):
        Empleado.objects.filter(pk=self.ana.pk).update(activo=False)
        self.plantilla()
        services.generar_tareas_mantenimiento(self.hoy)
        self.assertIsNone(TareaProgramada.objects.get().responsable)


class PreparacionTest(Base):
    def setUp(self):
        super().setUp()
        self.antes = self.plantilla(nombre='Salón', tipo='TURNOVER_EVENTO', cadencia='')
        self.vispera = self.plantilla(nombre='Jardín', tipo='TURNOVER_EVENTO', cadencia='', dias_desplazamiento=-1,
                                      responsable_default=self.luis, hora_limite_default=time(13))
        self.despues = self.plantilla(nombre='Limpieza de salida', tipo='TURNOVER_EVENTO', cadencia='', dias_desplazamiento=1)
        cliente = Cliente.objects.create(nombre='Cliente')
        self.evento = self.hoy + timedelta(days=10)
        self.cot = Cotizacion.objects.create(cliente=cliente, nombre_evento='Boda', tipo_servicio='EVENTO',
                                             fecha_evento=self.evento, hora_inicio=time(16), estado='CONFIRMADA')

    def _mapa(self):
        return {t.plantilla.nombre: (t.fecha, t.hora_limite, t.responsable.nombre)
                for t in TareaProgramada.objects.vigentes()}

    def test_una_tarea_por_plantilla_con_su_dia_y_su_persona(self):
        services.generar_tareas_turnover(self.cot)
        services.generar_tareas_turnover(self.cot)
        self.assertEqual(self._mapa(), {
            'Salón': (self.evento, time(16), 'Ana Pech'),
            'Jardín': (self.evento - timedelta(days=1), time(13), 'Luis Chan'),
            'Limpieza de salida': (self.evento + timedelta(days=1), time(14), 'Ana Pech')})

    def test_si_cambia_la_fecha_o_la_hora_la_tarea_se_mueve(self):
        services.generar_tareas_turnover(self.cot)
        Cotizacion.objects.filter(pk=self.cot.pk).update(fecha_evento=self.evento + timedelta(days=5), hora_inicio=time(13))
        self.cot.refresh_from_db()
        services.generar_tareas_turnover(self.cot)
        self.assertEqual(TareaProgramada.objects.count(), 3)
        self.assertEqual(self._mapa()['Salón'][:2], (self.evento + timedelta(days=5), time(13)))

    def test_si_ya_se_le_habia_mandado_se_cancela_y_sale_otra(self):
        services.generar_tareas_turnover(self.cot)
        TareaProgramada.objects.update(estado_operativo='ENVIADO')
        Cotizacion.objects.filter(pk=self.cot.pk).update(fecha_evento=self.evento + timedelta(days=5))
        self.cot.refresh_from_db()
        services.generar_tareas_turnover(self.cot)
        self.assertEqual(TareaProgramada.objects.filter(cancelada_en__isnull=False).count(), 3)
        self.assertEqual(self._mapa()['Salón'][0], self.evento + timedelta(days=5))

    def test_mismo_dia_con_otra_hora_se_vuelve_a_mandar(self):
        services.generar_tareas_turnover(self.cot)
        TareaProgramada.objects.update(estado_operativo='ENVIADO')
        services.generar_tareas_turnover(self.cot)
        self.assertFalse(TareaProgramada.objects.exclude(estado_operativo='ENVIADO').exists())
        self.cot.hora_inicio = time(12)
        services.generar_tareas_turnover(self.cot)
        self.assertEqual(TareaProgramada.objects.get(estado_operativo='PENDIENTE').hora_limite, time(12))

    def test_lo_marcado_como_no_se_hara_no_vuelve(self):
        services.generar_tareas_turnover(self.cot)
        supervision.cancelar(TareaProgramada.objects.get(plantilla=self.vispera), self.jefe, 'Llovió')
        services.sincronizar_preparacion(self.hoy)
        self.assertNotIn('Jardín', self._mapa())

    def test_confirmada_de_ultimo_momento_la_vispera_se_hace_hoy_y_no_se_arrastra(self):
        Cotizacion.objects.filter(pk=self.cot.pk).update(fecha_evento=self.hoy)
        self.cot.refresh_from_db()
        services.generar_tareas_turnover(self.cot)
        self.assertEqual(self._mapa()['Jardín'][0], self.hoy)

    def test_una_vispera_sin_hacer_se_queda_en_su_dia(self):
        services.generar_tareas_turnover(self.cot)
        services.generar_tareas_turnover(self.cot, hoy=self.evento)
        self.assertEqual(self._mapa()['Jardín'][0], self.evento - timedelta(days=1))

    def test_una_plantilla_nueva_alcanza_a_los_servicios_ya_confirmados(self):
        services.generar_tareas_turnover(self.cot)
        self.plantilla(nombre='Baños', tipo='TURNOVER_EVENTO', cadencia='')
        self.assertEqual(services.sincronizar_preparacion(self.hoy), 1)
        self.assertEqual(services.sincronizar_preparacion(self.hoy), 0)

    def test_una_venta_cancelada_no_manda_nada(self):
        services.generar_tareas_turnover(self.cot)
        Cotizacion.objects.filter(pk=self.cot.pk).update(estado='CANCELADA')
        services.procesar_pendientes(self.a_las(time(9), self.evento))
        self.wa.assert_not_called()


class EnviosTest(Base):
    def test_no_se_manda_un_checklist_de_un_dia_que_ya_paso(self):
        self.tarea(fecha=self.hoy - timedelta(days=3), estado_operativo='FALLIDO')
        services.procesar_pendientes(self.a_las(time(9)))
        self.wa.assert_not_called()

    def test_recordatorio_una_sola_vez_y_solo_si_falta(self):
        self.tarea()
        self.tarea(terminada=time(10))
        services.procesar_pendientes(self.a_las(time(11)))
        self.recordatorios.assert_not_called()
        for minuto in (20, 35):
            services.procesar_pendientes(self.a_las(time(11, minuto)))
        self.recordatorios.assert_called_once()

    def test_el_mensaje_usa_los_puntos_de_la_tarea_y_pide_la_foto(self):
        p = self.plantilla(pide_foto=True)
        services.generar_tareas_mantenimiento(self.hoy)
        p.items.all().delete()
        [texto] = services.construir_bloques_checklist(TareaProgramada.objects.get())
        self.assertIn('Medir el cloro', texto)
        self.assertIn('manda una foto', texto)


class FotoTest(Base):
    def setUp(self):
        super().setUp()
        patch.object(services, 'descargar_media_wa', return_value=(b'jpg', 'image/jpeg', '.jpg')).start()
        guardar = patch.object(FotoTarea._meta.get_field('archivo'), 'storage')
        from django.core.files.storage import InMemoryStorage
        guardar.new = InMemoryStorage()
        guardar.start()

    def test_la_foto_queda_en_la_tarea_y_con_listo_la_termina(self):
        t = self.tarea(pide_foto=True)
        self.assertTrue(services.espera_foto_de(TEL))
        _, respuesta = services.recibir_foto(TEL, 'm1')
        self.assertIn('Responde LISTO', respuesta)
        services.recibir_foto(TEL, 'm2', 'listo')
        t.refresh_from_db()
        self.assertEqual(t.fotos.count(), 2)
        self.assertIsNotNone(t.completada_en)

    def test_tras_el_listo_sin_foto_la_pide_y_la_siguiente_foto_es_de_esa(self):
        primera = self.tarea(pide_foto=True, hora_limite=time(10))
        self.tarea(titulo_propio='Barrer')
        respuesta = services.marcar_listo(TEL)
        self.assertIn('Falta la foto', respuesta)
        self.assertIn('Sigue: Barrer', respuesta)
        services.recibir_foto(TEL, 'm1')
        self.assertEqual(primera.fotos.count(), 1)

    def test_un_numero_sin_tareas_no_deja_fotos(self):
        self.assertFalse(services.espera_foto_de('525555559999'))
        self.assertEqual(services.recibir_foto('525555559999', 'm1'), (False, None))

    def test_llega_por_el_flujo_de_whatsapp_sin_pasar_por_kooxi(self):
        t = self.tarea()
        conv = services_agente.recibir_mensaje(telefono=TEL, nombre='Ana', texto='', wamid='w1', media_id='m1',
                                               media_mime='image/jpeg')
        with patch.object(services_agente, 'enviar_whatsapp', return_value=OK), \
                patch.object(services_agente, '_cliente_ia') as ia:
            services_agente._atender_pendientes(conv.pk)
        ia.assert_not_called()
        self.assertEqual(t.fotos.count(), 1)
        self.assertTrue(MensajeWhatsApp.objects.filter(texto__contains='Recibí la foto').exists())

    def test_la_foto_se_descarga_solo_con_permiso(self):
        foto = FotoTarea(tarea=self.tarea())
        foto.archivo.save('a.jpg', ContentFile(b'jpg'), save=True)
        url = reverse('descargar_archivo_privado', args=['operaciones', 'fototarea', 'archivo', foto.pk])
        self.client.force_login(User.objects.create_user('nadie', password='x', is_staff=True))
        self.assertEqual(self.client.get(url).status_code, 404)


class RevisionTest(Base):
    def test_regresar_avisa_solo_lo_que_falta_y_se_vuelve_a_entregar(self):
        t = self.tarea(terminada=time(11))
        mal = t.puntos.last()
        with self.captureOnCommitCallbacks(execute=True):
            supervision.pedir_correccion(t, self.jefe, [mal.pk], 'Quedaron hojas')
        aviso = self.avisos.call_args.args[1]
        self.assertEqual(aviso.lineas, ['Pasto recogido', 'Quedaron hojas'])
        t.refresh_from_db()
        self.assertEqual((t.revision, t.completada_en, t.correcciones), ('CORREGIR', None, 1))
        self.assertIn('terminada: Podar', services.marcar_listo(TEL))
        supervision.aprobar(t, self.jefe)
        t.refresh_from_db()
        self.assertEqual(t.situacion(self.a_las(time(23))), 'APROBADA')
        self.assertEqual(PuntoTarea.objects.get(pk=mal.pk).fallas, 1)

    def test_una_regresada_de_ayer_tambien_se_cierra_con_listo(self):
        t = self.tarea(fecha=self.hoy - timedelta(days=1), revision='CORREGIR')
        services.marcar_listo(TEL)
        t.refresh_from_db()
        self.assertEqual(t.situacion(self.a_las(time(9))), 'POR_REVISAR')

    def test_lo_que_no_se_puede(self):
        abierta, lista = self.tarea(), self.tarea(terminada=time(9))
        manana = self.tarea(fecha=self.hoy + timedelta(days=1))
        for intento in (lambda: supervision.aprobar(abierta, self.jefe),
                        lambda: supervision.pedir_correccion(lista, self.jefe, [], ' '),
                        lambda: supervision.reasignar(lista, self.luis),
                        lambda: supervision.marcar_terminada(manana, self.jefe),
                        lambda: supervision.cancelar(abierta, self.jefe, '')):
            with self.assertRaises(ValidationError):
                intento()

    def test_cambiar_de_persona_le_manda_la_lista_a_la_nueva(self):
        t = self.tarea()
        supervision.reasignar(t, self.luis)
        services.procesar_pendientes(self.a_las(time(9)))
        self.assertEqual(self.wa.call_args.kwargs['telefono'], '525555550010')

    def test_actividad_para_hoy_sale_en_cuanto_se_crea(self):
        with patch.object(supervision, 'ahora_local', return_value=self.a_las(time(9))), \
                self.captureOnCommitCallbacks(execute=True):
            t = supervision.crear_actividad(usuario=self.jefe, responsable=self.luis, fecha=self.hoy, hora_limite=time(13),
                                            titulo='Cambiar focos', textos=['Terraza'])
        t.refresh_from_db()
        self.assertEqual((t.estado_operativo, t.created_by), ('ENVIADO', self.jefe))


class TableroTest(Base):
    def test_agrupa_por_persona_y_pone_primero_lo_que_nadie_tiene(self):
        self.tarea()
        self.tarea(responsable=self.luis, terminada=time(11))
        self.tarea(responsable=None)
        d = supervision.tablero(self.hoy, self.a_las(time(13)))
        self.assertEqual([p['nombre'] for p in d['personas']], ['Sin responsable', 'Ana Pech', 'Luis Chan'])
        self.assertEqual((d['total'], d['hechas'], d['pct'], d['atrasadas'], d['por_revisar']), (3, 1, 33, 2, 1))

    def test_lo_que_viene_se_ve_sin_crearlo(self):
        self.plantilla()
        manana = self.hoy + timedelta(days=1)
        d = supervision.tablero(manana, self.a_las(time(9)))
        self.assertEqual(d['personas'][0]['tarjetas'][0]['situacion'], 'PREVISTA')
        self.assertFalse(TareaProgramada.objects.exists())

    def test_hoy_recuerda_lo_que_quedo_sin_revisar(self):
        ayer = self.tarea(fecha=self.hoy - timedelta(days=1), terminada=time(11))
        self.tarea(fecha=self.hoy - timedelta(days=1), terminada=time(11), revision='APROBADA')
        self.assertEqual([t['tarea'] for t in supervision.tablero(self.hoy)['de_antes']], [ayer])

    def test_desempeno(self):
        ayer = self.hoy - timedelta(days=1)
        self.tarea(fecha=ayer, terminada=time(11), revision='APROBADA', revisada_en=timezone.now())
        self.tarea(fecha=ayer, terminada=time(13))                          # tarde
        self.tarea(fecha=ayer)                                              # sin terminar
        self.tarea(fecha=ayer, responsable=self.luis, estado_operativo='FALLIDO')   # no le llegó
        self.tarea(fecha=ayer, cancelada_en=timezone.now())
        d = supervision.rendimiento(ayer - timedelta(days=6), self.hoy, self.a_las(time(0, 1)))
        self.assertEqual((d['total'], d['terminadas'], d['a_tiempo'], d['sin_mandar']), (3, 2, 1, 1))
        self.assertEqual((d['pct_primera'], [p['nombre'] for p in d['personas']]), (100, ['Ana Pech']))

    def test_linea_del_resumen_semanal(self):
        lunes = self.hoy - timedelta(days=self.hoy.weekday() + 7)
        self.assertEqual(supervision.linea_resumen(self.hoy), '')
        self.tarea(fecha=lunes, terminada=time(11))
        self.tarea(fecha=lunes)
        self.assertEqual(supervision.linea_resumen(self.hoy),
                         'Actividades de la Quinta: 1 de 2 terminadas, 1 a tiempo. Sin terminar: Ana Pech 1')


class PantallasTest(Base):
    def setUp(self):
        super().setUp()
        login_superuser_con_totp(self.client, self.jefe)

    def test_todas_abren(self):
        t = self.tarea(terminada=time(11))
        self.plantilla()
        for url in (reverse('operaciones:tablero'), reverse('operaciones:tablero') + '?dia=xx',
                    f"{reverse('operaciones:tablero')}?dia={self.hoy + timedelta(days=3)}",
                    reverse('operaciones:nueva'), reverse('operaciones:desempeno'),
                    reverse('operaciones:actividad', args=[t.pk]), reverse('operaciones:actividad', args=[self.tarea().pk]),
                    reverse('admin:operaciones_plantillachecklist_changelist'),
                    reverse('admin:operaciones_plantillachecklist_add'),
                    reverse('admin:operaciones_plantillachecklist_change', args=[PlantillaChecklist.objects.get().pk]),
                    reverse('admin:operaciones_tareaprogramada_change', args=[t.pk]), '/admin/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_el_texto_del_usuario_sale_escapado(self):
        t = self.tarea(titulo_propio='<script>x</script>')
        for url in (reverse('operaciones:tablero'), reverse('operaciones:actividad', args=[t.pk])):
            self.assertNotContains(self.client.get(url), '<script>x</script>')

    def test_acciones(self):
        t = self.tarea()
        url = reverse('operaciones:accion', args=[t.pk])
        self.client.post(url, {'accion': 'reasignar', 'responsable': self.luis.pk})
        self.client.post(url, {'accion': 'terminada', 'hora': '00:00'})
        self.client.post(url, {'accion': 'aprobar'})
        t.refresh_from_db()
        self.assertEqual((t.responsable, t.revision, t.revisada_por), (self.luis, 'APROBADA', self.jefe))
        self.assertTrue(t.a_tiempo)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_nueva_actividad(self):
        datos = {'titulo': 'Cambiar focos', 'textos': 'Terraza\n\nCocina', 'area': 'INSTALACIONES',
                 'responsable': self.luis.pk, 'fecha': self.hoy.isoformat(), 'hora_limite': '13:00'}
        self.client.post(reverse('operaciones:nueva'), datos)
        t = TareaProgramada.objects.get()
        self.assertEqual((t.titulo, t.textos()), ('Cambiar focos', ['Terraza', 'Cocina']))
        r = self.client.post(reverse('operaciones:nueva'), {**datos, 'titulo': ''})
        self.assertContains(r, 'Escribe la actividad o elige una plantilla.')

    def test_duplicar_plantilla(self):
        p = self.plantilla()
        self.client.post(reverse('admin:operaciones_plantillachecklist_changelist'),
                         {'action': 'duplicar', '_selected_action': [p.pk]})
        copia = PlantillaChecklist.objects.get(nombre='Alberca (copia)')
        self.assertEqual((copia.activa, copia.items.count(), p.items.count()), (False, 2, 2))

    def test_el_encargado_supervisa_y_el_vendedor_no_entra(self):
        call_command('crear_grupos_permisos', verbosity=0)
        t = self.tarea(terminada=time(11))
        for grupo, estado in (('Encargado', 200), ('Ventas', 403), ('Contabilidad', 403)):
            usuario = User.objects.create_user(f'u{grupo}', password='x', is_staff=True)
            usuario.groups.add(Group.objects.get(name=grupo))
            self.client.force_login(usuario)
            for nombre, args in (('tablero', []), ('nueva', []), ('desempeno', []), ('actividad', [t.pk])):
                self.assertEqual(self.client.get(reverse(f'operaciones:{nombre}', args=args)).status_code, estado, (grupo, nombre))
            r = self.client.post(reverse('operaciones:accion', args=[t.pk]), {'accion': 'nada'})
            self.assertEqual(r.status_code, 302 if estado == 200 else 403)
        self.client.force_login(User.objects.get(username='uEncargado'))
        self.assertEqual(self.client.get(reverse('admin:operaciones_ejecucioncron_changelist')).status_code, 403)
