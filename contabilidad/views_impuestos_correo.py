"""Webhook de los acuses de impuestos que llegan a impuestos@quintakooxtanil.com.

Misma firma que el estado de cuenta (`views_estados_correo`): `X-QKT-Timestamp` y `X-QKT-Firma` =
HMAC-SHA256 de `"<timestamp>.<cuerpo>"` con `ERP_ESTADOS_CORREO_SECRET` (un solo Worker de correo
para las dos rutas). Sin secreto, firma mala o timestamp viejo: 403.
"""
import logging
import time

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core_erp.ratelimit import rate_limit

from . import services_impuestos_correo as servicio
from .views_estados_correo import MAX_CUERPO, TOLERANCIA_SEGUNDOS, _firma_valida

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
@rate_limit('impuestos_correo', limit=30, window=60)
def impuestos_correo_webhook(request):
    secreto = getattr(settings, 'ERP_ESTADOS_CORREO_SECRET', '')
    timestamp = request.headers.get('X-QKT-Timestamp', '')
    if (not secreto or not (timestamp.isascii() and timestamp.isdigit())
            or abs(time.time() - int(timestamp)) > TOLERANCIA_SEGUNDOS):
        return HttpResponse('Forbidden', status=403)
    try:
        largo = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        return HttpResponse('Bad request', status=400)
    if largo > MAX_CUERPO:
        return HttpResponse('Payload too large', status=413)
    cuerpo = request.read(MAX_CUERPO + 1)
    if len(cuerpo) > MAX_CUERPO:
        return HttpResponse('Payload too large', status=413)
    if not _firma_valida(secreto, timestamp, cuerpo, request.headers.get('X-QKT-Firma')):
        return HttpResponse('Forbidden', status=403)
    try:
        bitacora = servicio.registrar_correo(cuerpo)
    except Exception:
        logger.exception("Impuestos por correo: no se pudo registrar el correo")
        return HttpResponse('Error', status=500)
    if bitacora.resultado == 'PENDIENTE':
        transaction.on_commit(lambda pk=bitacora.pk: servicio.lanzar_procesamiento(pk))
    return JsonResponse({'estado': 'recibido'}, status=202)
