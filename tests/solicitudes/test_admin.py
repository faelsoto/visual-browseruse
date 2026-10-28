import pytest
from django.contrib.auth.models import User

from tests.factories import EventoFactory, SolicitudFactory

pytestmark = pytest.mark.django_db


def test_support_can_look_up_a_solicitud_and_its_callbacks(client):
    client.force_login(User.objects.create_superuser("hawk", "hawk@twinpeaks.test", "log-lady"))
    solicitud = SolicitudFactory(referencia="cooper", status=503, status_detalle="El portal no carga")
    EventoFactory(solicitud=solicitud, secuencia=1, status=102, state="delivered")
    EventoFactory(solicitud=solicitud, secuencia=2, status=503, state="pending", last_error="HTTP 502: Bad Gateway")

    listing = client.get("/admin/solicitudes/solicitud/", {"q": "cooper"})
    detail = client.get(f"/admin/solicitudes/solicitud/{solicitud.id}/change/")

    assert [listing.status_code, detail.status_code] == [200, 200]
    assert [row.pk for row in listing.context["cl"].result_list] == [solicitud.id]
    assert detail.context["title"] == "Vista solicitud"
    assert str(detail.context["original"]) == "cooper #1 · 503 portal_no_disponible"
    eventos = detail.context["inline_admin_formsets"][0]
    assert [str(form.original) for form in eventos] == ["#1 · 102 · delivered", "#2 · 503 · pending"]


def test_nobody_creates_or_edits_solicitudes_by_hand(client):
    client.force_login(User.objects.create_superuser("hawk", "hawk@twinpeaks.test", "log-lady"))
    solicitud = SolicitudFactory(referencia="cooper")

    add = client.get("/admin/solicitudes/solicitud/add/")
    delete = client.post(f"/admin/solicitudes/solicitud/{solicitud.id}/delete/", {"post": "yes"})

    assert [add.status_code, delete.status_code] == [403, 403]
