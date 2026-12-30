from django.urls import path

from . import bank_views, code_views, comment_views, desk, import_views, plagiarism_views, practice_views, views

app_name = "assessments"

urlpatterns = [
    # baholash bo'limi
    path("baholash/", desk.desk, name="desk"),
    path("baholash/<slug:slug>/", desk.desk_course, name="desk_course"),
    path("tayyor-izoh/", comment_views.comment_save, name="comment_save"),
    path("tayyor-izoh/<int:pk>/ochirish/", comment_views.comment_delete, name="comment_delete"),
    # testlar
    path("kurslar/<slug:slug>/test/yangi/", views.quiz_create, name="quiz_create"),
    path("test/<int:pk>/", views.quiz_detail, name="quiz_detail"),
    path("test/<int:pk>/tahrirlash/", views.quiz_edit, name="quiz_edit"),
    path("test/<int:pk>/ochirish/", views.quiz_delete, name="quiz_delete"),
    path("test/<int:pk>/savol/yangi/", views.question_create, name="question_create"),
    path("test/<int:pk>/savol/fayldan/", import_views.question_import, name="question_import"),
    path("test/<int:pk>/savol/fayldan/korish/", import_views.question_import_preview, name="question_import_preview"),
    path("test/savol-namunasi/<str:ext>/", import_views.question_import_sample, name="question_import_sample"),
    path("savol/<int:pk>/tahrirlash/", views.question_edit, name="question_edit"),
    path("savol/<int:pk>/qayta-hisoblash/", views.question_regrade, name="question_regrade"),
    path("savol/<int:pk>/ochirish/", views.question_delete, name="question_delete"),
    path("test/<int:pk>/topshirish/", views.quiz_take, name="quiz_take"),
    path("test/<int:pk>/saqlash/", views.quiz_save, name="quiz_save"),
    path("natija/<int:pk>/", views.attempt_result, name="attempt_result"),
    # savollar banki
    path("kurslar/<slug:slug>/savollar-banki/", bank_views.bank_list, name="bank"),
    path("kurslar/<slug:slug>/savollar-banki/yangi/", bank_views.bank_question_create, name="bank_question_create"),
    path("kurslar/<slug:slug>/savollar-banki/amal/", bank_views.bank_action, name="bank_action"),
    path("kurslar/<slug:slug>/savollar-banki/fayldan/", import_views.bank_import, name="bank_import"),
    path("kurslar/<slug:slug>/savollar-banki/fayldan/korish/", import_views.bank_import_preview, name="bank_import_preview"),
    path("test/<int:pk>/bankka/", bank_views.quiz_to_bank, name="quiz_to_bank"),
    path("test/<int:pk>/tasodifiy/", bank_views.draw_add, name="draw_add"),
    path("test/tasodifiy/<int:pk>/ochirish/", bank_views.draw_delete, name="draw_delete"),
    # xatolar ustida mashq
    path("kurslar/<slug:slug>/mashq/", practice_views.practice, name="practice"),
    path("kurslar/<slug:slug>/mashq/<int:pk>/", practice_views.practice_check, name="practice_check"),
    # topshiriqlar
    path("kurslar/<slug:slug>/topshiriq/yangi/", views.assignment_create, name="assignment_create"),
    path("topshiriq/<int:pk>/", views.assignment_detail, name="assignment_detail"),
    path("topshiriq/<int:pk>/tahrirlash/", views.assignment_edit, name="assignment_edit"),
    path("topshiriq/<int:pk>/ochirish/", views.assignment_delete, name="assignment_delete"),
    path("topshiriq/<int:pk>/avto-tekshirish/", code_views.code_check_edit, name="code_check_edit"),
    path("topshiriq/<int:pk>/avto-tekshirish/hammasi/", code_views.code_check_all, name="code_check_all"),
    path("topshiriq/<int:pk>/sinash/", code_views.code_try, name="code_try"),
    # tekshirish va code review
    path("ishlar/<int:pk>/avto-tekshirish/", code_views.code_check_again, name="code_check_again"),
    path("ishlar/<int:pk>/avto-baho/", code_views.code_grade_accept, name="code_grade_accept"),
    path("ishlar/<int:pk>/", views.submission_detail, name="submission_detail"),
    path("ishlar/<int:pk>/kod/", views.submission_code, name="submission_code"),
    path("ishlar/<int:pk>/baholash/", views.submission_grade, name="submission_grade"),
    path("ishlar/<int:pk>/izoh/", views.review_comment_add, name="review_comment_add"),
    path("izoh/<int:pk>/ochirish/", views.review_comment_delete, name="review_comment_delete"),
    # ochiq savollar (mavzu ichida)
    path("mavzu/<int:pk>/ochiq-savol/yangi/", views.open_question_create, name="open_question_create"),
    path("ochiq-savol/<int:pk>/tahrirlash/", views.open_question_edit, name="open_question_edit"),
    path("ochiq-savol/<int:pk>/ochirish/", views.open_question_delete, name="open_question_delete"),
    path("javob/<str:kind>/<int:pk>/", views.answer_submit, name="answer_submit"),
    path("javob-fayli/<int:pk>/", views.answer_file, name="answer_file"),
    path("ochiq-savol/<int:pk>/javoblar/", views.open_question_answers, name="open_question_answers"),
    path("ochiq-javob/<int:pk>/baholash/", views.open_answer_grade, name="open_answer_grade"),
    # plagiat
    path("plagiat/", plagiarism_views.plagiarism_list, name="plagiarism_list"),
    path("plagiat/sozlash/", plagiarism_views.plagiarism_settings, name="plagiarism_settings"),
    path("plagiat/<int:pk>/", plagiarism_views.plagiarism_open, name="plagiarism_open"),
    path("plagiat/<int:pk>/holat/", plagiarism_views.plagiarism_update, name="plagiarism_update"),
    path("plagiat/<int:pk>/guruh/", plagiarism_views.plagiarism_group, name="plagiarism_group"),
    path("plagiat/<str:kind>/<int:pk>/<int:student_a>/<int:student_b>/", plagiarism_views.plagiarism_pair, name="plagiarism_pair"),
]
