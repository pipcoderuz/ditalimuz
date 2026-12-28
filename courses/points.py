"""Kurs bali: butun kurs 100 ball, u kursdagi test, topshiriq va savollar orasida «Maksimal ball»iga mos bo'linadi.

Masalan, 100 ballik test, 100 ballik topshiriq va 50 ballik savol kursda 40, 40 va 20 ball beradi. Kirish testi hisobga kirmaydi:
u boshlang'ich bilimni o'lchaydi. Taqsimot har safar hisoblanadi, bazada saqlanmaydi — element qo'shilsa, ulushlar o'zi o'zgaradi.
Boshqa qoida kerak bo'lsa (masalan, teng ulush), faqat shares() o'zgaradi.
"""
from collections import defaultdict

from django.db.models import Max

from assessments.models import Attempt, OpenAnswer, Quiz, Submission

COURSE_TOTAL = 100


def _maxima(course):
    out = {f"quiz-{pk}": top for pk, top in course.quizzes.exclude(kind=Quiz.Kind.PRETEST).values_list("pk", "max_score")}
    out |= {f"assignment-{pk}": top for pk, top in course.assignments.values_list("pk", "max_score")}
    out |= {f"question-{pk}": top for pk, top in course.open_questions.values_list("pk", "max_score")}
    return out


def shares(course):
    """{kalit: kurs balidagi ulushi}, yig'indisi 100. Kalit — "quiz-3", "assignment-7", "question-2"."""
    maxima = _maxima(course)
    total = sum(maxima.values())
    return {key: COURSE_TOTAL * top / total for key, top in maxima.items()} if total else {}


def course_points(course, student=None):
    """{talaba_id: kurs bali (0–100)}. Har elementning eng yaxshi bahosi olinadi."""
    share, maxima, points = shares(course), _maxima(course), defaultdict(float)
    who = {"student": student} if student else {}
    rows = [
        ("quiz", Attempt.objects.filter(quiz__course=course, **who).order_by().values_list("student", "quiz").annotate(Max("score"))),
        ("assignment", Submission.objects.filter(assignment__course=course, status=Submission.Status.GRADED, **who).order_by()
         .values_list("student", "assignment").annotate(Max("total_score"))),
        ("question", OpenAnswer.objects.filter(question__course=course, status=OpenAnswer.Status.GRADED, **who).order_by()
         .values_list("student", "question").annotate(Max("score"))),
    ]
    for kind, found in rows:
        for student_id, item_id, best in found:
            key = f"{kind}-{item_id}"
            if share.get(key):
                points[student_id] += share[key] * min((best or 0) / maxima[key], 1)
    return {student_id: round(value, 1) for student_id, value in points.items()}
