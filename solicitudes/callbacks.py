"""Callbacks to BXF (bxf facturacion-tickets.md §7.2). There is no polling: every
status change is an Evento POSTed to the solicitud's callback_url, signed with
FACTURACION_WEBHOOK_SECRET and numbered by a per-solicitud secuencia.

BXF ignores an evento whose secuencia is older than the last one it applied, so
eventos go out strictly in order: a failed one blocks the ones after it until its
retry lands. A non-2xx/4xx answer (or no answer) is retried with backoff; a 4xx is
BXF's final word on that evento.
"""

import hashlib
import hmac
import json
import logging
import time
from datetime import timedelta

import httpx
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from solicitudes.models import Evento

logger = logging.getLogger(__name__)

RETRY_WAITS = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=12)]
TIMEOUT = 15


def emit(solicitud, status, detalle="", **extra):
    """Record a status change and send it to BXF. extra: transcripcion, portal, cfdi."""
    solicitud.secuencia += 1
    solicitud.status = status
    solicitud.status_detalle = detalle
    solicitud.save()
    payload = {
        "id": solicitud.id,
        "referencia": solicitud.referencia,
        "secuencia": solicitud.secuencia,
        "enviado_at": timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": int(status),
        "status_detalle": detalle or None,
        **extra,
    }
    solicitud.eventos.create(secuencia=solicitud.secuencia, status=status, payload=payload)
    deliver_pending(solicitud)


def deliver_pending(solicitud):
    """Send the pending eventos in order, stopping at the first one that must be retried."""
    for evento in solicitud.eventos.filter(state=Evento.State.PENDING):
        if not deliver(evento):
            return


def deliver(evento) -> bool:
    """POST one evento. False when it is waiting for a retry (later eventos must wait too)."""
    body = json.dumps(evento.payload, ensure_ascii=False, separators=(",", ":")).encode()
    headers = {"Content-Type": "application/json", "X-Facturacion-Signature": signature(body)}
    evento.attempts += 1
    try:
        response = httpx.post(evento.solicitud.callback_url, content=body, headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return _retry_later(evento, f"{type(exc).__name__}: {exc}")

    evento.http_status = response.status_code
    if response.is_client_error:
        evento.state = Evento.State.REJECTED
        evento.last_error = response.text[:1000]
        logger.warning("evento %s #%s rejected by BXF (%s): %s", evento.solicitud_id, evento.secuencia, response.status_code, evento.last_error)
    elif not response.is_success:
        return _retry_later(evento, f"HTTP {response.status_code}: {response.text[:1000]}")
    else:
        evento.state = Evento.State.DELIVERED
        evento.delivered_at = timezone.now()
        evento.last_error = ""
    evento.save()
    return True


def signature(body: bytes) -> str:
    """X-Facturacion-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>."""
    secret = settings.FACTURACION_WEBHOOK_SECRET
    if not secret:
        raise ImproperlyConfigured("FACTURACION_WEBHOOK_SECRET is not set; BXF would reject every callback")
    timestamp = int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def _retry_later(evento, error) -> bool:
    from solicitudes.tasks import deliver_eventos

    evento.last_error = error
    if evento.attempts > len(RETRY_WAITS):
        evento.state = Evento.State.FAILED
        evento.save()
        logger.error("evento %s #%s failed after %s attempts: %s", evento.solicitud_id, evento.secuencia, evento.attempts, error)
        return True

    evento.save()
    wait = RETRY_WAITS[evento.attempts - 1]
    deliver_eventos.using(run_after=timezone.now() + wait).enqueue(evento.solicitud_id)
    logger.info("evento %s #%s: %s; retrying in %s", evento.solicitud_id, evento.secuencia, error, wait)
    return False
