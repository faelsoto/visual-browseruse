from django.contrib import admin
from django.urls import path

from solicitudes import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("v1/solicitudes", views.crear, name="crear_solicitud"),
]
