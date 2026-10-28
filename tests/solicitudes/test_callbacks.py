from datetime import datetime, timezone

import httpx
import pytest
import respx
import time_machine
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from solicitudes.callbacks import deliver_pending, emit
from tests.factories import EventoFactory, SolicitudFactory
from tests.support.bxf import received_eventos
from tests.support.tasks import enqueued_tasks, perform_enqueued_tasks

pytestmark = pytest.mark.django_db


def test_sends_each_status_change_signed_and_in_order():
    solicitud = SolicitudFactory(referencia="cooper")
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200, json={"recibido": True}))

    with time_machine.travel("2026-10-14 09:30:00", tick=False):
        emit(solicitud, 102, transcripcion={"comercio": "Double R Diner"})
        emit(solicitud, 503, "El portal de Double R Diner no carga")

        assert received_eventos(bxf) == [
            {"id": solicitud.id, "referencia": "cooper", "secuencia": 1, "enviado_at": "2026-10-14T15:30:00Z",
             "status": 102, "status_detalle": None, "transcripcion": {"comercio": "Double R Diner"}},
            {"id": solicitud.id, "referencia": "cooper", "secuencia": 2, "enviado_at": "2026-10-14T15:30:00Z",
             "status": 503, "status_detalle": "El portal de Double R Diner no carga"},
        ]
    assert [(e.secuencia, e.status, e.state, e.attempts, e.http_status, e.delivered_at) for e in solicitud.eventos.all()] == [
        (1, 102, "delivered", 1, 200, datetime(2026, 10, 14, 15, 30, tzinfo=timezone.utc)),
        (2, 503, "delivered", 1, 200, datetime(2026, 10, 14, 15, 30, tzinfo=timezone.utc)),
    ]
    solicitud.refresh_from_db()
    assert [solicitud.status, solicitud.status_detalle, solicitud.secuencia] == [503, "El portal de Double R Diner no carga", 2]


def test_retries_with_backoff_until_bxf_answers():
    solicitud = SolicitudFactory(referencia="cooper")
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(side_effect=[httpx.Response(503, text="Service Unavailable"), httpx.Response(200)])

    with time_machine.travel("2026-10-14 09:30:00", tick=False):
        emit(solicitud, 102)
        perform_enqueued_tasks()  # the retry is not due yet

        assert enqueued_tasks() == [("deliver_eventos", [solicitud.id], datetime(2026, 10, 14, 15, 31, tzinfo=timezone.utc))]
        assert [bxf.call_count, solicitud.eventos.get().state, solicitud.eventos.get().last_error] == [1, "pending", "HTTP 503: Service Unavailable"]

    with time_machine.travel("2026-10-14 09:31:00", tick=False):
        perform_enqueued_tasks()

        assert [e["secuencia"] for e in received_eventos(bxf)] == [1, 1]
    evento = solicitud.eventos.get()
    assert [evento.state, evento.attempts, evento.http_status, evento.last_error] == ["delivered", 2, 200, ""]
    assert enqueued_tasks() == []


def test_an_evento_waiting_for_a_retry_holds_back_the_next_ones():
    solicitud = SolicitudFactory(referencia="cooper")
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(502))

    with time_machine.travel("2026-10-14 09:30:00", tick=False):
        emit(solicitud, 102)
        emit(solicitud, 103)

        # 102 was tried again when 103 came; 103 never went out ahead of it
        assert [e["secuencia"] for e in received_eventos(bxf)] == [1, 1]
    assert [(e.secuencia, e.state, e.attempts) for e in solicitud.eventos.all()] == [(1, "pending", 2), (2, "pending", 0)]
    assert [run_after for _, _, run_after in enqueued_tasks()] == [
        datetime(2026, 10, 14, 15, 31, tzinfo=timezone.utc),
        datetime(2026, 10, 14, 15, 35, tzinfo=timezone.utc),
    ]


def test_a_4xx_is_final_and_the_next_eventos_still_go():
    solicitud = SolicitudFactory(referencia="cooper")
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(side_effect=[
        httpx.Response(409, json={"error": "El id de la solicitud no coincide"}),
        httpx.Response(200),
    ])

    with time_machine.travel("2026-10-14 09:30:00", tick=False):
        emit(solicitud, 102)
        emit(solicitud, 103)

        assert [e["secuencia"] for e in received_eventos(bxf)] == [1, 2]
    assert [(e.secuencia, e.state, e.http_status, e.last_error) for e in solicitud.eventos.all()] == [
        (1, "rejected", 409, '{"error":"El id de la solicitud no coincide"}'),
        (2, "delivered", 200, ""),
    ]
    assert enqueued_tasks() == []


def test_no_answer_at_all_is_retried():
    solicitud = SolicitudFactory(referencia="cooper")
    respx.post("https://bxf.test/webhook/facturacion").mock(side_effect=httpx.ConnectTimeout("timed out"))

    with time_machine.travel("2026-10-14 09:30:00", tick=False):
        emit(solicitud, 102)

    evento = solicitud.eventos.get()
    assert [evento.state, evento.attempts, evento.http_status, evento.last_error] == ["pending", 1, None, "ConnectTimeout: timed out"]
    assert enqueued_tasks() == [("deliver_eventos", [solicitud.id], datetime(2026, 10, 14, 15, 31, tzinfo=timezone.utc))]


def test_gives_up_after_the_last_retry():
    evento = EventoFactory(solicitud=SolicitudFactory(referencia="cooper"), attempts=5)
    respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(500, text="boom"))

    deliver_pending(evento.solicitud)

    evento.refresh_from_db()
    assert [evento.state, evento.attempts, evento.last_error] == ["failed", 6, "HTTP 500: boom"]
    assert enqueued_tasks() == []


def test_refuses_to_send_callbacks_it_cannot_sign():
    solicitud = SolicitudFactory(referencia="cooper")
    bxf = respx.post("https://bxf.test/webhook/facturacion").mock(return_value=httpx.Response(200))

    with override_settings(FACTURACION_WEBHOOK_SECRET=""), pytest.raises(ImproperlyConfigured) as error:
        emit(solicitud, 102)

    assert str(error.value) == "FACTURACION_WEBHOOK_SECRET is not set; BXF would reject every callback"
    assert [bxf.call_count, solicitud.eventos.get().state] == [0, "pending"]
