from django.tasks import task

from solicitudes import callbacks, pipeline
from solicitudes.models import Solicitud


@task
def process_solicitud(solicitud_id):
    pipeline.process(Solicitud.objects.get(pk=solicitud_id))


@task
def deliver_eventos(solicitud_id):
    callbacks.deliver_pending(Solicitud.objects.get(pk=solicitud_id))
