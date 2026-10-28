"""The whole service, as BXF uses it: POST the ticket, run the task, and watch
the callbacks. The agent drives a real headless Chrome through a real portal
(tests/support/fake_portal.py); only the HTTP to S3, OpenAI and BXF is stubbed.
"""

import io
import json

import httpx
import pytest
import respx
from django.test import override_settings
from django.utils import timezone
from PIL import Image

from solicitudes.models import Solicitud
from tests.support.bxf import received_eventos
from tests.support.fake_openai import FakeOpenAI
from tests.support.fake_portal import fake_portal
from tests.support.tasks import perform_enqueued_tasks

pytestmark = pytest.mark.django_db


def test_invoices_a_ticket_and_waits_for_the_cfdi(client, tmp_path):
    today = timezone.localdate().isoformat()
    with fake_portal() as portal, override_settings(GUIDES_DIR=tmp_path / "guides", BROWSER_PROFILES_DIR=str(tmp_path / "profiles")):
        _write_guide(tmp_path / "guides", portal.url)
        respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
        bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200, json={"recibido": True}))
        openai = FakeOpenAI(_ticket(folio="DR-0451", today=today))
        respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=openai)

        response = _post(client, referencia="cooper")
        perform_enqueued_tasks()

    assert response.status_code == 202
    solicitud = Solicitud.objects.get()
    assert portal.submissions == [
        {"path": "/receptor", "form": {"folio": "DR-0451", "total": "38.5"}},
        {"path": "/emitir", "form": {
            "folio": "DR-0451", "rfc": "PSA890408TP4", "razon_social": "PACKARD SAWMILL", "cp": "98065",
            "regimen": "601", "uso": "G03", "email": "cooper-xcooper@boxfactura.com",
        }},
    ]
    assert [_without_time(e) for e in received_eventos(bxf)] == [
        {"id": solicitud.id, "referencia": "cooper", "secuencia": 1, "status": 102, "status_detalle": None, "transcripcion": {
            "comercio": "Double R Diner", "rfc_emisor": "DRD890224AB1", "fecha": today, "total": 38.5,
            "moneda": "MXN", "folio": "DR-0451", "sucursal": "Twin Peaks", "confianza": 0.97,
        }},
        {"id": solicitud.id, "referencia": "cooper", "secuencia": 2, "status": 103, "status_detalle": None, "portal": {"url": portal.url}},
        {"id": solicitud.id, "referencia": "cooper", "secuencia": 3, "status": 104, "status_detalle": None,
         "portal": {"url": f"{portal.url}emitir"},
         "cfdi": {"uuid": "6F9619FF-8B86-D011-B42D-00C04FC964FF", "enviado_a": "cooper-xcooper@boxfactura.com"}},
    ]
    assert [solicitud.status, solicitud.guide_id, solicitud.report["status"], openai.agent_steps, openai.judged] == [
        104, "double-r-diner", "submitted", 4, True,
    ]
    assert list(solicitud.eventos.values_list("state", flat=True)) == ["delivered", "delivered", "delivered"]


def test_a_ticket_the_portal_already_invoiced_is_ya_facturado(client, tmp_path):
    today = timezone.localdate().isoformat()
    with fake_portal(invoiced={"DR-0452"}) as portal, override_settings(GUIDES_DIR=tmp_path / "guides", BROWSER_PROFILES_DIR=str(tmp_path / "profiles")):
        _write_guide(tmp_path / "guides", portal.url)
        respx.get("https://s3.test/tickets/audrey.jpg").mock(return_value=httpx.Response(200, content=_photo()))
        bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200, json={"recibido": True}))
        respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=FakeOpenAI(_ticket(folio="DR-0452", today=today)))

        _post(client, referencia="audrey")
        perform_enqueued_tasks()

    solicitud = Solicitud.objects.get()
    assert portal.submissions == [{"path": "/receptor", "form": {"folio": "DR-0452", "total": "38.5"}}]
    assert [(e["secuencia"], e["status"], e["status_detalle"]) for e in received_eventos(bxf)] == [
        (1, 102, None),
        (2, 103, None),
        (3, 409, "El portal dice que este ticket ya fue facturado"),
    ]
    assert [solicitud.status, solicitud.report["status"], solicitud.report["reason"]] == [409, "already_invoiced", "already_invoiced"]


def _post(client, referencia):
    payload = {
        "referencia": referencia,
        "intento": 1,
        "callback_url": "https://bxf.test/webhook/facturacion",
        "ticket": {"url": f"https://s3.test/tickets/{referencia}.jpg", "content_type": "image/jpeg",
                   "filename": f"ticket-{referencia}.jpg", "capturado_at": "2026-10-13T18:42:10-06:00"},
        "receptor": {"rfc": "PSA890408TP4", "razon_social": "PACKARD SAWMILL", "regimen_fiscal": "601",
                     "codigo_postal": "98065", "uso_cfdi": "G03", "email": f"cooper-x{referencia}@boxfactura.com"},
    }
    return client.post("/v1/solicitudes", data=json.dumps(payload), content_type="application/json",
                       headers={"Authorization": "Bearer test-key"})


def _ticket(folio, today):
    return {
        "facturadata": {"store_name": "Double R Diner", "rfc": "DRD890224AB1", "fecha": today, "total": 38.5, "moneda": "MXN",
                        "folio": folio, "sucursal": "Twin Peaks", "legible": True, "confianza": 0.97},
        "invoice_data": {"facturacion_folio": folio},
        "purchase": {"date": today, "total": 38.5, "items": [
            {"description": "Cherry pie", "quantity": 1, "line_total": 26.0},
            {"description": "Damn fine coffee", "quantity": 1, "line_total": 12.5},
        ]},
    }


def _write_guide(guides_dir, portal_url):
    guides_dir.mkdir()
    (guides_dir / "double-r-diner.md").write_text(
        "---\nid: double-r-diner\ndescription: CFDI invoicing for Double R Diner tickets.\n"
        f"match:\n  names: [Double R Diner]\nportal_url: {portal_url}\n"
        'stop:\n  before_labels: ["Emitir Factura"]\ninvoicing_window: { max_days_after_purchase: 30 }\n---\n'
        '1. Fill "Folio de facturación" and "Total", then click "Buscar ticket".\n'
        '2. Fill the receptor data, then click "Emitir Factura".\n',
        encoding="utf-8",
    )


def _photo():
    out = io.BytesIO()
    Image.new("RGB", (600, 900), (250, 248, 240)).save(out, format="JPEG")
    return out.getvalue()


def _without_time(evento):
    assert len(evento.pop("enviado_at")) == len("2026-10-13T18:45:02Z")
    return evento
