"""Orqada qolayotgan talabalar: kim to'xtab qolgan va kim testdan qayta-qayta o'ta olmayapti.

Sahifa (/orqada-qolganlar/) ham, haftalik xulosa (telegram/schedule.py) ham shu ro'yxatni oladi.
Tekshirilishini kutayotgan talaba to'xtab qolgan hisoblanmaydi: navbat o'qituvchida.
"""
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count, Max, Q
from django.utils import timezone

from assessments.models import Attempt, Quiz
from assessments.sessions import close_expired
from courses.access import visible_enrollments
from courses.models import Course, Enrollment
from design.texts import get_text

from .course_stats import IDLE_DAYS, student_rows

FAILED_TIMES = 2


def failing_quizzes(course):
    """{talaba_id: [(test, urinishlar soni, eng yaxshi ball)]} — kamida FAILED_TIMES marta topshirib, hali o'tolmaganlar."""
    tries = (Attempt.objects.filter(quiz__course=course).exclude(quiz__kind=Quiz.Kind.PRETEST).order_by().values("student", "quiz")
             .annotate(n=Count("pk"), best=Max("score"), ok=Count("pk", filter=Q(passed=True))).filter(ok=0, n__gte=FAILED_TIMES))
    quizzes, out = {q.pk: q for q in course.quizzes.all()}, defaultdict(list)
    for t in tries:
        out[t["student"]].append((quizzes[t["quiz"]], t["n"], t["best"] or 0))
    return out


def course_behind(course, enrollments, now=None):
    now = now or timezone.now()
    close_expired(quiz__course=course)             # vaqti tugab, yuborilmay qolgan test ham urinish: pastdagi sanoqqa kirsin
    failing, out = failing_quizzes(course), []
    for r in student_rows(course, enrollments=enrollments.filter(student__is_active=True, status=Enrollment.Status.ACTIVE)):
        e, reasons = r["e"], []
        if not e.started_at:
            days = (now - e.enrolled_at).days
            if days >= IDLE_DAYS:
                reasons.append({"kind": "not_started", "days": days})
        elif not r["position"]["waiting"]:
            days = (now - (e.last_activity_at or e.started_at)).days
            if days >= IDLE_DAYS:
                reasons.append({"kind": "idle", "days": days})
        reasons += [{"kind": "quiz", "quiz": quiz, "tries": n, "best": best} for quiz, n, best in failing.get(r["student"].pk, ())]
        if reasons:
            out.append({**r, "reasons": reasons, "days": max((x.get("days", 0) for x in reasons), default=0)})
    return sorted(out, key=lambda r: (-r["days"], r["student"].display_name.lower()))


def behind_groups(user, courses=None):
    """[{"course", "rows"}] — faqat orqada qolgan talabasi bor, ochiq kurslar; talabalar — courses/access.py qoidasi bo'yicha."""
    today = timezone.localdate()
    if courses is None:
        courses = Course.objects.managed_by(user)
    courses = courses.filter(Q(start_date=None) | Q(start_date__lte=today - timedelta(days=IDLE_DAYS)), Q(end_date=None) | Q(end_date__gte=today), is_published=True)
    groups = ({"course": c, "rows": course_behind(c, visible_enrollments(user).filter(course=c))} for c in courses.order_by("title", "pk"))
    return [g for g in groups if g["rows"]]


def count_students(groups):
    return len({r["student"].pk for g in groups for r in g["rows"]})


def reason_text(reason):
    if reason["kind"] == "quiz":
        return get_text("behind.quiz", test=reason["quiz"].title, soni=reason["tries"], n=reason["tries"], ball=f"{reason['best']:g}")
    return get_text(f"behind.{reason['kind']}", kun=reason["days"], n=reason["days"])
