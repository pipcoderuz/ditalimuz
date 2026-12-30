"""«Talaba sifatida ko'rish»: o'qituvchi o'z kursini alohida talaba hisobi ochmasdan, talaba ko'radigan holida ko'radi.

Qanday ishlaydi: tanlangan kurs sessiyada turadi. Shu kursning talaba sahifasi (PAGES) so'ralganda vaqtinchalik talaba yaratilib, kursga
yoziladi, sahifa uning nomidan chiziladi va tranzaksiya har doim bekor qilinadi. Shuning uchun sahifa haqiqiy talabanikidan farq qilmaydi,
statistika, reyting va ro'yxatlarda esa iz qolmaydi. Boshqa hamma sahifa odatdagidek o'qituvchi nomidan ochiladi.

Kurs va mavzular qoralama bo'lsa ham ochiladi (ular ham shu tranzaksiya ichida ochiq qilinadi), qulflar ham ochiq turadi (courses/access.py: CourseState.previewing), aks holda o'qituvchi faqat birinchi
mavzuni ko'rardi. Hech narsa yuborilmaydi: formalarni assets/src/app.js to'xtatadi, chat ulanmaydi.
"""
import uuid

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assessments import sessions
from assessments.models import Assignment, OpenQuestion, Quiz
from design.texts import tr

from .models import Course, Enrollment, Topic

SESSION_KEY = "talaba_korinishi"


def _by_slug(kw):
    return get_object_or_404(Course, slug=kw["slug"]).pk


def _item(model):
    return lambda kw: get_object_or_404(model, pk=kw["pk"]).course_id


def _task(kw):
    model = {"quiz": Quiz, "assignment": Assignment, "question": OpenQuestion}.get(kw["kind"])
    return _item(model)(kw) if model else None


def _topic(kw):
    return get_object_or_404(Topic.objects.select_related("module"), pk=kw["pk"]).module.course_id


# Talaba nomidan ochiladigan sahifalar: url nomi -> sahifaning kursi
PAGES = {
    "courses:course_detail": _by_slug, "courses:learn": _by_slug, "courses:topic_detail": _topic, "courses:task_chat": _task,
    "community:course_chat": _by_slug, "gamification:leaderboard": _by_slug, "analytics:student_stats_me": _by_slug,
    "assessments:quiz_detail": _item(Quiz), "assessments:quiz_take": _item(Quiz), "assessments:assignment_detail": _item(Assignment),
}
TEACHER_TOO = {"courses:course_detail", "courses:topic_detail", "gamification:leaderboard", "assessments:quiz_detail", "assessments:assignment_detail"}


def start(request, course):
    request.session[SESSION_KEY] = course.pk


def stop(request):
    request.session.pop(SESSION_KEY, None)


class PreviewMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.preview = None
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        name = request.resolver_match.view_name
        if name not in PAGES or not (request.user.is_authenticated and request.user.can_teach):
            return None
        chosen = request.session.get(SESSION_KEY)
        if chosen is None or PAGES[name](kwargs) != chosen:
            return None
        course = Course.objects.get(pk=chosen)
        if not course.can_manage(request.user):       # kurs boshqa o'qituvchiga o'tgan
            stop(request)
            return None
        if name == "assessments:quiz_take" and "start" in request.POST:
            return redirect(request.path)
        if request.method not in ("GET", "HEAD") or name == "community:course_chat":
            messages.info(request, tr("Bu talaba ko'rinishi: hech narsa yuborilmaydi va saqlanmaydi."))
            return redirect(Quiz.objects.get(pk=kwargs["pk"]) if name == "assessments:quiz_take" else course)
        back = request.get_full_path() if name in TEACHER_TOO else course.get_absolute_url()
        if name == "assessments:quiz_take":
            back = reverse("assessments:quiz_detail", args=[kwargs["pk"]])
        return self.as_student(request, course, back, lambda: view(request, *args, **kwargs),
                               quiz_id=kwargs["pk"] if name == "assessments:quiz_take" else None)

    def as_student(self, request, course, back, render, quiz_id=None):
        teacher = request.user
        try:
            with transaction.atomic():
                Course.objects.filter(pk=course.pk).update(is_published=True)
                waiting = Topic.objects.filter(module__course=course).waiting().update(publish_at=timezone.now(), announced=True)
                student = User(username=f"korinish-{uuid.uuid4().hex}", first_name=tr("Talaba"), role=User.Role.STUDENT, language=teacher.language)
                student.set_unusable_password()
                student.save()
                Enrollment.objects.create(course=course, student=student)
                student.previewing = True
                request.user, request.preview = student, {"course": course, "back": back, "waiting": waiting}
                if quiz_id:                           # «Testni boshlash» bosilgandek: savollar talabaga tushadigan ko'rinishda
                    sessions.start(Quiz.objects.get(pk=quiz_id), student)
                response = render()
                transaction.set_rollback(True)        # xato chiqsa atomic o'zi bekor qiladi; chiqmasa ham hech narsa saqlanmaydi
                return response
        finally:
            request.user = teacher
