import httpx
import pytest
import respx
from django.core.management import call_command

from solicitudes.tasks import process_solicitud
from tests.factories import SolicitudFactory
from tests.support.bxf import received_eventos

pytestmark = pytest.mark.django_db


def test_the_worker_runs_what_the_api_queued():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(403))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))
    process_solicitud.using(backend="database").enqueue(solicitud.id)

    call_command("worker", "--backend", "database", "--batch", "--no-startup-delay", verbosity=0)

    assert [(e["secuencia"], e["status"]) for e in received_eventos(bxf)] == [(1, 500)]
    solicitud.refresh_from_db()
    assert solicitud.status == 500
