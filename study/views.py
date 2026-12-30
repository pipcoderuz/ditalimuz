"""Talabaning o'zi uchun sahifalar: darslar ichidan qidirish va shaxsiy eslatmalar."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.permissions import student_required
from courses.access import CourseState
from courses.models import Enrollment, Topic
from design.texts import get_text

from .models import LessonNote
from .search import MAX_QUERY, SHOWN, fold, highlight, is_open, my_states, query_words, search


@student_required
def search_page(request):
    q, slug = request.GET.get("q", "").strip()[:MAX_QUERY], request.GET.get("kurs", "")
    courses = [e.course for e in Enrollment.objects.current().filter(student=request.user, course__is_published=True)
               .select_related("course").order_by("course__title")]
    slug = slug if slug in {c.slug for c in courses} else ""
    groups, total = search(request.user, q, slug)
    return render(request, "study/search.html", {"q": q, "slug": slug, "courses": courses, "groups": groups, "total": total, "more": total > SHOWN, "shown": SHOWN})


@student_required
def notes(request):
    """Hamma eslatmalar kurslar bo'yicha. Kursdan chiqarilgan yoki mavzusi yopilgan bo'lsa ham o'z yozgani ko'rinadi, faqat darsga havola bo'lmaydi."""
    q = request.GET.get("q", "").strip()[:MAX_QUERY]
    words = query_words(q)
    rows = LessonNote.objects.filter(student=request.user, topic__in=Topic.objects.all()).select_related("topic__module__course").order_by(
        "topic__module__course__title", "topic__module__course", "topic__module__order", "topic__module", "topic__order", "topic")
    count, groups = len(rows), []
    states = {s.course.pk: s for s in my_states(request.user)} if count else {}
    for note in rows:
        topic, course = note.topic, note.topic.module.course
        if not all(w in fold(f"{topic.title} {course.title} {note.text}") for w in words):
            continue
        state = states.get(course.pk)
        note.url = f"{topic.get_absolute_url()}#eslatma" if state and is_open(state, topic) else ""
        note.html = highlight(note.text, words)
        if not groups or groups[-1]["course"] != course:
            groups.append({"course": course, "notes": []})
        groups[-1]["notes"].append(note)
    return render(request, "study/notes.html", {"groups": groups, "q": q, "count": count})


def _can_write(user, topic):
    course = topic.module.course
    state = CourseState(user, course)
    return course.is_published and state.enrolled and bool(state.topic_access(topic))


@student_required
@require_POST
def note_save(request, pk):
    """Bo'sh matn eslatmani o'chiradi. Dars sahifasidagi skript javobni JSON ko'rinishida oladi."""
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    text = request.POST.get("text", "").replace("\r\n", "\n").strip()
    quiet = request.headers.get("X-Requested-With") == "fetch"
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = f"{topic.get_absolute_url()}#eslatma"
    if not text:                                        # o'z yozganini darsi yopilgandan keyin ham o'chira oladi
        LessonNote.objects.filter(student=request.user, topic=topic).delete()
        done = get_text("note.deleted")
    elif not _can_write(request.user, topic):
        raise PermissionDenied
    elif len(text) > LessonNote.MAX_LENGTH:
        error = get_text("note.too_long", n=LessonNote.MAX_LENGTH)
        if quiet:
            return JsonResponse({"error": error}, status=400)
        messages.warning(request, error)
        return redirect(back)
    else:
        LessonNote.objects.update_or_create(student=request.user, topic=topic, defaults={"text": text})
        done = get_text("note.saved", vaqt=f"{timezone.localtime():%H:%M}")
    if quiet:
        return JsonResponse({"text": done})
    messages.success(request, done)
    return redirect(back)
