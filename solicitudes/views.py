"""POST /v1/solicitudes — BXF asks us to invoice a ticket (bxf facturacion-tickets.md §7.1).

Answers 202 right away and leaves the work to the process_solicitud task. Errors
use the contract's body, {"error": {"codigo", "mensaje"}}, where codigo is the
ticket status BXF should show (415, 412, 422…) or 599 when none fits.
"""

import hmac
import json
import logging

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from cfdi.guides import DEFAULT_FISCAL_FIELDS
from cfdi.preflight import get_path, validate_fiscal
from solicitudes.models import Solicitud
from solicitudes.pipeline import fiscal_from
from solicitudes.tasks import process_solicitud

logger = logging.getLogger(__name__)

REQUIRED = (
    "referencia", "intento", "callback_url", "ticket.url", "ticket.content_type",
    "receptor.rfc", "receptor.razon_social", "receptor.regimen_fiscal",
    "receptor.codigo_postal", "receptor.uso_cfdi", "receptor.email",
)
# What BXF accepts as a ticket photo (Ticket::FOTO_TYPES).
FOTO_TYPES = ("image/jpeg", "image/png", "image/webp")


@csrf_exempt
@require_POST
def crear(request):
    key = settings.FACTURACION_API_KEY
    if not key:
        logger.error("FACTURACION_API_KEY is not set; refusing every solicitud")
        return _error(503, 503, "La API de facturación no está configurada")
    # bytes: compare_digest refuses non-ASCII str, and a header can carry anything
    if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {key}".encode()):
        return _error(401, 401, "Credenciales inválidas")

    try:
        data = json.loads(request.body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return _error(400, 599, "El cuerpo debe ser un objeto JSON")

    invalid = [field for field in REQUIRED if get_path(data, field) in (None, "")]
    if type(data.get("intento")) is not int or data["intento"] < 1:
        invalid.append("intento")
    invalid += [f for f in ("callback_url", "ticket.url") if not str(get_path(data, f)).startswith(("http://", "https://"))]
    if invalid:
        return _error(422, 422, f"Faltan o no son válidos: {', '.join(dict.fromkeys(invalid))}")
    if data["ticket"]["content_type"] not in FOTO_TYPES:
        return _error(422, 415, f"Solo aceptamos fotos JPG, PNG o WebP, no {data['ticket']['content_type']}")
    problems = validate_fiscal(fiscal_from(data["receptor"]), DEFAULT_FISCAL_FIELDS)
    if problems:
        return _error(422, 412, "; ".join(problems))

    idempotency_key = request.headers.get("Idempotency-Key") or f"{data['referencia']}-{data['intento']}"
    replay = Solicitud.objects.filter(idempotency_key=idempotency_key).first()
    if replay:
        return _accepted(replay)
    running = Solicitud.objects.en_curso().filter(referencia=data["referencia"]).first()
    if running:
        return _error(409, 409, "intento en curso", id=running.id)

    solicitud = Solicitud.objects.create(
        referencia=data["referencia"],
        intento=data["intento"],
        idempotency_key=idempotency_key,
        callback_url=data["callback_url"],
        ticket=data["ticket"],
        receptor=data["receptor"],
        contexto=data.get("contexto") or {},
    )
    process_solicitud.enqueue(solicitud.id)
    return _accepted(solicitud)


def _accepted(solicitud):
    return JsonResponse({"id": solicitud.id, "referencia": solicitud.referencia, "status": 101, "status_detalle": None}, status=202)


def _error(http_status, codigo, mensaje, **extra):
    return JsonResponse({"error": {"codigo": codigo, "mensaje": mensaje, **extra}}, status=http_status)
