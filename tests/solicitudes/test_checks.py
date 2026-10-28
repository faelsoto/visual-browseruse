from django.core.checks import Error, run_checks
from django.test import override_settings

from tests.support.env import with_env


def test_a_configured_service_passes_its_checks():
    assert [e for e in run_checks() if e.id.startswith("solicitudes.")] == []


def test_refuses_to_start_without_its_credentials():
    with override_settings(FACTURACION_API_KEY="", FACTURACION_WEBHOOK_SECRET=""), with_env(openai_api_key=""):
        errors = [e for e in run_checks() if e.id.startswith("solicitudes.")]

    hint = "Add it to .env (see .env.example)."
    assert errors == [
        Error("FACTURACION_API_KEY is not set", hint=hint, id="solicitudes.E001"),
        Error("FACTURACION_WEBHOOK_SECRET is not set", hint=hint, id="solicitudes.E001"),
        Error("OPENAI_API_KEY is not set", hint=hint, id="solicitudes.E001"),
    ]
