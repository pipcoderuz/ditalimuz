from django.db.models import Avg, Count, Q

from assessments.models import Attempt, AttemptAnswer, OpenAnswer, Question, Quiz, Submission
from assessments.practice import mistakes, summary
from courses.models import Course, Enrollment, Topic, TopicProgress
from courses.points import course_points, item_scores

from .course_stats import (
    NO_GENDER, competency_names, difference, growth_by_student, score_sheet, student_rows,
)


def competency_growth(student, course, growth=None):
    """Kirish testi va kursdagi natijalar bo'yicha o'sish: umumiy va har kompetensiya bo'yicha. growth — tayyor hisob (bo'lsa)."""
    if growth is None:
        scores = item_scores(course, student).get(student.pk, {})
        growth = growth_by_student(course, {student.pk: scores}, student)[student.pk]
    practice = summary(mistakes(student, course))
    rows = []
    for comp_id, name in competency_names(course).items():
        if comp_id in growth["comps"]:
            pre, final = growth["comps"][comp_id]
            rows.append({"name": name, "pre": pre, "final": final, "delta": difference(pre, final), "practice": practice["comps"].get(comp_id)})
    return {"rows": rows, "practice": practice, "pre_attempt": growth["attempt"], "overall_pre": growth["pre"], "overall_final": growth["now"], "overall_delta": growth["delta"]}


def dropoff(course, enrollments=None):
    """O'qituvchi uchun: qaysi mavzu/testda talabalar eng ko'p yiqilayotgani. enrollments — hisobga kiradigan talabalar (bo'lmasa kursdagi hamma)."""
    if enrollments is None:
        enrollments = Enrollment.objects.current().filter(course=course)
    total, who = enrollments.count(), {"student__in": enrollments.values("student")}
    done = {r["topic"]: r["n"] for r in TopicProgress.objects.filter(topic__module__course=course, **who).values("topic").annotate(n=Count("student", distinct=True))}
    funnel = [
        {"topic": t, "done": done.get(t.id, 0), "percent": round(done.get(t.id, 0) / total * 100) if total else 0}
        for t in Topic.objects.live().filter(module__course=course).select_related("module").order_by("module__order", "module_id", "order", "id")
    ]

    quizzes = []
    for quiz in course.quizzes.select_related("module"):
        attempts = Attempt.objects.filter(quiz=quiz, **who)
        tried = attempts.values("student").distinct().count()
        passed = attempts.filter(passed=True).values("student").distinct().count()
        failed = tried - passed
        quizzes.append({"quiz": quiz, "tried": tried, "passed": passed, "failed": failed,
                        "fail_rate": round(failed / tried * 100) if tried else 0})

    hardest = (
        AttemptAnswer.objects.filter(attempt__quiz__course=course, attempt__quiz__trash__isnull=True, attempt__student__in=who["student__in"])
        .values("question", "attempt__quiz")
        .annotate(total=Count("id"), wrong=Count("id", filter=Q(is_correct=False)))
    )
    hardest = sorted(
        ({**r, "wrong_rate": round(r["wrong"] / r["total"] * 100)} for r in hardest if r["total"]),
        key=lambda r: (-r["wrong_rate"], -r["total"]),
    )[:10]
    texts, tests = Question.objects.in_bulk([r["question"] for r in hardest]), {q["quiz"].pk: q["quiz"].title for q in quizzes}
    for r in hardest:
        r.update(text=texts[r["question"]].text, quiz=tests.get(r["attempt__quiz"], ""))

    assignments = []
    for a in course.assignments.select_related("module"):
        subs = Submission.objects.filter(assignment=a, **who)
        students = subs.values("student").distinct().count()
        passed = subs.filter(passed=True).values("student").distinct().count()
        graded = subs.filter(status=Submission.Status.GRADED)
        avg = graded.aggregate(avg=Avg("percent"))["avg"]
        assignments.append({"assignment": a, "students": students, "passed": passed,
                            "pending": subs.filter(status=Submission.Status.SUBMITTED).count(),
                            "avg": round(avg, 1) if avg is not None else None})
    open_qs = []
    for oq in course.open_questions.select_related("topic"):
        answers = OpenAnswer.objects.filter(question=oq, **who)
        graded = answers.filter(status="graded")
        avg = graded.aggregate(avg=Avg("score"))["avg"]
        open_qs.append({"q": oq, "answered": answers.count(), "passed": answers.filter(passed=True).count(),
                        "pending": answers.filter(status="submitted").count(), "avg": round(avg, 1) if avg is not None else None})
    return {"total": total, "funnel": funnel, "quizzes": quizzes, "hardest": hardest, "assignments": assignments, "open_questions": open_qs}


def reviews(enrollments):
    """Kursni yakunlaganlarning fikrlari: o'rtacha baho, taqsimoti va ro'yxati (faqat berilgan yozilishlar bo'yicha)."""
    from courses.models import CourseReview, Enrollment

    rows = CourseReview.objects.filter(enrollment__in=enrollments).select_related("enrollment__student")
    counts = dict(rows.order_by().values_list("rating").annotate(Count("id")))
    n = sum(counts.values())
    return {
        "rows": rows, "count": n, "average": round(sum(stars * c for stars, c in counts.items()) / n, 1) if n else None,
        "finished": enrollments.filter(status=Enrollment.Status.COMPLETED).count(),
        "spread": [{"stars": stars, "count": counts.get(stars, 0), "percent": round(counts.get(stars, 0) / n * 100) if n else 0} for stars in range(5, 0, -1)],
    }


# ====================================================================== UMUMIY STATISTIKA
def _scope_courses(user):
    if user.is_platform_admin:
        return Course.objects.all()
    if user.is_teacher:
        return Course.objects.managed_by(user)
    return Course.objects.filter(enrollments__in=Enrollment.objects.current().filter(student=user))


def _enrollment_rows(enrollments):
    """Har bir yozilish uchun: progress %, kurs bali, davomiylik."""
    from django.utils import timezone

    enrollments = list(enrollments)
    course_ids = {e.course_id for e in enrollments}
    totals = {r["module__course"]: r["n"] for r in Topic.objects.live().filter(module__course__in=course_ids).values("module__course").annotate(n=Count("id"))}
    done = {(r["student"], r["topic__module__course"]): r["n"]
            for r in TopicProgress.objects.filter(topic__module__course__in=course_ids).values("student", "topic__module__course").annotate(n=Count("id"))}
    points = {c.pk: course_points(c) for c in Course.objects.filter(pk__in=course_ids)}
    now = timezone.now()
    rows = []
    for e in enrollments:
        total = totals.get(e.course_id, 0)
        d = done.get((e.student_id, e.course_id), 0)
        end = e.completed_at or now
        rows.append({
            "e": e, "progress": round(d / total * 100) if total else 0,
            "score": points[e.course_id].get(e.student_id),
            "days": (end - e.started_at).days if e.started_at else None,
            "idle_days": (now - e.last_activity_at).days if e.last_activity_at else None,
            "state": "completed" if e.status == "completed" else ("not_started" if not e.started_at else "learning"),
        })
    return rows


def overview(user, course_id=None, date_from=None, date_to=None, state=None, gender=None):
    """Umumiy statistika. Admin — butun platforma; o'qituvchi — o'z kurslari; talaba — shaxsiy.
    date_from/date_to — talaba kursni BOSHLAGAN sana oralig'i (started_at) bo'yicha filtr."""
    from datetime import timedelta

    from django.db.models.functions import TruncMonth
    from django.utils import timezone

    from accounts.models import User
    from courses.models import Certificate, CourseReview, Enrollment

    courses = _scope_courses(user).distinct()
    if course_id:
        courses = courses.filter(pk=course_id)
    from courses.access import visible_enrollments

    seen = Enrollment.objects.current().filter(student=user) if user.is_student else visible_enrollments(user)
    seen = seen.filter(course__in=courses)
    enr = seen.select_related("student", "course")
    if user.is_student:
        enr = enr.filter(student=user)
    if gender == NO_GENDER or gender in User.Gender.values:
        enr = enr.filter(student__gender="" if gender == NO_GENDER else gender)
    if date_from:
        enr = enr.filter(started_at__date__gte=date_from)
    if date_to:
        enr = enr.filter(started_at__date__lte=date_to)
    rows = _enrollment_rows(enr.order_by("-started_at", "-enrolled_at"))
    if state in ("completed", "learning", "not_started"):
        rows = [r for r in rows if r["state"] == state]

    now = timezone.now()
    n = len(rows)
    completed = [r for r in rows if r["state"] == "completed"]
    started = [r for r in rows if r["e"].started_at]
    durations = [r["days"] for r in completed if r["days"] is not None]
    scores = [r["score"] for r in rows if r["score"] is not None]
    totals = {
        "enrollments": n, "students": len({r["e"].student_id for r in rows}), "started": len(started),
        "completed": len(completed), "completion_rate": round(len(completed) / n * 100) if n else 0,
        "avg_progress": round(sum(r["progress"] for r in rows) / n) if n else 0,
        "avg_days_to_finish": round(sum(durations) / len(durations), 1) if durations else None,
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "active_7d": sum(1 for r in rows if r["e"].last_activity_at and r["e"].last_activity_at >= now - timedelta(days=7)),
        "courses": courses.count(),
    }
    ids = [r["e"].id for r in rows]
    totals["certificates"] = Certificate.objects.filter(enrollment_id__in=ids).count()
    totals["submissions"] = Submission.objects.filter(assignment__course__in=courses).count() if not user.is_student else Submission.objects.filter(student=user).count()
    totals["attempts"] = Attempt.objects.filter(quiz__course__in=courses).count() if not user.is_student else Attempt.objects.filter(student=user).count()

    ratings = {cid: (round(avg, 1), n) for cid, avg, n in CourseReview.objects.filter(enrollment__in=[r["e"].id for r in rows]).order_by()
               .values_list("enrollment__course").annotate(Avg("rating"), Count("id"))}
    per_course = []
    for c in courses.select_related("teacher"):
        cr = [r for r in rows if r["e"].course_id == c.id]
        done_c = [r for r in cr if r["state"] == "completed"]
        dur = [r["days"] for r in done_c if r["days"] is not None]
        per_course.append({
            "course": c, "enrolled": len(cr), "started": sum(1 for r in cr if r["e"].started_at), "completed": len(done_c),
            "rate": round(len(done_c) / len(cr) * 100) if cr else 0,
            "avg_progress": round(sum(r["progress"] for r in cr) / len(cr)) if cr else 0,
            "avg_days": round(sum(dur) / len(dur), 1) if dur else None,
            "rating": ratings.get(c.id),
        })
    per_course.sort(key=lambda r: -r["enrolled"])

    def monthly(qs, field):
        since = now - timedelta(days=365)
        data = {r["m"].strftime("%Y-%m"): r["n"] for r in qs.filter(**{f"{field}__gte": since}).annotate(m=TruncMonth(field)).values("m").annotate(n=Count("id"))}
        months, y, m = [], now.year, now.month
        for _ in range(12):
            months.append(f"{y}-{m:02d}")
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        months.reverse()
        return months, [data.get(k, 0) for k in months]

    months, enrolled_series = monthly(seen, "enrolled_at")
    _, started_series = monthly(seen.filter(started_at__isnull=False), "started_at")
    _, completed_series = monthly(seen.filter(completed_at__isnull=False), "completed_at")
    series = {"months": months, "enrolled": enrolled_series, "started": started_series, "completed": completed_series}
    if user.is_platform_admin:
        _, reg = monthly(User.objects.all(), "date_joined")
        series["registered"] = reg
    users_by_role = {}
    if user.is_platform_admin:
        users_by_role = {r["role"]: r["n"] for r in User.objects.values("role").annotate(n=Count("id"))}
    return {"totals": totals, "per_course": per_course, "rows": rows, "series": series, "courses": list(_scope_courses(user).distinct()),
            "users_by_role": users_by_role}


def student_stats(student, course):
    """Bitta talabaning kurs bo'yicha hamma ko'rsatkichi bir joyda: qayerda, qancha o'qigan, ballari, o'sishi, yutuqlari va sanalari."""
    from django.utils import timezone

    from courses.models import Certificate, Enrollment
    from gamification.models import BADGE_LINKS, UserBadge

    row = next(iter(student_rows(course, student)), None)
    if not row:
        return None
    enrollment = row["e"]
    end = enrollment.completed_at or timezone.now()
    row["days"] = (end - enrollment.started_at).days if enrollment.started_at else None
    others = _enrollment_rows(Enrollment.objects.current().filter(course=course).exclude(pk=enrollment.pk))
    return {
        "enrollment": enrollment, "row": row, "sheet": score_sheet(course, row), "growth": competency_growth(student, course, row["growth"]),
        "has_pretest": course.pretest is not None,
        "days_to_start": (enrollment.started_at - enrollment.enrolled_at).days if enrollment.started_at else None,
        "course_avg_progress": round(sum(r["progress"] for r in others) / len(others)) if others else None,
        "certificate": Certificate.objects.filter(enrollment=enrollment).first(),
        "badges": UserBadge.objects.filter(user=student, course=course).select_related(*BADGE_LINKS),
    }
