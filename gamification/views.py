from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import teacher_required
from courses.manage import get_managed
from courses.models import Course, Enrollment, Topic
from design.texts import get_text

from . import services
from .forms import AchievementForm
from .models import Achievement


@login_required
def leaderboard(request, slug):
    course = get_object_or_404(Course, slug=slug)
    if not (course.can_manage(request.user) or Enrollment.objects.current().filter(course=course, student=request.user).exists()):
        raise PermissionDenied
    return render(request, "gamification/leaderboard.html", {"course": course, "rows": services.leaderboard(course), "topics_total": Topic.objects.live().filter(module__course=course).count(), "badges_on": services.enabled(course)})


# ------------------------------------------------------------------ Kurs yutuqlarini sozlash
def _course(request, slug):
    return get_managed(request, get_object_or_404(Course, slug=slug))


def _achievement(request, pk):
    item = get_object_or_404(Achievement.objects.select_related("course"), pk=pk)
    get_managed(request, item.course)
    return item


def _given(request, text, n):
    """Saqlandi xabari; shartni oldin bajargan talabalar bo'lsa, ularga berilgani ham aytiladi."""
    messages.success(request, text + (" " + get_text("ach.darhol_berildi", n=n) if n else ""))


@teacher_required
def achievements(request, slug):
    course = _course(request, slug)
    items = course.achievements.select_related("quiz", "assignment", "topic").annotate(n=Count("holders"))
    return render(request, "gamification/achievements.html", {
        "course": course, "course_title": course.title, "tab": "achievements", "owner": course.can_own(request.user), "items": items, "enabled": services.enabled(course),
        "missing": services.missing_standard(course),
    })


@teacher_required
@require_POST
def achievements_switch(request, slug):
    course = _course(request, slug)
    on = request.POST.get("holat") == "yoqilgan"
    services.set_enabled(course, on)
    messages.success(request, get_text("ach.yoqildi") if on else get_text("ach.ochirildi"))
    return redirect("gamification:achievements", slug=course.slug)


@teacher_required
@require_POST
def achievements_standard(request, slug):
    course = _course(request, slug)
    services.add_standard(course)
    _given(request, get_text("ach.toplam_qoshildi"), services.check_course(course))
    return redirect("gamification:achievements", slug=course.slug)


def _form_page(request, item):
    course, new = item.course, item.pk is None
    broken = item.broken
    form = AchievementForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        form.save()
        _given(request, get_text("ach.saqlandi"), services.check_course(course))
        return redirect("gamification:achievements", slug=course.slug)
    return render(request, "gamification/achievement_form.html", {"course": course, "course_title": course.title, "tab": "achievements", "owner": course.can_own(request.user), "form": form, "new": new, "broken": broken})


@teacher_required
def achievement_create(request, slug):
    return _form_page(request, Achievement(course=_course(request, slug), value=90))


@teacher_required
def achievement_edit(request, pk):
    return _form_page(request, _achievement(request, pk))


@teacher_required
@require_POST
def achievement_delete(request, pk):
    item = _achievement(request, pk)
    item.delete()
    messages.success(request, get_text("ach.olib_tashlandi"))
    return redirect("gamification:achievements", slug=item.course.slug)
