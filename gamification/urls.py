from django.urls import path

from . import views

app_name = "gamification"

urlpatterns = [
    path("kurslar/<slug:slug>/reyting/", views.leaderboard, name="leaderboard"),
    path("kurslar/<slug:slug>/yutuqlar/", views.achievements, name="achievements"),
    path("kurslar/<slug:slug>/yutuqlar/holat/", views.achievements_switch, name="achievements_switch"),
    path("kurslar/<slug:slug>/yutuqlar/tayyor/", views.achievements_standard, name="achievements_standard"),
    path("kurslar/<slug:slug>/yutuqlar/yangi/", views.achievement_create, name="achievement_create"),
    path("yutuqlar/<int:pk>/tahrirlash/", views.achievement_edit, name="achievement_edit"),
    path("yutuqlar/<int:pk>/ochirish/", views.achievement_delete, name="achievement_delete"),
]
