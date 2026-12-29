from django.urls import path

from . import files, views

app_name = "ops"

urlpatterns = [
    path("fayl/<path:name>", files.serve, name="file"),
    path("accounts/email/tasdiqlash/<str:token>/", views.email_confirm, name="email_confirm"),
    path("accounts/email/xat/", views.email_resend, name="email_resend"),
    path("boshqaruv/server/", views.server, name="server"),
    path("boshqaruv/server/xato/<int:pk>/yopish/", views.error_close, name="error_close"),
]
