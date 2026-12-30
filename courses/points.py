"""Ballar: har bir test, topshiriq va savol 100 balldan baholanadi, sahifalar o'rtachani shu yerdan oladi.

O'rtacha BUTUN ro'yxat bo'yicha: hali baholanmagan (yoki topshirilmagan) element 0 hisoblanadi, shuning uchun talaba ishlagani sari
ball 100 ga qarab o'sadi. Faqat baholanganlari kerak bo'lsa — item_scores() dan o'zingiz hisoblang.

  item_scores(course)    har elementning eng yaxshi bahosi (kirish testisiz)
  topic_points(course)   mavzu bali: mavzudagi elementlar o'rtachasi
  course_points(course)  kurs bali: elementi bor mavzular balining o'rtachasi. Modul testi, modul topshirig'i va yakuniy bosqich
                         alohida baholanadi, kurs baliga kirmaydi.

student berilsa bitta talaba, berilmasa kursdagi hamma talaba qaytadi; bahosi yo'q talaba lug'atda bo'lmaydi (bali 0).
Hammasi har safar hisoblanadi, bazada saqlanmaydi.
"""
from collections import defaultdict

from django.db.models import Max

from assessments.models import MAX_SCORE, Attempt, OpenAnswer, Quiz, Submission


def topic_items(course):
    """{mavzu_id: ["quiz-3", "assignment-7", "question-2"]} — elementi yo'q va talabalarga ochilmagan mavzu kirmaydi."""
    out = defaultdict(list)
    for kind, items in (("quiz", course.quizzes), ("assignment", course.assignments), ("question", course.open_questions)):
        for pk, topic_id in items.live().filter(topic__isnull=False).order_by("pk").values_list("pk", "topic_id"):
            out[topic_id].append(f"{kind}-{pk}")
    return dict(out)


def item_scores(course, student=None):
    """{talaba_id: {"quiz-3": 80.0, "assignment-7": 65.0}} — 100 balldan eng yaxshi baho. Baholanmagan element kirmaydi."""
    who = {"student": student} if student else {}
    found = {
        "quiz": Attempt.objects.filter(quiz__course=course, **who).exclude(quiz__kind=Quiz.Kind.PRETEST).order_by()
        .values_list("student", "quiz", "quiz__max_score").annotate(Max("score")),
        "assignment": Submission.objects.filter(assignment__course=course, status=Submission.Status.GRADED, **who).order_by()
        .values_list("student", "assignment", "assignment__max_score").annotate(Max("total_score")),
        "question": OpenAnswer.objects.filter(question__course=course, status=OpenAnswer.Status.GRADED, **who).order_by()
        .values_list("student", "question", "question__max_score").annotate(Max("score")),
    }
    out = defaultdict(dict)
    for kind, rows in found.items():
        for student_id, pk, top, best in rows:
            out[student_id][f"{kind}-{pk}"] = round(MAX_SCORE * min((best or 0) / top, 1), 1) if top else 0.0
    return dict(out)


def _topic_averages(items, scores):
    return {topic_id: sum(scores.get(key, 0) for key in keys) / len(keys) for topic_id, keys in items.items()}


def topic_points(course, student=None):
    """{talaba_id: {mavzu_id: o'rtacha ball (0–100)}} — elementi bor hamma mavzu bilan."""
    items = topic_items(course)
    return {sid: {tid: round(v, 1) for tid, v in _topic_averages(items, scores).items()} for sid, scores in item_scores(course, student).items()}


def course_points(course, student=None):
    """{talaba_id: mavzular bo'yicha o'rtacha ball (0–100)}."""
    items = topic_items(course)
    if not items:
        return {}
    return {sid: round(sum(_topic_averages(items, scores).values()) / len(items), 1) for sid, scores in item_scores(course, student).items()}
