"""Savollar banki sahifalari (o'qituvchi). Qoidalar: assessments/bank.py."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.permissions import teacher_required
from accounts.richtext import excerpt
from courses.models import Course
from design.texts import get_text, tr, word_choices

from . import bank
from .forms import DrawForm, course_topics
from .models import Difficulty, Quiz, QuizDraw
from .views import _manage_course, _question_view

PAGE = 30


def _course(request, slug):
    return _manage_course(request, get_object_or_404(Course, slug=slug))


def _quiz(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course", "topic"), pk=pk)
    _manage_course(request, quiz.course)
    return quiz


@teacher_required
def bank_list(request, slug):
    """?q=&mavzu=<id>|yoq&komp=<id>|yoq&daraja=  &test=<id> — tanlangan savollar shu testga qo'shiladi."""
    course = _course(request, slug)
    get = lambda name: request.GET.get(name, "").strip()
    everything = bank.questions(course).select_related("topic", "competency").prefetch_related("choices").order_by("-id")
    found = everything
    for name, field in (("mavzu", "topic"), ("komp", "competency")):
        if get(name) == "yoq":
            found = found.filter(**{f"{field}__isnull": True})
        elif get(name).isdecimal():
            found = found.filter(**{field: int(get(name))})
    if get("daraja") in Difficulty.values:
        found = found.filter(difficulty=get("daraja"))
    if words := get("q").lower().split():       # HTML belgilari emas, o'qiladigan matn bo'yicha
        found = [q for q in found if all(w in excerpt(q.body, 1000).lower() for w in words)]
    page = Paginator(found, PAGE).get_page(request.GET.get("sahifa"))
    query = request.GET.copy()
    query.pop("sahifa", None)
    quizzes = list(course.quizzes.all())
    return render(request, "assessments/bank.html", {
        "course": course, "owner": course.can_own(request.user), "page": page, "query": query.urlencode(), "f": {name: get(name) for name in ("q", "mavzu", "komp", "daraja")},
        "filtered": any(get(name) for name in ("q", "mavzu", "komp", "daraja")), "total": everything.count(),
        "topics": course_topics(course), "competencies": course.competencies.all(), "levels": word_choices(Difficulty.choices),
        "quizzes": quizzes, "target": next((q for q in quizzes if str(q.pk) == get("test")), None),
    })


@teacher_required
def bank_question_create(request, slug):
    return _question_view(request, _course(request, slug))


@teacher_required
@require_POST
def bank_action(request, slug):
    """Belgilangan savollar bilan birdan: testga nusxalash, mavzu va qiyinligini belgilash, o'chirish."""
    course = _course(request, slug)
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = reverse("assessments:bank", args=[course.slug])
    ids = [int(x) for x in request.POST.getlist("pick") if x.isdecimal()]
    found = bank.questions(course).filter(pk__in=ids)
    action = request.POST.get("amal")
    if not found:
        messages.error(request, get_text("quiz_msg.kamida_bitta_savolni_belgilang"))
    elif action == "test":
        quiz = course.quizzes.filter(pk=request.POST.get("test") if request.POST.get("test", "").isdecimal() else 0).first()
        if not quiz:
            messages.error(request, tr("Qaysi testga qo'shishni tanlang."))
            return redirect(back)
        added, skipped = bank.copy(found.prefetch_related("choices").order_by("order", "id"), quiz=quiz)
        messages.success(request, tr("«{test}» testiga qo'shildi: {soni}. Testda bori: {bor}.", test=quiz.title, soni=added, bor=skipped))
        return redirect(quiz)
    elif action == "belgi":
        changes = {}
        topic, level = request.POST.get("mavzu", ""), request.POST.get("daraja", "")
        if topic == "yoq" or topic.isdecimal() and course_topics(course).filter(pk=topic).exists():
            changes["topic"] = None if topic == "yoq" else int(topic)
        if level in Difficulty.values:
            changes["difficulty"] = level
        if changes:
            messages.success(request, tr("O'zgartirilgan savollar: {soni}.", soni=found.update(**changes)))
        else:
            messages.error(request, tr("Mavzu yoki qiyinlikni tanlang."))
    elif action == "ochir":
        messages.info(request, tr("Bankdan o'chirilgan savollar: {soni}.", soni=bank.remove(found)))
    return redirect(back)


# ------------------------------------------------------------------ Test sahifasidan
@teacher_required
@require_POST
def quiz_to_bank(request, pk):
    """Testning o'z savollarini bankka nusxalaydi (test o'zgarmaydi)."""
    quiz = _quiz(request, pk)
    added, skipped = bank.copy(quiz.questions.prefetch_related("choices"), bank=quiz.course, topic_id=quiz.topic_id)
    messages.success(request, tr("Bankka nusxalandi: {soni}. Bankda bori: {bor}.", soni=added, bor=skipped))
    return redirect(quiz)


@teacher_required
@require_POST
def draw_add(request, pk):
    quiz = _quiz(request, pk)
    form = DrawForm(request.POST, course=quiz.course, quiz=quiz)
    if form.is_valid():
        rule = form.save(commit=False)
        rule.quiz = quiz
        rule.save()
        messages.success(request, tr("Tasodifiy savollar qo'shildi."))
    else:
        messages.error(request, tr("Savollar soni 1 dan 100 gacha bo'lsin."))
    return redirect(f"{quiz.get_absolute_url()}#bankdan")


@teacher_required
@require_POST
def draw_delete(request, pk):
    rule = get_object_or_404(QuizDraw.objects.select_related("quiz__course"), pk=pk)
    _manage_course(request, rule.quiz.course)
    rule.delete()
    return redirect(f"{rule.quiz.get_absolute_url()}#bankdan")
