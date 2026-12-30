from django.urls import path

from . import views

app_name = "study"

urlpatterns = [
    path("qidiruv/", views.search_page, name="search"),
    path("eslatmalarim/", views.notes, name="notes"),
    path("eslatmalarim/<int:pk>/", views.note_save, name="note_save"),
]
