from django.urls import path

from . import course_form_views as cfv
from . import views

app_name = "design"

urlpatterns = [
    path("forma/<slug:slug>/", views.public_form, name="public_form"),
    path("boshqaruv/kurs-formasi/", cfv.course_form, name="course_form"),
    path("boshqaruv/kurs-formasi/tartib/", cfv.field_order, name="course_field_order"),
    path("boshqaruv/kurs-formasi/<int:pk>/", cfv.field_edit, name="course_field_edit"),
    path("boshqaruv/kurs-formasi/<int:pk>/olib-tashlash/", cfv.field_remove, name="course_field_remove"),
    path("boshqaruv/kurs-formasi/<int:pk>/qaytarish/", cfv.field_restore, name="course_field_restore"),
    path("boshqaruv/kurs-formasi/<int:pk>/ochirish/", cfv.field_delete, name="course_field_delete"),
]
