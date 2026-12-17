"""
Rangos IP publicados por Cloudflare (los que usan sus nodos para conectarse al origen).

Fuente: https://www.cloudflare.com/ips-v4 y https://www.cloudflare.com/ips-v6
Fecha de la lista: 2026-12-17.

Cómo refrescar: descargar ambas URL, reemplazar las constantes de abajo y
actualizar la fecha de este docstring. Si un rango nuevo falta, el efecto es
seguro: la petición se trata como no-Cloudflare y se usa la IP del proxy.
"""
import ipaddress

RANGOS_IPV4 = (
    '173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22',
    '141.101.64.0/18', '108.162.192.0/18', '190.93.240.0/20', '188.114.96.0/20',
    '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
    '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22',
)
RANGOS_IPV6 = (
    '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32', '2405:b500::/32',
    '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32',
)

_REDES = tuple(ipaddress.ip_network(r) for r in RANGOS_IPV4 + RANGOS_IPV6)


def es_ip_de_cloudflare(ip_str):
    """True si `ip_str` es una IP válida dentro de los rangos de Cloudflare."""
    try:
        ip = ipaddress.ip_address(str(ip_str).strip())
    except ValueError:
        return False
    return any(ip.version == red.version and ip in red for red in _REDES)
