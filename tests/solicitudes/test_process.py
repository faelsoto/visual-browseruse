"""Every way a solicitud ends before the browser opens. Only HTTP is stubbed: S3
for the photo, OpenAI for the transcription and the router, BXF for the callbacks."""

import io
import json

import httpx
import pytest
import respx
import time_machine
from django.test import override_settings
from PIL import Image

from solicitudes.models import Solicitud
from tests.factories import SolicitudFactory
from tests.support.bxf import received_eventos
from tests.support.fake_openai import completion
from tests.support.tasks import perform_enqueued_tasks

pytestmark = pytest.mark.django_db


def test_a_photo_that_cannot_be_downloaded_is_error_api():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(403, text="Request has expired"))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(500, "No pudimos descargar la foto del ticket (HTTP 403)")]
    solicitud.refresh_from_db()
    assert [solicitud.status, solicitud.status_detalle, solicitud.secuencia] == [500, "No pudimos descargar la foto del ticket (HTTP 403)", 1]


def test_an_unexpected_failure_is_error_api_with_its_reason():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(side_effect=httpx.ConnectError("Name or service not known"))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(500, "Error interno de la API de facturación: Name or service not known")]


def test_a_photo_over_15_mb_is_archivo_invalido():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=b"\xff" * (15 * 1024 * 1024 + 1)))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(415, "La foto pesa más de 15 MB")]


def test_a_file_that_is_not_an_image_is_archivo_invalido():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=b"%PDF-1.7 not a photo"))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(415, "El archivo no es una imagen que podamos abrir")]


def test_openai_failing_is_error_api():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=httpx.Response(401, json={"error": {"message": "Incorrect API key provided", "type": "invalid_request_error", "code": "invalid_api_key"}}))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(500, (
        "Error interno de la API de facturación: Error code: 401 - {'error': {'message': 'Incorrect API key provided', "
        "'type': 'invalid_request_error', 'code': 'invalid_api_key'}}"
    ))]


def test_a_reply_that_is_not_a_ticket_is_ticket_ilegible():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion("I can't make out this image."))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(400, "No pudimos leer el ticket; toma otra foto con buena luz y el ticket completo")]


def test_a_photo_the_model_calls_illegible_is_ticket_ilegible():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    openai = respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion(json.dumps({"facturadata": {"legible": False, "confianza": 0.1}})))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    _process(solicitud)

    assert _statuses(bxf) == [(400, "No pudimos leer el ticket; toma otra foto con buena luz y el ticket completo")]
    request = json.loads(openai.calls.last.request.content)
    assert [request["model"], request["response_format"], [part["type"] for part in request["messages"][0]["content"]]] == [
        "gpt-5.4", {"type": "json_object"}, ["text", "image_url"],
    ]
    assert request["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,/9j/")


def test_reports_the_transcription_and_stops_when_the_merchant_is_unknown(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    _write_guide(tmp_path, "great-northern", "names: [Great Northern Hotel]")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    openai = respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=[
        completion(json.dumps({"facturadata": {"total": 12.5, "moneda": "MXN", "legible": True, "confianza": 0.4}})),
        completion("none"),
    ])
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path):
        _process(solicitud)

    assert received_eventos(bxf) == [
        {"id": solicitud.id, "referencia": "cooper", "secuencia": 1, "enviado_at": _sent_at(bxf, 0), "status": 102, "status_detalle": None,
         "transcripcion": {"total": 12.5, "moneda": "MXN", "confianza": 0.4}},
        {"id": solicitud.id, "referencia": "cooper", "secuencia": 2, "enviado_at": _sent_at(bxf, 1), "status": 404,
         "status_detalle": "No identificamos el comercio ni su portal de facturación en el ticket"},
    ]
    router = json.loads(openai.calls.last.request.content)
    assert json.loads(router["messages"][1]["content"].split("GUIDES:\n")[1]) == [
        {"id": "great-northern", "description": "CFDI invoicing for great-northern.", "domains": [], "rfcs": []},
    ]
    solicitud.refresh_from_db()
    assert [solicitud.status, solicitud.guide_id, solicitud.transcripcion] == [404, "", {"facturadata": {"total": 12.5, "moneda": "MXN", "legible": True, "confianza": 0.4}}]


def test_a_ticket_two_guides_claim_is_otro(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    _write_guide(tmp_path, "double-r-diner", "names: [Double R Diner]")
    _write_guide(tmp_path, "norma-jennings", "rfcs: [DRD890224AB1]")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion(json.dumps(_ticket(fecha="2026-10-13"))))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path):
        _process(solicitud)

    assert _statuses(bxf) == [
        (102, None),
        (599, "El ticket coincide con varias guías de portal (double-r-diner, norma-jennings); hay que revisarlas"),
    ]


def test_a_ticket_past_the_invoicing_window_is_ticket_expirado(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    _write_guide(tmp_path, "double-r-diner", "names: [Double R Diner]", "invoicing_window: { max_days_after_purchase: 30 }")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion(json.dumps(_ticket(fecha="2026-09-01"))))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path), time_machine.travel("2026-10-14 09:30:00", tick=False):
        _process(solicitud)

        assert received_eventos(bxf)[0]["transcripcion"] == {
            "comercio": "Double R Diner", "rfc_emisor": "DRD890224AB1", "fecha": "2026-09-01", "total": 38.5,
            "moneda": "MXN", "folio": "DR-0451", "sucursal": "Twin Peaks", "confianza": 0.97,
        }
        assert _statuses(bxf) == [
            (102, None),
            (410, (
                "ticket: purchase 2026-09-01 is past the invoicing window (cutoff 2026-10-01 — 30 days after purchase). "
                "If this portal allows longer, set invoicing_window.max_days_after_purchase in the guide."
            )),
        ]
    solicitud.refresh_from_db()
    assert solicitud.guide_id == "double-r-diner"


def test_a_ticket_missing_what_the_guide_requires_is_datos_incompletos(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    _write_guide(tmp_path, "double-r-diner", "names: [Double R Diner]", "required_ticket_fields: [invoice_data.facturacion_folio]")
    ticket = _ticket(fecha="2026-10-13")
    del ticket["invoice_data"]
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion(json.dumps(ticket)))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path), time_machine.travel("2026-10-14 09:30:00", tick=False):
        _process(solicitud)

        assert _statuses(bxf) == [
            (102, None),
            (422, "ticket: missing required field 'invoice_data.facturacion_folio' (required by guide double-r-diner)"),
        ]


def test_the_router_picks_the_guide_when_nothing_matches_exactly(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    _write_guide(tmp_path, "double-r-diner", "names: [RR Diner]", "invoicing_window: { max_days_after_purchase: 30 }")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=[
        completion(json.dumps(_ticket(fecha="2026-09-01"))),
        completion("double-r-diner"),
    ])
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path), time_machine.travel("2026-10-14 09:30:00", tick=False):
        _process(solicitud)

        solicitud.refresh_from_db()
        assert [solicitud.guide_id, [status for status, _ in _statuses(bxf)]] == ["double-r-diner", [102, 410]]


def test_without_guides_it_searches_for_the_merchants_portal(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    openai = respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion(json.dumps(_ticket(fecha="2026-09-01"))))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path), time_machine.travel("2026-10-14 09:30:00", tick=False):
        _process(solicitud)

        solicitud.refresh_from_db()
        # no guides → no router call; the generic guide's default window is the purchase month
        assert [solicitud.guide_id, openai.call_count, _statuses(bxf)[1][0]] == ["generic-double-r-diner", 1, 410]


def test_a_solicitud_already_processed_is_left_alone():
    solicitud = SolicitudFactory(referencia="cooper", status=Solicitud.Status.EN_PROCESO, secuencia=2)

    _process(solicitud)

    solicitud.refresh_from_db()
    assert [solicitud.status, solicitud.secuencia, solicitud.eventos.count()] == [103, 2, 0]


def test_only_dates_and_amounts_bxf_can_store_go_in_the_transcripcion(tmp_path):
    solicitud = SolicitudFactory(referencia="cooper")
    ticket = {"facturadata": {"store_name": "Big Ed's Gas Farm", "fecha": "13/10/26", "total": "$40", "folio": "", "legible": True},
              "purchase": {"date": "2026-09-01"}}
    respx.get("https://s3.test/tickets/cooper.jpg").mock(return_value=httpx.Response(200, content=_photo()))
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion(json.dumps(ticket)))
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(GUIDES_DIR=tmp_path), time_machine.travel("2026-10-14 09:30:00", tick=False):
        _process(solicitud)

        assert [(e["status"], e.get("transcripcion")) for e in received_eventos(bxf)] == [
            (102, {"comercio": "Big Ed's Gas Farm"}),
            (410, None),
        ]


def _process(solicitud):
    from solicitudes.tasks import process_solicitud

    process_solicitud.enqueue(solicitud.id)
    perform_enqueued_tasks()


def _statuses(route):
    return [(evento["status"], evento["status_detalle"]) for evento in received_eventos(route)]


def _sent_at(route, index):
    return json.loads(route.calls[index].request.content)["enviado_at"]


def _ticket(fecha):
    return {
        "facturadata": {"store_name": "Double R Diner", "rfc": "DRD890224AB1", "fecha": fecha, "total": 38.5, "moneda": "MXN",
                        "folio": "DR-0451", "sucursal": "Twin Peaks", "legible": True, "confianza": 0.97},
        "invoice_data": {"facturacion_folio": "DR-0451"},
        "purchase": {"date": fecha, "total": 38.5},
    }


def _write_guide(guides_dir, guide_id, match, *extra):
    lines = [f"id: {guide_id}", f"description: CFDI invoicing for {guide_id}.", f"match:\n  {match}",
             f"portal_url: https://facturacion.{guide_id}.test/", *extra]
    (guides_dir / f"{guide_id}.md").write_text("---\n" + "\n".join(lines) + "\n---\n1. Fill the form.\n", encoding="utf-8")


def _photo():
    out = io.BytesIO()
    Image.new("RGB", (60, 90), (250, 248, 240)).save(out, format="JPEG")
    return out.getvalue()
