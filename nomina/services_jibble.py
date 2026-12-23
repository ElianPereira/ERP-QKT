"""
Asistencia de Jibble (solo lectura) para los recibos de nómina.

- Token:      POST https://identity.prod.jibble.io/connect/token
- Personas:   GET  https://workspace.prod.jibble.io/v1/People
- Asistencia: GET  https://time-attendance.prod.jibble.io/v1/Timesheets?date=AAAA-MM-DD

Todo o nada: si un día no se puede leer, lanza `JibbleAPIError`. Un día omitido
en silencio sería un pago incompleto.
"""
import logging
import re
import time
from datetime import timedelta

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TOKEN_URL = 'https://identity.prod.jibble.io/connect/token'  # noqa: S105 — es una URL, no una contraseña
PERSONAS_URL = 'https://workspace.prod.jibble.io/v1/People'
ASISTENCIA_URL = 'https://time-attendance.prod.jibble.io/v1/Timesheets'

PAUSA = 2                 # segundos entre días, para no topar el límite de Jibble
ESPERAS_LIMITE = (6, 10)  # reintentos ante un 429
MINIMO_SEGUNDOS = 60      # una checada más corta es un error de dedo

_DURACION = re.compile(r'P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?')
_HORA = re.compile(r'(?:^|T)(\d{1,2}):(\d{2})')


class JibbleAPIError(Exception):
    pass


def segundos(valor) -> int:
    """Duración ISO 8601 a segundos: PT6H6M52.75S -> 22012."""
    encontrado = _DURACION.match(valor) if isinstance(valor, str) else None
    if not encontrado:
        return 0
    dias, horas, minutos, seg = encontrado.groups()
    return int(dias or 0) * 86400 + int(horas or 0) * 3600 + int(minutos or 0) * 60 + int((seg or '0').split('.')[0] or 0)


def _hora(valor) -> str:
    encontrado = _HORA.search(str(valor or ''))
    return f'{int(encontrado.group(1)):02d}:{encontrado.group(2)}' if encontrado else '-'


class JibbleService:

    def __init__(self):
        self._sesion = requests.Session()

    def autenticar(self):
        if not (settings.JIBBLE_NOMINA_ID and settings.JIBBLE_NOMINA_SECRET):
            raise JibbleAPIError('Faltan JIBBLE_NOMINA_ID y JIBBLE_NOMINA_SECRET.')
        try:
            r = self._sesion.post(TOKEN_URL, timeout=15, data={
                'grant_type': 'client_credentials',
                'client_id': settings.JIBBLE_NOMINA_ID, 'client_secret': settings.JIBBLE_NOMINA_SECRET,
            })
            token = r.json().get('access_token') if r.status_code == 200 else None
        except (requests.RequestException, ValueError) as e:
            raise JibbleAPIError(f'Sin conexión con Jibble ({type(e).__name__}).') from e
        if not token:
            raise JibbleAPIError(f'Jibble rechazó las credenciales (HTTP {r.status_code}).')
        self._sesion.headers['Authorization'] = f'Bearer {token}'

    def _leer(self, url, params=None) -> list:
        try:
            r = self._sesion.get(url, params=params, timeout=20)
            for espera in ESPERAS_LIMITE:
                if r.status_code != 429:
                    break
                time.sleep(espera)
                r = self._sesion.get(url, params=params, timeout=20)
            if r.status_code != 200:
                raise JibbleAPIError(f'Jibble contestó HTTP {r.status_code} {params or ""}'.strip())
            datos = r.json()
        except (requests.RequestException, ValueError) as e:
            raise JibbleAPIError(f'No se pudo leer Jibble {params or ""} ({type(e).__name__}).') from e
        return datos.get('value', []) if isinstance(datos, dict) else datos

    def personas(self) -> dict:
        """{id: nombre}, sin dueños ni administradores."""
        return {
            p['id']: (p.get('fullName') or p.get('preferredName') or '').strip()
            for p in self._leer(PERSONAS_URL)
            if p.get('id') and (p.get('role') or '').lower() not in ('owner', 'admin')
        }

    def asistencia(self, inicio, fin) -> dict:
        """{id: {nombre, dias: [{fecha, segundos, entrada, salida}]}} de `inicio` a `fin`, un renglón por día."""
        personas = self.personas()
        if not personas:
            raise JibbleAPIError('Jibble no devolvió personas.')
        dias = {}
        fecha = inicio
        while fecha <= fin:
            if fecha > inicio:
                time.sleep(PAUSA)
            for hoja in self._leer(ASISTENCIA_URL, {'date': f'{fecha:%Y-%m-%d}'}):
                if hoja.get('personId') not in personas:
                    continue
                diarias = hoja.get('daily') or []
                for dia in diarias:
                    # Jibble puede repetir otros días en la misma respuesta: cada día se toma de su consulta.
                    if (dia.get('date') or f'{fecha:%Y-%m-%d}')[:10] != f'{fecha:%Y-%m-%d}':
                        continue
                    dias.setdefault(hoja['personId'], {})[fecha] = self._dia(
                        fecha, dia, hoja if len(diarias) == 1 else {})
            fecha += timedelta(days=1)
        return {
            pid: {'nombre': personas[pid], 'dias': [d for _, d in sorted(filas.items())]}
            for pid, filas in dias.items()
        }

    @staticmethod
    def _dia(fecha, dia, hoja) -> dict:
        nomina, registradas = dia.get('payrollHours') or {}, dia.get('trackedHours') or {}
        return {
            'fecha': fecha,
            'segundos': (segundos(nomina.get('total')) or segundos(registradas.get('total'))
                         or segundos(registradas.get('worked'))
                         or segundos(hoja.get('totalPayroll')) or segundos(hoja.get('totalTracked'))),
            'entrada': _hora(dia.get('firstIn') or dia.get('firstInTimestamp')),
            'salida': _hora(dia.get('lastOut') or dia.get('lastOutTimestamp')),
        }
