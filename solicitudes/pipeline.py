"""From ticket photo to emitted invoice (bxf facturacion-tickets.md §3).

Download the photo BXF signed for us, transcribe it (→ 102), pick the portal guide,
pre-flight the ticket, then run the guarded browser agent in auto-submit mode
(→ 103) so the portal emits the CFDI to the receptor's tracked address (→ 104).
Anything that stops the run ends the solicitud with the contract status that
explains it best; BXF alone declares a ticket invoiced, when the CFDI arrives.
"""

import logging
import re

import httpx
from django.conf import settings
from django.utils import timezone

from cfdi.guides import GuideError, generic_guide, load_guides
from cfdi.matcher import extract_signals, match
from cfdi.preflight import interpret_purchase_date, validate_ticket
from cfdi.router import route_guide
from cfdi.runner import run_agent
from cfdi.transcribe import normalize_image, parse_json, request_transcription
from solicitudes import callbacks
from solicitudes.models import Solicitud

logger = logging.getLogger(__name__)

Status = Solicitud.Status

FOTO_MAX_BYTES = 15 * 1024 * 1024
UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)

# The agent's abort reason (cfdi.guards.ABORT_REASONS) → contract status.
ABORT_STATUS = {
    "already_invoiced": Status.YA_FACTURADO,
    "expired": Status.TICKET_EXPIRADO,
    "fiscal_data_rejected": Status.DATOS_FISCALES_INVALIDOS,
    "missing_data": Status.DATOS_INCOMPLETOS,
    "portal_error": Status.PORTAL_ERROR,
    "portal_unavailable": Status.PORTAL_NO_DISPONIBLE,
    "other": Status.OTRO,
}


class Rejected(Exception):
    """Ends the solicitud with a final status and a detalle for the end user."""

    def __init__(self, status, detalle):
        super().__init__(detalle)
        self.status = status
        self.detalle = detalle


def process(solicitud):
    # A task that runs twice must not drive the portal twice: that is two CFDIs.
    if solicitud.status != Status.ENVIADO:
        logger.warning("solicitud %s already processed (status %s); skipping", solicitud.id, solicitud.status)
        return

    try:
        foto = download_foto(solicitud)
        ticket = transcribe(solicitud, foto)
        guide = select_guide(solicitud, ticket)
        preflight(ticket, guide)
        callbacks.emit(solicitud, Status.EN_PROCESO, portal={"url": guide.portal_url})
        report = run_agent(
            guide, ticket, fiscal_from(solicitud.receptor),
            headless=settings.HEADLESS, model=settings.INVOICE_MODEL, auto_submit=True,
            profiles_dir=settings.BROWSER_PROFILES_DIR,
        )
        solicitud.report = {k: v for k, v in report.items() if not k.startswith("_")}
        status, detalle, extra = final_event(report, solicitud.receptor["email"])
        callbacks.emit(solicitud, status, detalle, **extra)
    except Rejected as rejected:
        callbacks.emit(solicitud, rejected.status, rejected.detalle)
    except Exception as exc:
        logger.exception("solicitud %s failed", solicitud.id)
        callbacks.emit(solicitud, Status.ERROR_API, f"Error interno de la API de facturación: {exc}")


def download_foto(solicitud) -> bytes:
    response = httpx.get(solicitud.ticket["url"], timeout=30, follow_redirects=True)
    # An expired signed URL lands here too; a retry from BXF signs a fresh one.
    if not response.is_success:
        raise Rejected(Status.ERROR_API, f"No pudimos descargar la foto del ticket (HTTP {response.status_code})")
    if len(response.content) > FOTO_MAX_BYTES:
        raise Rejected(Status.ARCHIVO_INVALIDO, "La foto pesa más de 15 MB")
    return response.content


def transcribe(solicitud, foto) -> dict:
    image, mime = normalize_image(foto)
    if not mime:
        raise Rejected(Status.ARCHIVO_INVALIDO, "El archivo no es una imagen que podamos abrir")

    ticket = parse_json(request_transcription(image, mime, settings.TRANSCRIBE_MODEL))
    facturadata = (ticket or {}).get("facturadata") or {}
    if ticket is None or facturadata.get("legible") is False:
        raise Rejected(Status.TICKET_ILEGIBLE, "No pudimos leer el ticket; toma otra foto con buena luz y el ticket completo")

    solicitud.transcripcion = ticket
    callbacks.emit(solicitud, Status.TRANSCRITO, transcripcion=transcripcion_for_bxf(facturadata))
    return ticket


def transcripcion_for_bxf(facturadata) -> dict:
    """The preliminary transcription in the contract's shape, without empty values.
    BXF stores fecha as a date, so only a date we could read goes out."""
    fecha, _ = interpret_purchase_date(str(facturadata.get("fecha") or ""), timezone.localdate())
    total = facturadata.get("total")
    fields = {
        "comercio": facturadata.get("store_name"),
        "rfc_emisor": facturadata.get("rfc"),
        "fecha": fecha.isoformat() if fecha else None,
        "total": total if type(total) in (int, float) else None,
        "moneda": facturadata.get("moneda"),
        "folio": facturadata.get("folio"),
        "sucursal": facturadata.get("sucursal"),
        "confianza": facturadata.get("confianza"),
    }
    return {k: v for k, v in fields.items() if v not in (None, "")}


def select_guide(solicitud, ticket):
    """The CLI's selection: deterministic match, then the LLM router, then an
    adaptive generic guide from the ticket's invoicing URL or store name."""
    guides = load_guides(settings.GUIDES_DIR)
    result = match(extract_signals(ticket), guides)
    if result.status == "conflict":
        raise Rejected(Status.OTRO, f"El ticket coincide con varias guías de portal ({', '.join(result.candidates)}); hay que revisarlas")

    guide_id = result.guide_id or route_guide(ticket, guides, model=settings.INVOICE_MODEL)
    if guide_id:
        guide = next(g for g in guides if g.id == guide_id)
    else:
        try:
            guide = generic_guide(ticket)
        except GuideError:
            raise Rejected(Status.COMERCIO_NO_ENCONTRADO, "No identificamos el comercio ni su portal de facturación en el ticket") from None
    solicitud.guide_id = guide.id
    return guide


def preflight(ticket, guide):
    """Ticket problems we can catch before a browser opens. The receptor was
    already validated when BXF created the solicitud."""
    problems = validate_ticket(ticket, guide, today=timezone.localdate())
    if any("past the invoicing window" in p for p in problems):
        raise Rejected(Status.TICKET_EXPIRADO, "; ".join(problems))
    if problems:
        raise Rejected(Status.DATOS_INCOMPLETOS, "; ".join(problems))


def fiscal_from(receptor) -> dict:
    """The contract's receptor in the shape the agent's guides use."""
    return {
        "rfc": receptor["rfc"],
        "nombre": receptor["razon_social"],
        "cp": receptor["codigo_postal"],
        "regimen_fiscal": str(receptor["regimen_fiscal"]),
        "uso_cfdi": receptor["uso_cfdi"],
        "email": receptor["email"],
    }


def final_event(report, email) -> tuple[int, str, dict]:
    """The agent's report → (status, status_detalle, extra callback fields)."""
    status = report["status"]
    if status == "submitted":
        extra = {"portal": {"url": report.get("final_url")}}
        uuid = UUID_RE.search(report.get("confirmation") or "")
        if uuid:
            extra["cfdi"] = {"uuid": uuid.group(0).upper(), "enviado_a": email}
        return Status.ESPERANDO_CFDI, "", extra
    if status == "already_invoiced":
        return Status.YA_FACTURADO, report.get("detail") or "El portal dice que este ticket ya fue facturado", {}
    if status == "incomplete_max_steps":
        return Status.TIMEOUT, "El agente no terminó de facturar en los pasos permitidos", {}
    if status == "judge_failed":
        return Status.OTRO, "El agente dice que emitió la factura pero no pudimos confirmarlo en el portal; si llega el CFDI, se vincula solo", {}
    if "error" in report:  # the browser itself failed (launch, CDP, profile lock)
        return Status.ERROR_API, f"El navegador del agente falló: {report['error']}", {}
    detalle = report.get("detail") or report.get("final_text") or "El agente no pudo facturar el ticket"
    return ABORT_STATUS.get(report.get("reason"), Status.OTRO), detalle, {}
