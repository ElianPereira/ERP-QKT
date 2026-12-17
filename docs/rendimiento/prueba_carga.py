#!/usr/bin/env python3
"""Prueba de carga local: ¿el admin sigue rápido mientras la página pública recibe un pico?

Solo usa la biblioteca estándar. Corre dos fases contra un gunicorn local:

1. Base: solo un usuario del admin navegando (lista de cotizaciones y tablero).
2. Pico: el mismo usuario del admin + N visitantes simultáneos en la landing, el
   cotizador y sus APIs, cada uno con una IP distinta en X-Forwarded-For (así el
   rate limit los cuenta por separado, como en producción).

Mide p50/p95 del admin en cada fase y el volumen y los errores del público.
Criterio: el p95 de cada página del admin en el pico no pasa de su p95 base × 1.25 + 30 ms
(ver prueba_carga.md: el «< 300 ms» del Issue #543 no lo cumple la lista de cotizaciones ni sin carga).

Uso (pasos completos en docs/rendimiento/prueba_carga.md):
    python docs/rendimiento/prueba_carga.py --usuario carga --contrasena carga-local-123
"""
# S310: --base solo acepta http/https (se valida en main). S311: las IP de prueba no son criptografía.
# ruff: noqa: S310, S311
import argparse
import http.cookiejar
import random
import re
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

RUTAS_PUBLICAS = (
    '/', '/cotizar/', '/api/fechas-ocupadas/', '/api/cotizador/productos/?servicio=EVENTO',
    '/aviso-de-privacidad/',
)
RUTAS_ADMIN = ('/admin/', '/admin/comercial/cotizacion/', '/admin/comercial/cliente/')


def _p(valores, q):
    if not valores:
        return float('nan')
    valores = sorted(valores)
    return valores[min(len(valores) - 1, int(round(q * (len(valores) - 1))))]


# gunicorn local habla http, pero la app corre sin DEBUG (como en producción) y espera el
# X-Forwarded-Proto del proxy: se envía en todo y las cookies Secure se aceptan sobre http.
PROXY = {'X-Forwarded-Proto': 'https'}


class _CookiesSobreHttp(http.cookiejar.DefaultCookiePolicy):
    def return_ok_secure(self, cookie, request):
        return True


def entrar_admin(base, usuario, contrasena):
    jar = http.cookiejar.CookieJar(policy=_CookiesSobreHttp())
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = list(PROXY.items())
    pagina = opener.open(base + '/admin/login/').read().decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', pagina).group(1)
    datos = urllib.parse.urlencode({'csrfmiddlewaretoken': token, 'username': usuario,
                                    'password': contrasena, 'next': '/admin/'}).encode()
    referer = base.replace('http://', 'https://', 1) + '/admin/login/'
    req = urllib.request.Request(base + '/admin/login/', data=datos, headers={'Referer': referer})
    respuesta = opener.open(req)
    if '/admin/login/' in respuesta.geturl():
        sys.exit('No se pudo entrar al admin: revisa usuario y contraseña.')
    return opener


def sondear_admin(opener, base, alto, tiempos, errores):
    i = 0
    while not alto.is_set():
        ruta = RUTAS_ADMIN[i % len(RUTAS_ADMIN)]
        i += 1
        inicio = time.perf_counter()
        try:
            r = opener.open(base + ruta, timeout=30)
            r.read()
            if '/admin/login/' in r.geturl():
                errores.append('sesión perdida')
            tiempos.append((ruta, (time.perf_counter() - inicio) * 1000))
        except Exception as e:  # noqa: BLE001 - se reporta, no se detiene la prueba
            errores.append(str(e))
        alto.wait(0.3)


def visitante(base, alto, cuenta, candado, pausa):
    while not alto.is_set():
        siguiente = time.perf_counter() + pausa
        ip = f'10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}'
        req = urllib.request.Request(base + random.choice(RUTAS_PUBLICAS), headers={'X-Forwarded-For': ip, **PROXY})
        inicio = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                r.read()
                codigo = r.status
        except urllib.error.HTTPError as e:
            codigo = e.code
        except Exception:  # noqa: BLE001
            codigo = 'error'
        with candado:
            cuenta['total'] += 1
            cuenta['ms'].append((time.perf_counter() - inicio) * 1000)
            if codigo != 200:
                cuenta['fallas'][codigo] = cuenta['fallas'].get(codigo, 0) + 1
        alto.wait(max(0, siguiente - time.perf_counter()))


def fase(base, opener, segundos, publico, rps):
    alto = threading.Event()
    tiempos, errores = [], []
    cuenta, candado = {'total': 0, 'ms': [], 'fallas': {}}, threading.Lock()
    hilos = [threading.Thread(target=sondear_admin, args=(opener, base, alto, tiempos, errores))]
    hilos += [threading.Thread(target=visitante, args=(base, alto, cuenta, candado, publico / rps if rps else 0))
              for _ in range(publico)]
    for h in hilos:
        h.start()
    time.sleep(segundos)
    alto.set()
    for h in hilos:
        h.join()
    return tiempos, errores, cuenta


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--base', default='http://127.0.0.1:8080')
    ap.add_argument('--usuario', required=True)
    ap.add_argument('--contrasena', required=True)
    ap.add_argument('--publico', type=int, default=40, help='visitantes simultáneos en el pico')
    ap.add_argument('--segundos', type=int, default=60, help='duración de cada fase')
    ap.add_argument('--rps', type=float, default=100,
                    help='peticiones públicas por segundo en total (0 = sin tope, lo más rápido posible)')
    a = ap.parse_args()
    if urllib.parse.urlsplit(a.base).scheme not in ('http', 'https'):
        sys.exit('--base debe empezar con http:// o https://')

    opener = entrar_admin(a.base, a.usuario, a.contrasena)
    resultados = {}
    for nombre, publico in (('base', 0), ('pico', a.publico)):
        print(f'Fase {nombre}: {publico} visitantes, {a.segundos} s…', flush=True)
        resultados[nombre] = fase(a.base, opener, a.segundos, publico, a.rps)

    print()
    for nombre, (tiempos, errores, cuenta) in resultados.items():
        ms = [t for _r, t in tiempos]
        print(f'[{nombre}] admin: {len(ms)} peticiones, p50 {_p(ms, .5):.0f} ms, '
              f'p95 {_p(ms, .95):.0f} ms, máx {max(ms, default=0):.0f} ms, errores {len(errores)}')
        for ruta in RUTAS_ADMIN:
            de_ruta = [t for r, t in tiempos if r == ruta]
            print(f'    {ruta:32} p50 {_p(de_ruta, .5):6.0f} ms   p95 {_p(de_ruta, .95):6.0f} ms')
        if cuenta['total']:
            seg = a.segundos
            print(f'[{nombre}] público: {cuenta["total"]} peticiones ({cuenta["total"] / seg:.0f}/s), '
                  f'p50 {statistics.median(cuenta["ms"]):.0f} ms, p95 {_p(cuenta["ms"], .95):.0f} ms, '
                  f'no-200 {cuenta["fallas"] or "ninguna"}')
    # Criterio: el pico no degrada el admin. Cada ruta conserva su p95 de la fase base con
    # 25 % de holgura (+30 ms para las páginas ligeras, donde unos milisegundos son ruido).
    cumple = True
    for ruta in RUTAS_ADMIN:
        base = _p([t for r, t in resultados['base'][0] if r == ruta], .95)
        pico = _p([t for r, t in resultados['pico'][0] if r == ruta], .95)
        tope = base * 1.25 + 30
        ok = pico <= tope
        cumple &= ok
        print(f'{"OK " if ok else "MAL"} {ruta:32} p95 {base:.0f} → {pico:.0f} ms (tope {tope:.0f} ms)')
    print(f'\nCriterio (el pico no degrada el admin): {"CUMPLE" if cumple else "NO CUMPLE"}')
    sys.exit(0 if cumple else 1)

if __name__ == '__main__':
    main()
