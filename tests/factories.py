"""FactoryBot's role: every test builds the data it needs, nothing shared."""

import factory

from solicitudes.models import Evento, Solicitud


class SolicitudFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Solicitud

    referencia = factory.Sequence(lambda n: f"truman{n}")
    intento = 1
    idempotency_key = factory.LazyAttribute(lambda s: f"{s.referencia}-{s.intento}")
    callback_url = "https://bxf.test/webhook/facturacion"
    ticket = factory.LazyAttribute(lambda s: {
        "url": f"https://s3.test/tickets/{s.referencia}.jpg",
        "content_type": "image/jpeg",
        "filename": f"ticket-{s.referencia}.jpg",
        "capturado_at": "2026-10-13T18:42:10-06:00",
    })
    receptor = factory.LazyAttribute(lambda s: {
        "rfc": "PSA890408TP4",
        "razon_social": "PACKARD SAWMILL",
        "regimen_fiscal": "601",
        "codigo_postal": "98065",
        "uso_cfdi": "G03",
        "email": f"cooper-x{s.referencia}@boxfactura.com",
    })


class EventoFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Evento

    solicitud = factory.SubFactory(SolicitudFactory)
    secuencia = 1
    status = Solicitud.Status.TRANSCRITO
    payload = factory.LazyAttribute(lambda e: {
        "id": e.solicitud.id, "referencia": e.solicitud.referencia, "secuencia": e.secuencia,
        "enviado_at": "2026-10-13T18:45:02Z", "status": e.status, "status_detalle": None,
    })
