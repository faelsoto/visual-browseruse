"""BXF's side of the callbacks: check each one the way Api::FacturacionWebhookController
does (HMAC over "t.body", 5-minute window) and hand back the decoded bodies."""

import hashlib
import hmac
import json
import re
import time

from django.conf import settings


def received_eventos(route) -> list[dict]:
    """The bodies BXF got on this respx route, in order; fails on any bad signature."""
    bodies = []
    for call in route.calls:
        request = call.request
        timestamp, digest = re.fullmatch(r"t=(\d+),v1=([0-9a-f]{64})", request.headers["X-Facturacion-Signature"]).groups()
        expected = hmac.new(settings.FACTURACION_WEBHOOK_SECRET.encode(), f"{timestamp}.".encode() + request.content, hashlib.sha256).hexdigest()
        assert hmac.compare_digest(digest, expected), f"bad signature on {request.content!r}"
        assert abs(time.time() - int(timestamp)) <= 300, "signature outside BXF's 5-minute window"
        assert request.headers["Content-Type"] == "application/json"
        bodies.append(json.loads(request.content))
    return bodies
