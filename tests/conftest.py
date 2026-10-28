"""Suite-wide guards, like bxf's test_helper: no real HTTP and no leftover tasks."""

import pytest
import respx


@pytest.fixture(autouse=True)
def _stubbed_http():
    """WebMock's disable_net_connect!: an HTTP call outside localhost that no test
    stubbed (respx.post(...)) fails. Local Chrome/CDP and the fake portal stay real.
    The global router drops every stub when the test ends."""
    with respx.mock:
        respx.route(host="127.0.0.1").pass_through()
        respx.route(host="localhost").pass_through()
        yield


@pytest.fixture(autouse=True)
def _no_enqueued_tasks():
    from django.tasks import default_task_backend

    default_task_backend.clear()
