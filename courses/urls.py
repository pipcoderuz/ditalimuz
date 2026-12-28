from django.urls import path

from . import manage, tasks, views

app_name = "courses"

urlpatterns = [
    path("", views.course_list, name="course_list"),
    path("yangi/", manage.course_create, name="course_create"),
    path("talabalarim/", views.my_students, name="my_students"),
    path("sertifikat/<str:code>/", views.certificate, name="certificate"),
    path("modul/<int:pk>/tahrirlash/", views.module_edit, name="module_edit"),
    path("modul/<int:pk>/ochirish/", manage.module_delete, name="module_delete"),
    path("modul/<int:pk>/mavzu/yangi/", views.topic_create, name="topic_create"),
    path("mavzu/<int:pk>/", views.topic_detail, name="topic_detail"),
    path("mavzu/<int:pk>/tahrirlash/", views.topic_edit, name="topic_edit"),
    path("mavzu/<int:pk>/ochirish/", manage.topic_delete, name="topic_delete"),
    path("mavzu/<int:pk>/tugatish/", views.topic_complete, name="topic_complete"),
    path("topshiriq/<str:kind>/<int:pk>/chat/", tasks.task_chat, name="task_chat"),
    path("topshiriq/<str:kind>/<int:pk>/talaba/<int:student_id>/", tasks.task_review, name="task_review"),
    path("topshiriq/<str:kind>/<int:pk>/talaba/<int:student_id>/baho/", tasks.task_grade, name="task_grade"),
    path("kompetensiya/<int:pk>/tahrirlash/", views.competency_edit, name="competency_edit"),
    path("kompetensiya/<int:pk>/ochirish/", views.competency_delete, name="competency_delete"),
    path("<slug:slug>/", views.course_detail, name="course_detail"),
    path("<slug:slug>/oqish/", views.learn, name="learn"),
    path("<slug:slug>/tahrirlash/", manage.course_edit, name="course_edit"),
    path("<slug:slug>/tuzilish/", manage.structure, name="structure"),
    path("<slug:slug>/tuzilish/tartib/", manage.structure_order, name="structure_order"),
    path("<slug:slug>/tuzilish/modul/", manage.module_quick, name="module_quick"),
    path("modul/<int:pk>/mavzu/tez/", manage.topic_quick, name="topic_quick"),
    path("<slug:slug>/nashr/", manage.course_publish, name="course_publish"),
    path("<slug:slug>/nusxa/", manage.course_duplicate, name="course_duplicate"),
    path("<slug:slug>/ochirish/", manage.course_delete, name="course_delete"),
    path("<slug:slug>/yozilish/", views.enroll, name="enroll"),
    path("<slug:slug>/modul/yangi/", views.module_create, name="module_create"),
    path("<slug:slug>/kompetensiyalar/", views.competencies, name="competencies"),
]
