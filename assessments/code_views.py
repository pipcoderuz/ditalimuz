"""O'qituvchi sahifalari: topshiriqni avtomatik tekshirish testlari, qayta tekshirish va taklif qilingan bahoni tasdiqlash."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import teacher_required
from courses.access import can_grade, only_visible
from courses.services import grading_url
from design.texts import tr

from . import autocheck
from .forms import CodeCheckForm, CodeTestFormSet
from .models import Assignment, CodeCheck, CodeRun, Submission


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
