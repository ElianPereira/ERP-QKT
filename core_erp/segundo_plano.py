"""Trabajo lento fuera de la petición, en pools de hilos acotados (Issue #543, PR 4).

Antes cada mensaje de WhatsApp abría un hilo nuevo sin límite y el cotizador
mandaba correos y WhatsApp dentro de la petición del cliente: un pico de
solicitudes se convertía en un pico de hilos y de conexiones a la base.

- Cada proceso de gunicorn tiene sus propios pools (con `--preload` el maestro
  importa la app antes de bifurcar, por eso se crean al primer uso y se
  rehacen si cambió el pid).
- La cola de cada pool es finita: si se llena, el trabajo corre en el hilo de
  quien llama. Nunca se tira un aviso; en el peor caso esa petición tarda.
- Cada tarea cierra su conexión a la base al terminar: un hilo ocioso del pool
  no se queda con una conexión abierta (son hasta 7 hilos por proceso).
- Al apagar el proceso (deploy o `--max-requests`) Python espera a que el pool
  termine lo que ya tenía en cola, dentro del tiempo de gracia de gunicorn.
- `enviar` agenda en `transaction.on_commit`: el hilo solo ve datos ya
  confirmados. En autocommit corre de inmediato.
- En las pruebas (`SEGUNDO_PLANO_SINCRONO`) todo corre en línea, como antes.
"""
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.db import close_old_connections, connection, transaction

logger = logging.getLogger(__name__)

# nombre → (hilos por proceso, tareas en espera como máximo)
POOLS = {
    'avisos': (2, 200),   # correos y WhatsApp de notificaciones
    'agente': (4, 200),   # respuestas de Kooxi (esperan a que el cliente termine y luego al modelo)
    'general': (1, 50),   # procesos esporádicos (estado de cuenta por correo)
}

_candado = threading.Lock()
_pools = {}  # nombre → (pid, executor, semáforo)


def _pool(nombre):
    pid = os.getpid()
    actual = _pools.get(nombre)
    if actual and actual[0] == pid:
        return actual
    with _candado:
        actual = _pools.get(nombre)
        if actual and actual[0] == pid:
            return actual
        hilos, cola = POOLS[nombre]
        actual = (pid, ThreadPoolExecutor(max_workers=hilos, thread_name_prefix=f'qkt-{nombre}'),
                  threading.BoundedSemaphore(hilos + cola))
        _pools[nombre] = actual
        return actual


def _correr(fn, args, kwargs, etiqueta):
    try:
        fn(*args, **kwargs)
    except Exception:
        logger.exception('Segundo plano: falló %s', etiqueta)


def _en_hilo(fn, args, kwargs, etiqueta, semaforo):
    close_old_connections()
    try:
        _correr(fn, args, kwargs, etiqueta)
    finally:
        connection.close()
        semaforo.release()


def ejecutar(nombre, fn, *args, **kwargs):
    """Manda `fn(*args, **kwargs)` al pool `nombre` ya, sin esperar al commit.

    Un fallo de `fn` queda en el log y nunca llega a quien llama.
    """
    etiqueta = getattr(fn, '__qualname__', repr(fn))
    if getattr(settings, 'SEGUNDO_PLANO_SINCRONO', False):
        _correr(fn, args, kwargs, etiqueta)
        return
    _pid, executor, semaforo = _pool(nombre)
    if not semaforo.acquire(blocking=False):
        logger.warning('Segundo plano: la cola «%s» está llena; %s corre en la petición', nombre, etiqueta)
        _correr(fn, args, kwargs, etiqueta)
        return
    try:
        executor.submit(_en_hilo, fn, args, kwargs, etiqueta, semaforo)
    except RuntimeError:  # el intérprete está cerrando
        semaforo.release()
        _correr(fn, args, kwargs, etiqueta)


def enviar(nombre, fn, *args, **kwargs):
    """Como `ejecutar`, pero hasta que la transacción actual se confirme."""
    transaction.on_commit(lambda: ejecutar(nombre, fn, *args, **kwargs))
