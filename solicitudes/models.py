"""A Solicitud is one attempt (intento) to invoice one BXF ticket (referencia);
its Eventos are the signed callbacks that report each status change back to BXF."""

import uuid

from django.db import models


def generate_id() -> str:
    return f"fac_{uuid.uuid4().hex}"


class SolicitudQuerySet(models.QuerySet):
    def en_curso(self):
        return self.filter(status__in=Solicitud.EN_CURSO)


class Solicitud(models.Model):
    # The contract's status codes (bxf facturacion-tickets.md §5). 100, 200, 204 and
    # 206 belong to BXF alone, so they are not here.
    class Status(models.IntegerChoices):
        # 1xx: in progress
        ENVIADO = 101, "enviado"
        TRANSCRITO = 102, "transcrito"
        EN_PROCESO = 103, "en_proceso"
        ESPERANDO_CFDI = 104, "esperando_cfdi"
        # 4xx: a problem with the ticket or its data; retrying won't fix it alone
        TICKET_ILEGIBLE = 400, "ticket_ilegible"
        COMERCIO_NO_ENCONTRADO = 404, "comercio_no_encontrado"
        YA_FACTURADO = 409, "ya_facturado"
        TICKET_EXPIRADO = 410, "ticket_expirado"
        DATOS_FISCALES_INVALIDOS = 412, "datos_fiscales_invalidos"
        ARCHIVO_INVALIDO = 415, "archivo_invalido"
        DATOS_INCOMPLETOS = 422, "datos_incompletos"
        # 5xx: our side or the portal's; the user may retry
        ERROR_API = 500, "error_api"
        PORTAL_ERROR = 502, "portal_error"
        PORTAL_NO_DISPONIBLE = 503, "portal_no_disponible"
        TIMEOUT = 504, "timeout"
        # status_detalle explains
        OTRO = 599, "otro"

    # 104 is not "in progress" for us: the portal took it and the CFDI goes by email.
    EN_CURSO = (Status.ENVIADO, Status.TRANSCRITO, Status.EN_PROCESO)

    id = models.CharField(primary_key=True, max_length=40, default=generate_id, editable=False)
    referencia = models.CharField(max_length=64, db_index=True)
    intento = models.PositiveIntegerField()
    idempotency_key = models.CharField(max_length=128, unique=True)
    callback_url = models.URLField(max_length=500)
    ticket = models.JSONField()  # url, content_type, filename, capturado_at
    receptor = models.JSONField()  # rfc, razon_social, regimen_fiscal, codigo_postal, uso_cfdi, email
    contexto = models.JSONField(default=dict, blank=True)
    status = models.PositiveSmallIntegerField(choices=Status, default=Status.ENVIADO)
    status_detalle = models.TextField(blank=True)
    secuencia = models.PositiveIntegerField(default=0)  # of the last evento emitted
    transcripcion = models.JSONField(default=dict, blank=True)  # the whole ticket read from the photo
    guide_id = models.CharField(max_length=100, blank=True)
    report = models.JSONField(default=dict, blank=True)  # the agent's run report
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = SolicitudQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "solicitudes"

    def __str__(self):
        return f"{self.referencia} #{self.intento} · {self.status} {self.get_status_display()}"


class Evento(models.Model):
    class State(models.TextChoices):
        PENDING = "pending"
        DELIVERED = "delivered"
        REJECTED = "rejected"  # BXF answered 4xx: final, never retried
        FAILED = "failed"  # BXF kept failing until the retries ran out

    solicitud = models.ForeignKey(Solicitud, on_delete=models.CASCADE, related_name="eventos")
    secuencia = models.PositiveIntegerField()
    status = models.PositiveSmallIntegerField(choices=Solicitud.Status)
    payload = models.JSONField()  # the callback body, as signed and sent
    state = models.CharField(max_length=10, choices=State, default=State.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["secuencia"]
        constraints = [models.UniqueConstraint(fields=["solicitud", "secuencia"], name="evento_secuencia_unica")]

    def __str__(self):
        return f"#{self.secuencia} · {self.status} · {self.state}"
