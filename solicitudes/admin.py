"""Read-only view of solicitudes and their callbacks, for support."""

from django.contrib import admin

from solicitudes.models import Evento, Solicitud


class ReadOnly:
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class EventoInline(ReadOnly, admin.TabularInline):
    model = Evento
    fields = ("secuencia", "status", "state", "attempts", "http_status", "last_error", "delivered_at", "payload")


@admin.register(Solicitud)
class SolicitudAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ("id", "referencia", "intento", "status", "guide_id", "created_at")
    list_filter = ("status",)
    search_fields = ("id", "referencia")
    inlines = [EventoInline]
