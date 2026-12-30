"""O'qituvchi sahifalari: topshiriqni avtomatik tekshirish testlari, qayta tekshirish va taklif qilingan bahoni tasdiqlash."""
import io

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.permissions import student_required, teacher_required
from courses.access import CourseState, can_grade, only_visible
from courses.services import grading_url
from design.texts import get_text, tr, word

from . import answers, autocheck, trials
from .forms import AnswerForm, CodeCheckForm, CodeTestFormSet, SubmissionForm
from .github import fetch_snapshot
from .models import Assignment, CodeCheck, CodeRun, CodeTrial, Submission


def _assignment(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related("course"), pk=pk)
    if not assignment.course.can_manage(request.user):
        raise PermissionDenied
    return assignment


def _submission(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("assignment__course", "student"), pk=pk)
    if not can_grade(request.user, sub.assignment.course, sub.student):
        raise PermissionDenied
    return sub


def _back(request, sub):
    """Tugma baholash bo'limida bosilgan bo'lsa, o'sha yerga qaytadi."""
    if request.POST.get("desk"):
        return redirect(grading_url(sub.assignment.course, f"assignment-{sub.assignment_id}", sub.student_id))
    return redirect(sub)


@teacher_required
def code_check_edit(request, pk):
    assignment = _assignment(request, pk)
    check = CodeCheck.objects.filter(assignment=assignment).first()
    form = CodeCheckForm(request.POST or None, instance=check or CodeCheck(assignment=assignment))
    formset = CodeTestFormSet(request.POST or None, instance=check or CodeCheck(assignment=assignment), prefix="tests")
    formset.language = request.POST.get("language", "")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            formset.instance = form.save()
            formset.save()
        messages.success(request, tr("Avtomatik tekshirish saqlandi. Yangi ishlar shu testlar bilan tekshiriladi."))
        return redirect("assessments:code_check_edit", pk=assignment.pk)
    return render(request, "assessments/code_check_form.html", {
        "form": form, "formset": formset, "assignment": assignment, "course": assignment.course, "saved": check is not None,
        "runner": autocheck.runner_state(check.language if check else ""), "has_work": assignment.submissions.exists(),
    })


@teacher_required
@require_POST
def code_check_all(request, pk):
    assignment = _assignment(request, pk)
    count = autocheck.enqueue_all(only_visible(assignment.submissions, request.user, "assignment__course"))
    messages.success(request, tr("Qayta tekshirishga yuborildi: {soni} ta ish.", soni=count))
    return redirect(assignment)


@teacher_required
@require_POST
def code_check_again(request, pk):
    sub = _submission(request, pk)
    if autocheck.enqueue(sub, now=True):
        messages.success(request, tr("Ish qayta tekshirishga yuborildi."))
    else:
        messages.warning(request, tr("Bu topshiriqda avtomatik tekshirish yoqilmagan."))
    return _back(request, sub)


@teacher_required
@require_POST
def code_grade_accept(request, pk):
    """Tizim taklif qilgan bahoni tasdiqlash. O'qituvchi ko'rgan foiz yuboriladi: orada yangi natija chiqqan bo'lsa baho qo'yilmaydi."""
    sub = _submission(request, pk)
    run = CodeRun.objects.filter(submission=sub, status=CodeRun.Status.DONE).first()
    if run is None or sub.status != Submission.Status.SUBMITTED or request.POST.get("score") != str(autocheck.suggested_score(sub, run.percent)):
        messages.error(request, tr("Natija o'zgargan, sahifani qayta ko'ring."))
    else:
        autocheck.apply_grade(sub, request.user, run.percent)
        messages.success(request, tr("Baho tasdiqlandi."))
    return _back(request, sub)


# ------------------------------------------------------------------ Talaba: topshirishdan oldin sinab ko'rish
@never_cache
@student_required
def code_try(request, pk):
    """POST — formadagi kodni ochiq misollarda ishga tushirish, GET — oxirgi sinov holati. Ikkalasi ham HTML bo'lagi qaytaradi."""
    assignment = get_object_or_404(Assignment.objects.select_related("course", "module__course", "topic__module__course"), pk=pk)
    state, refuse = CourseState(request.user, assignment.course), lambda text: JsonResponse({"error": str(text)}, status=400)
    if not assignment.course.is_published:
        raise PermissionDenied
    acc = state.assignment_access(assignment)
    if not acc or not state.can_act:
        return refuse(acc.reason or get_text("course_msg.kurs_yakunlangan_faqat_korish_rejimi"))
    if request.method == "GET":
        trial = CodeTrial.objects.filter(assignment=assignment, student=request.user).first()
        if trial is None:
            raise Http404
        return render(request, "assessments/_code_trial.html", trials.context(trial))
    if not trials.examples(assignment):
        return refuse(get_text("work.sinov_ishlamadi"))
    if trials.busy(request.user):
        return refuse(get_text("work.sinov_band"))

    if assignment.topic_id:
        remove = {int(n) for n in request.POST.getlist("remove") if n.isdecimal()}
        kept = answers.kept_files("assignment", answers.current("assignment", assignment, request.user), remove)
        form = AnswerForm(request.POST, request.FILES, kept=len(kept))
        given = lambda d: {"html": d["text"], "files": d["files"], "remove": remove}
    else:
        form = SubmissionForm(request.POST, request.FILES)
        given = lambda d: {"archive": d["zip_file"]}
    if not form.is_valid():
        return refuse(" ".join(word(e) for errors in form.errors.values() for e in errors))
    if not assignment.topic_id and form.cleaned_data["method"] == Submission.Method.GITHUB:
        data, _ = fetch_snapshot(form.cleaned_data["github_url"])
        if not data:
            return refuse(get_text("work.sinov_ishlamadi"))
        given = lambda d: {"archive": io.BytesIO(data), "strip_root": True}
    items, joined = trials.sources(assignment, request.user, **given(form.cleaned_data))
    try:
        trial = trials.start(assignment, request.user, items, joined)
    except trials.Busy:
        return refuse(get_text("work.sinov_band"))
    if trial is None:
        return refuse(get_text("work.sinov_kod_yoq"))
    return render(request, "assessments/_code_trial.html", trials.context(trial))
