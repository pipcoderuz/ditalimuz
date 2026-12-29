from django.urls import path

from . import views

app_name = "telegram"

urlpatterns = [
    path("telegram/", views.settings_page, name="settings"),
    path("telegram/holat/", views.status, name="status"),
    path("telegram/uzish/", views.disconnect, name="disconnect"),
    path("boshqaruv/telegram/", views.panel, name="panel"),
]
