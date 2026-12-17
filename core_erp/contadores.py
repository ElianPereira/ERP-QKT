"""
Contadores y candados que no se pierden por volumen (Issue #543, PR 1).

La caché de base de datos de Django borra entradas por orden de `cache_key`
cuando rebasa `MAX_ENTRIES`. Bajo un pico de IPs distintas eso eliminaba el
candado anti-doble-cobro de Openpay y los contadores del login. Aquí cada
operación es una sola sentencia sobre `qkt_contador` (`operaciones.ContadorLimite`),
sin *cull*: lo vencido solo lo borra `purgar_contadores`.

El reloj es `time.time()` de este módulo para que las pruebas lo fijen.
"""
import time

from django.db import connection

TABLA = 'qkt_contador'

# Una sola sentencia: inserta en 1 o suma 1; si el registro ya venció, vuelve
# a empezar. Con `tope`, un contador que ya lo rebasó no se toca (no se cuentan
# las peticiones ya rechazadas) y no devuelve fila.
_SQL = (
    f'INSERT INTO {TABLA} (clave, conteo, expira) VALUES (%s, 1, %s) '  # noqa: S608 -- TABLA es constante
    f'ON CONFLICT (clave) DO UPDATE SET '
    f'conteo = CASE WHEN {TABLA}.expira <= %s THEN 1 ELSE {TABLA}.conteo + 1 END, '
    f'expira = CASE WHEN {TABLA}.expira <= %s THEN EXCLUDED.expira ELSE {TABLA}.expira END'
)


def _ahora():
    return int(time.time())


def incrementar(clave, segundos, tope=None):
    """Suma 1 y devuelve el conteo vigente.

    Con `tope`, un contador que ya va arriba de él se deja igual y devuelve
    `tope + 1` sin escribir.
    """
    ahora = _ahora()
    sql = _SQL
    params = [clave, ahora + int(segundos), ahora, ahora]
    if tope is not None:
        sql += f' WHERE {TABLA}.conteo <= %s OR {TABLA}.expira <= %s'
        params += [int(tope), ahora]
    with connection.cursor() as cursor:
        cursor.execute(sql + ' RETURNING conteo', params)
        fila = cursor.fetchone()
    return fila[0] if fila else int(tope) + 1


def leer(clave):
    """Conteo vigente (0 si no existe o ya venció)."""
    with connection.cursor() as cursor:
        cursor.execute(
            f'SELECT conteo FROM {TABLA} WHERE clave = %s AND expira > %s',  # noqa: S608 -- TABLA es constante
            [clave, _ahora()],
        )
        fila = cursor.fetchone()
    return fila[0] if fila else 0


def borrar(clave):
    with connection.cursor() as cursor:
        cursor.execute(f'DELETE FROM {TABLA} WHERE clave = %s', [clave])  # noqa: S608 -- TABLA es constante


def tomar_candado(clave, segundos):
    """True si este proceso tomó el candado (equivale a `cache.add`)."""
    return incrementar(clave, segundos, tope=1) == 1


def soltar_candado(clave):
    borrar(clave)


def purgar():
    """Borra lo vencido. Devuelve cuántas filas quitó."""
    with connection.cursor() as cursor:
        cursor.execute(f'DELETE FROM {TABLA} WHERE expira <= %s', [_ahora()])  # noqa: S608 -- TABLA es constante
        return cursor.rowcount
