"""Datos con los que un proveedor le factura a la Quinta.

No se capturan aparte: salen de la última factura recibida, que el SAT ya validó con ese
nombre, régimen y código postal. Así nunca se dicta un dato que haga rechazar el CFDI.
"""
import logging

from defusedxml import ElementTree as ET
from django.core.cache import cache

from facturacion.choices import RegimenFiscal, UsoCFDI

from .models import Compra
from .services import REGIMENES_RECEPTOR_NEGOCIO, RFCS_VALIDOS

logger = logging.getLogger(__name__)
CLAVE = 'datos_fiscales_receptor'


def _receptor(compra):
    with compra.archivo_xml.open('rb') as archivo:
        nodo = next((n for n in ET.parse(archivo).iter() if n.tag.endswith('}Receptor') and 'Rfc' in n.attrib), None)
    if nodo is None:
        return None
    datos = [nodo.get(a, '').strip() for a in ('Rfc', 'Nombre', 'RegimenFiscalReceptor', 'DomicilioFiscalReceptor')]
    if not all(datos) or datos[0] not in RFCS_VALIDOS or datos[2] not in REGIMENES_RECEPTOR_NEGOCIO:
        return None
    return dict(zip(('rfc', 'nombre', 'regimen', 'cp'), datos, strict=True))


def datos_receptor():
    """RFC, nombre, régimen y código postal, o `None` si ninguna factura reciente los trae."""
    datos = cache.get(CLAVE)
    if datos:
        return datos
    recientes = Compra.objects.exclude(uuid='').exclude(uuid=None).exclude(archivo_xml='').exclude(archivo_xml=None)
    for compra in recientes.order_by('-fecha_emision', '-pk')[:10]:
        try:
            datos = _receptor(compra)
        except Exception:
            logger.exception('No se pudo leer el receptor de la compra %s', compra.pk)
            continue
        if datos:
            cache.set(CLAVE, datos, 60 * 60 * 24)
            return datos
    return None


def renglones_fiscales():
    datos = datos_receptor()
    if not datos:
        return []
    return [f"RFC: {datos['rfc']}", f"Nombre: {datos['nombre']}", f"Régimen: {RegimenFiscal(datos['regimen']).label}",
            f"C.P.: {datos['cp']}", f'Uso de CFDI: {UsoCFDI.GASTOS_EN_GENERAL.label}']
