from django.urls import path

from . import views

app_name = "privacy"

urlpatterns = [
    path("maxfiylik/", views.policy_page, name="policy"),
    path("accounts/ochirish/", views.delete_account, name="delete_account"),
    path("accounts/ochirish/bekor/", views.cancel_request, name="cancel_request"),
    path("boshqaruv/maxfiylik/", views.policy_edit, name="policy_edit"),
    path("boshqaruv/ochirish-sorovlari/", views.requests, name="requests"),
    path("boshqaruv/ochirish-sorovlari/<int:pk>/<str:action>/", views.request_action, name="request_action"),
]
