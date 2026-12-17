"""Pools acotados de trabajo en segundo plano (Issue #543, PR 4)."""
import threading
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from core_erp import segundo_plano


@override_settings(SEGUNDO_PLANO_SINCRONO=False)
class PoolTest(SimpleTestCase):
    def setUp(self):
        segundo_plano._pools.clear()

    def tearDown(self):
        for _pid, executor, _sem in segundo_plano._pools.values():
            executor.shutdown(wait=True)
        segundo_plano._pools.clear()

    def _correr_y_esperar(self, nombre, fn, *args):
        hecho = threading.Event()

        def envoltura(*a):
            try:
                fn(*a)
            finally:
                hecho.set()
        segundo_plano.ejecutar(nombre, envoltura, *args)
        self.assertTrue(hecho.wait(5))

    def test_corre_en_otro_hilo(self):
        hilos = []
        self._correr_y_esperar('avisos', lambda: hilos.append(threading.current_thread().name))
        self.assertTrue(hilos[0].startswith('qkt-avisos'))

    def test_un_fallo_queda_en_el_log_y_no_sube(self):
        def falla():
            raise RuntimeError('boom')
        with self.assertLogs('core_erp.segundo_plano', 'ERROR'):
            self._correr_y_esperar('avisos', falla)

    def test_cola_llena_corre_en_la_peticion(self):
        with patch.dict(segundo_plano.POOLS, {'avisos': (1, 0)}):
            soltar = threading.Event()
            ocupado = threading.Event()

            def bloquea():
                ocupado.set()
                soltar.wait(5)
            segundo_plano.ejecutar('avisos', bloquea)
            self.assertTrue(ocupado.wait(5))
            hilos = []
            with self.assertLogs('core_erp.segundo_plano', 'WARNING'):
                segundo_plano.ejecutar('avisos', lambda: hilos.append(threading.current_thread()))
            self.assertEqual(hilos, [threading.current_thread()])
            soltar.set()

    def test_el_cupo_se_libera_al_terminar(self):
        with patch.dict(segundo_plano.POOLS, {'avisos': (1, 0)}):
            for _ in range(3):
                hilos = []
                self._correr_y_esperar('avisos', lambda h=hilos: h.append(threading.current_thread()))
                self.assertNotEqual(hilos, [threading.current_thread()])
                # el cupo se devuelve justo después de la tarea, en el mismo hilo del pool
                semaforo = segundo_plano._pools['avisos'][2]
                for _ in range(100):
                    if semaforo._value == 1:
                        break
                    threading.Event().wait(0.01)
                self.assertEqual(semaforo._value, 1)

    def test_otro_proceso_crea_su_propio_pool(self):
        _pid, primero, _ = segundo_plano._pool('agente')
        with patch('core_erp.segundo_plano.os.getpid', return_value=-1):
            _pid, segundo, _ = segundo_plano._pool('agente')
        self.assertIsNot(primero, segundo)
        segundo.shutdown(wait=True)


class EnviarTest(TestCase):
    def test_espera_al_commit(self):
        llamadas = []
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            segundo_plano.enviar('avisos', llamadas.append, 1)
        self.assertEqual(llamadas, [])
        callbacks[0]()
        self.assertEqual(llamadas, [1])
