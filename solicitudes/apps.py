from django.apps import AppConfig


class SolicitudesConfig(AppConfig):
    name = "solicitudes"

    def ready(self):
        from solicitudes import checks  # noqa: F401  (registers the system checks)
