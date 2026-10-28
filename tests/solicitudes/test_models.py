import pytest

from solicitudes.models import Solicitud
from tests.factories import SolicitudFactory

pytestmark = pytest.mark.django_db


def test_en_curso_is_what_the_agent_has_not_finished():
    solicitudes = {status: SolicitudFactory(status=status) for status in (101, 102, 103, 104, 409, 503, 599)}

    assert set(Solicitud.objects.en_curso()) == {solicitudes[101], solicitudes[102], solicitudes[103]}
