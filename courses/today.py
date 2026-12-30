"""Talabaning bosh sahifasidagi «Bugungi ishlar»: hamma kurslar bo'yicha muddati yaqin, qayta topshiriladigan ishlar va yangi baholar.

Muddati bor ish SOON kun qolganda (yoki muddati o'tganda) chiqadi: kurs tugash sanasidan olingan uzoq muddatlar ro'yxatni to'ldirib yubormasin.
Hali ochilmagan (qulflangan), tekshirilayotgan va o'tilgan ishlar kirmaydi.
"""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.richtext import excerpt
from assessments.models import Attempt, OpenAnswer, QuizSession, Submission, extended_dues, extra_attempts
from design.texts import get_text

from .access import CourseState
from .services import next_step

SOON = 7            # kun
GRADES = 7          # kun: baho shuncha vaqt «yangi» hisoblanadi
SHOWN = 6           # shundan ko'pi «Yana ko'rsatish» ostida


def _lesson_url(kind, item):
    """Mavzu ichidagi ish dars sahifasining o'zida ochiladi — bitta bosish kam."""
    return f"{item.topic.get_absolute_url()}#topshiriq-{kind}-{item.pk}" if item.topic_id else item.get_absolute_url()


def _row(kind, item, course, work=None, score=None, due=None):
    return {"kind": kind, "icon": {"quiz": "📝", "assignment": "💻", "question": "❓"}[kind], "course": course, "due": due,
            "title": item.title if kind != "question" else excerpt(item.text, 12), "url": _lesson_url(kind, item),
            "score": score, "max": item.max_score, "work": work, "redo": work is not None, "at": getattr(work, "graded_at", None)}


def due_text(due, today):
    """(yozuv, rang): «Muddati o'tgan», «Bugun oxirgi kun», «3 kun qoldi»."""
    days = (timezone.localtime(due).date() - today).days
    if due < timezone.now():
        return get_text("today.late"), "red"
    if days == 0:
        return get_text("today.last_day"), "red"
    return (get_text("today.tomorrow"), "amber") if days == 1 else (get_text("today.days_left", soni=days, n=days), "gray")


def open_work(state):
    """Bitta kurs: (qilinadigan ishlar, yangi baholar)."""
    user, course = state.user, state.course
    recent = timezone.now() - timedelta(days=GRADES)
    todo, grades = [], []

    extended, extra = extended_dues(student=user, assignment__course=course), extra_attempts(student=user, quiz__course=course)
    latest = {}
    for sub in Submission.objects.filter(student=user, assignment__course=course).order_by("submitted_at", "id"):
        latest[sub.assignment_id] = sub
    for a in course.assignments.select_related("course", "module", "topic__module"):
        sub = latest.get(a.pk)
        graded = sub is not None and sub.status == Submission.Status.GRADED
        a.course = course
        if a.pk not in state.passed_assignments and state.can_act and (sub is None or graded) and state.assignment_access(a):
            due = a.due_at(user, extended)
            if graded or (due and due < timezone.now() + timedelta(days=SOON)):
                todo.append(_row("assignment", a, course, sub, sub.total_score if sub else None, due))
                continue
        if graded and sub.graded_at and sub.graded_at > recent:
            grades.append(_row("assignment", a, course, sub, sub.total_score))

    for answer in OpenAnswer.objects.filter(student=user, question__course=course, status=OpenAnswer.Status.GRADED).select_related("question__topic"):
        q = answer.question
        if not answer.passed and state.can_act and state.open_question_access(q):
            todo.append(_row("question", q, course, answer, answer.score))
        elif answer.graded_at and answer.graded_at > recent:
            grades.append(_row("question", q, course, answer, answer.score))

    if state.can_act:
        started = {}                    # boshlangan, lekin yuborilmagan test: javoblari saqlangan, to'g'ri o'sha joydan davom etadi
        for s in QuizSession.objects.filter(student=user, quiz__course=course).select_related("quiz__module", "quiz__topic__module"):
            if state.quiz_access(s.quiz):
                started[s.quiz_id] = s
                todo.append({**_row("quiz", s.quiz, course), "resume": True, "url": reverse("assessments:quiz_take", args=[s.quiz_id])})
        tried = {}
        for at in Attempt.objects.filter(student=user, quiz__course=course).exclude(quiz__kind="pretest").order_by("submitted_at"):
            tried.setdefault(at.quiz_id, []).append(at)
        for quiz in course.quizzes.filter(pk__in=tried.keys() - state.passed_quizzes - started.keys()).select_related("module", "topic__module"):
            attempts = tried[quiz.pk]
            if (not quiz.max_attempts or len(attempts) < quiz.attempts_allowed(user, extra)) and state.quiz_access(quiz):
                todo.append(_row("quiz", quiz, course, attempts[-1], max(a.score for a in attempts)))
    return todo, grades


def for_student(user, enrollments):
    """Bosh sahifa uchun. Har enrollment ga keyingi qadami ham yoziladi: e.next."""
    todo, grades, today = [], [], timezone.localdate()
    for e in enrollments:
        e.next = None
        if not e.course.is_published:
            continue
        state = CourseState(user, e.course)
        e.next = None if state.read_only else next_step(state)
        rows, fresh = open_work(state)
        todo += rows
        grades += fresh
    for row in todo:
        row["when"], row["color"] = due_text(row["due"], today) if row["due"] else ("", "")
    far = timezone.now() + timedelta(days=3650)
    todo.sort(key=lambda r: (not r.get("resume"), r["due"] or far, r["title"]))
    grades.sort(key=lambda r: r["at"], reverse=True)
    return {"todo": todo[:SHOWN], "more": todo[SHOWN:], "grades": grades[:SHOWN], "count": len(todo),
            "next": next((e for e in enrollments if e.next), None)}
