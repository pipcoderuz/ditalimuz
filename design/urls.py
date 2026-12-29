from django.urls import path

from . import course_form_views as cfv
from . import panel_views, views
from .language import set_language

app_name = "design"

urlpatterns = [
    path("til/", set_language, name="set_language"),
    path("forma/<slug:slug>/", views.public_form, name="public_form"),
    path("boshqaruv/kurs-formasi/", cfv.course_form, name="course_form"),
    path("boshqaruv/kurs-formasi/tartib/", cfv.field_order, name="course_field_order"),
    path("boshqaruv/kurs-formasi/<int:pk>/", cfv.field_edit, name="course_field_edit"),
    path("boshqaruv/kurs-formasi/<int:pk>/olib-tashlash/", cfv.field_remove, name="course_field_remove"),
    path("boshqaruv/kurs-formasi/<int:pk>/qaytarish/", cfv.field_restore, name="course_field_restore"),
    path("boshqaruv/kurs-formasi/<int:pk>/ochirish/", cfv.field_delete, name="course_field_delete"),
    path("boshqaruv/menyu/", panel_views.menu, name="menu"),
    path("boshqaruv/yozuvlar/", panel_views.texts, name="texts"),
    path("boshqaruv/tarjimalar/", panel_views.translations, name="translations"),
    path("boshqaruv/bloklar/", panel_views.blocks, name="blocks"),
    path("boshqaruv/bloklar/yangi/<slug:kind>/", panel_views.block_create, name="block_create"),
    path("boshqaruv/bloklar/<int:pk>/", panel_views.block_edit, name="block_edit"),
    path("boshqaruv/bloklar/<int:pk>/<str:action>/", panel_views.block_action, name="block_action"),
]
