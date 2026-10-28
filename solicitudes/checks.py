"""Refuse to start (runserver, db_worker, migrate…) without the credentials the
service needs: no key means anyone could create solicitudes, no secret means BXF
rejects every callback, no OpenAI key means every ticket fails."""

import os

from django.conf import settings
from django.core.checks import Error, register


@register()
def required_credentials(app_configs, **kwargs):
    missing = [name for name in ("FACTURACION_API_KEY", "FACTURACION_WEBHOOK_SECRET") if not getattr(settings, name)]
    if not os.environ.get("OPENAI_API_KEY"):
        missing.append("OPENAI_API_KEY")
    return [
        Error(f"{name} is not set", hint="Add it to .env (see .env.example).", id="solicitudes.E001")
        for name in missing
    ]
