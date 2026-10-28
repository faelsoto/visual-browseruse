import json

import pytest
from django.test import override_settings

from solicitudes.models import Solicitud
from tests.factories import SolicitudFactory
from tests.support.tasks import enqueued_tasks

pytestmark = pytest.mark.django_db


def test_creates_the_solicitud_and_enqueues_its_processing(client):
    response = client.post(
        "/v1/solicitudes", data=json.dumps(_payload()), content_type="application/json",
        headers={"Authorization": "Bearer test-key", "Idempotency-Key": "cooper-1"},
    )

    assert response.status_code == 202
    solicitud = Solicitud.objects.get()
    assert response.json() == {"id": solicitud.id, "referencia": "cooper", "status": 101, "status_detalle": None}
    assert solicitud.id.startswith("fac_")
    assert [
        solicitud.referencia, solicitud.intento, solicitud.idempotency_key, solicitud.callback_url,
        solicitud.ticket, solicitud.receptor, solicitud.contexto, solicitud.status, solicitud.secuencia,
    ] == [
        "cooper", 1, "cooper-1", "https://bxf.test/webhook/facturacion",
        _payload()["ticket"], _payload()["receptor"], _payload()["contexto"], 101, 0,
    ]
    assert enqueued_tasks() == [("process_solicitud", [solicitud.id], None)]


def test_the_same_idempotency_key_answers_with_the_same_solicitud(client):
    first = _post(client, _payload(), headers={"Idempotency-Key": "cooper-1"})
    again = _post(client, _payload(), headers={"Idempotency-Key": "cooper-1"})

    assert [first.status_code, again.status_code] == [202, 202]
    assert again.json() == first.json()
    assert Solicitud.objects.count() == 1
    assert len(enqueued_tasks()) == 1


def test_without_idempotency_key_referencia_and_intento_make_it(client):
    first = _post(client, _payload())
    again = _post(client, _payload())

    assert again.json() == first.json()
    assert list(Solicitud.objects.values_list("idempotency_key", flat=True)) == ["cooper-1"]


def test_a_new_intento_while_another_is_running_is_a_conflict(client):
    running = SolicitudFactory(referencia="cooper", intento=1, status=Solicitud.Status.EN_PROCESO)

    response = _post(client, _payload(intento=2))

    assert response.status_code == 409
    assert response.json() == {"error": {"codigo": 409, "mensaje": "intento en curso", "id": running.id}}
    assert list(Solicitud.objects.all()) == [running]
    assert enqueued_tasks() == []


def test_a_new_intento_after_a_final_status_starts_over(client):
    finished = SolicitudFactory(referencia="cooper", intento=1, status=Solicitud.Status.PORTAL_NO_DISPONIBLE)

    response = _post(client, _payload(intento=2))

    assert response.status_code == 202
    retry = Solicitud.objects.get(intento=2)
    assert response.json()["id"] == retry.id
    assert retry.id != finished.id
    assert enqueued_tasks() == [("process_solicitud", [retry.id], None)]


def test_rejects_a_missing_or_wrong_api_key(client):
    body = json.dumps(_payload())

    missing = client.post("/v1/solicitudes", data=body, content_type="application/json")
    wrong = client.post("/v1/solicitudes", data=body, content_type="application/json", headers={"Authorization": "Bearer other-key"})
    garbled = client.post("/v1/solicitudes", data=body, content_type="application/json", headers={"Authorization": "Bearer tést-kéy"})

    assert [missing.status_code, wrong.status_code, garbled.status_code] == [401, 401, 401]
    assert wrong.json() == {"error": {"codigo": 401, "mensaje": "Credenciales inválidas"}}
    assert Solicitud.objects.count() == 0


def test_refuses_everything_when_the_api_key_is_not_set(client):
    # without the guard an empty key would match "Bearer " and let anyone in
    with override_settings(FACTURACION_API_KEY=""):
        response = client.post("/v1/solicitudes", data=json.dumps(_payload()), content_type="application/json", headers={"Authorization": "Bearer "})

    assert response.status_code == 503
    assert response.json() == {"error": {"codigo": 503, "mensaje": "La API de facturación no está configurada"}}
    assert Solicitud.objects.count() == 0


def test_a_body_that_is_not_a_json_object_is_a_400(client):
    not_json = client.post("/v1/solicitudes", data="referencia=cooper", content_type="application/json", headers={"Authorization": "Bearer test-key"})
    a_list = client.post("/v1/solicitudes", data="[1, 2]", content_type="application/json", headers={"Authorization": "Bearer test-key"})

    assert [not_json.status_code, a_list.status_code] == [400, 400]
    assert not_json.json() == {"error": {"codigo": 599, "mensaje": "El cuerpo debe ser un objeto JSON"}}
    assert a_list.json() == not_json.json()


def test_missing_or_invalid_fields_are_a_422(client):
    payload = _payload(intento="1", callback_url="ftp://bxf.test/webhook")
    del payload["receptor"]["email"]
    del payload["ticket"]["url"]

    response = _post(client, payload)

    assert response.status_code == 422
    assert response.json() == {"error": {"codigo": 422, "mensaje": "Faltan o no son válidos: ticket.url, receptor.email, intento, callback_url"}}
    assert Solicitud.objects.count() == 0


def test_a_photo_that_is_not_jpg_png_or_webp_is_a_415(client):
    payload = _payload()
    payload["ticket"]["content_type"] = "image/heic"

    response = _post(client, payload)

    assert response.status_code == 422
    assert response.json() == {"error": {"codigo": 415, "mensaje": "Solo aceptamos fotos JPG, PNG o WebP, no image/heic"}}


def test_an_invalid_receptor_is_a_412(client):
    payload = _payload()
    payload["receptor"].update(rfc="PACKARD", regimen_fiscal=999)

    response = _post(client, payload)

    assert response.status_code == 422
    assert response.json() == {"error": {"codigo": 412, "mensaje": (
        "fiscal data: rfc 'PACKARD' is not a valid RFC (12/13 chars: AAAA999999XXX); "
        "fiscal data: regimen_fiscal '999' is not in the SAT c_RegimenFiscal catalog"
    )}}
    assert Solicitud.objects.count() == 0


def test_only_answers_post(client):
    response = client.get("/v1/solicitudes", headers={"Authorization": "Bearer test-key"})

    assert response.status_code == 405


def _post(client, payload, headers=None):
    return client.post(
        "/v1/solicitudes", data=json.dumps(payload), content_type="application/json",
        headers={"Authorization": "Bearer test-key", **(headers or {})},
    )


def _payload(**overrides):
    return {
        "referencia": "cooper",
        "intento": 1,
        "callback_url": "https://bxf.test/webhook/facturacion",
        "ticket": {
            "url": "https://s3.test/tickets/cooper.jpg?X-Amz-Expires=172800",
            "content_type": "image/jpeg",
            "filename": "ticket-cooper.jpg",
            "capturado_at": "2026-10-13T18:42:10-06:00",
        },
        "receptor": {
            "rfc": "PSA890408TP4",
            "razon_social": "PACKARD SAWMILL",
            "regimen_fiscal": "601",
            "codigo_postal": "98065",
            "uso_cfdi": "G03",
            "email": "cooper-xcooper@boxfactura.com",
        },
        "contexto": {"buzon_email": "cooper@boxfactura.com", "usuario_email": "dale.cooper@fbi.gov", "idioma": "es-MX"},
        **overrides,
    }
