"""Xatolar ustida mashq sahifasi (talaba). Qoidalar: assessments/practice.py."""
import random

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import student_required
from courses.access import CourseState
from courses.models import Course
from courses.services import touch
from design.texts import get_text

from . import display
from . import practice as rules
from .grading import clean_choices, is_right
from .models import PracticeAnswer


def _state(request, slug):
    course = get_object_or_404(Course, slug=slug)
    return course, CourseState(request.user, course)


@student_required
def practice(request, slug):
    """?k=<kompetensiya id>|0 — faqat shu kompetensiya savollari (0 — kompetensiyasiz)."""
    course, state = _state(request, slug)
    if not state.enrolled:
        messages.warning(request, state._base().reason)
        return redirect(course)
    rows = rules.mistakes(request.user, course)
    summary, chosen = rules.summary(rows), request.GET.get("k", "")
    left = [r["question"] for r in rows if not r["fixed"] and (not chosen or str(r["question"].competency_id or 0) == chosen)]
    random.shuffle(left)
    for question in left[:rules.ROUND]:
        mixed = question.kind in (question.Kind.MATCH, question.Kind.ORDER)
        display.prepare(question, display.shuffled(question) if mixed else ())
    return render(request, "assessments/practice.html", {
        "course": course, "state": state, "s": summary, "questions": left[:rules.ROUND], "found": len(left), "chosen": chosen,
        "comps": [{**c, "key": str(pk or 0), "left": c["total"] - c["fixed"]} for pk, c in summary["comps"].items()],
    })


@student_required
@require_POST
def practice_check(request, slug, pk):
    """Bitta javobni tekshiradi va to'g'ri javob bilan izohni qaytaradi. Faqat talabaning o'z xatolari ochiladi."""
    course, state = _state(request, slug)
    question = next((r["question"] for r in rules.mistakes(request.user, course) if r["question"].pk == pk), None) if state.enrolled else None
    if question is None:
        raise Http404
    selected = clean_choices(question, display.from_page(question, request.POST.getlist("choice")))
    if not selected:
        return JsonResponse({"error": get_text("practice.javob_tanlang")}, status=400)
    right = is_right(question, selected)
    PracticeAnswer.objects.create(student=request.user, question=question, selected_ids=selected, is_correct=right)
    touch(request.user, course)
    return render(request, "assessments/_practice_result.html", {"q": question, "right": right, "selected": selected})
