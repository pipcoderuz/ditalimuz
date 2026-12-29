"""Xatolar ustida mashq: talabaning to'g'ri javoblari ochilgan testlaridagi xato savollari. Bahoga ta'sir qilmaydi."""
from collections import defaultdict

from .models import Attempt, AttemptAnswer, PracticeAnswer, Quiz

ROUND = 10      # bir martada chiqadigan savollar


def answers_open(quiz, attempts):
    """To'g'ri javoblar talabaga ochiqmi: testdan o'tgan yoki urinishlari tugagan. Kirish testining javoblari ochilmaydi."""
    if quiz.kind == Quiz.Kind.PRETEST or not attempts:
        return False
    return any(a.passed for a in attempts) or bool(quiz.max_attempts) and len(attempts) >= quiz.max_attempts


def mistakes(student, course):
    """[{"question", "selected", "fixed"}] — har savolning testdagi oxirgi javobi xato bo'lganlari.

    fixed — o'sha testdan keyin mashqda to'g'ri javob berilgan."""
    by_quiz = defaultdict(list)
    for at in Attempt.objects.filter(student=student, quiz__course=course).select_related("quiz").order_by("submitted_at", "id"):
        by_quiz[at.quiz].append(at)
    opened = [at.pk for quiz, attempts in by_quiz.items() if answers_open(quiz, attempts) for at in attempts]
    if not opened:
        return []
    last = {a.question_id: a for a in AttemptAnswer.objects.filter(attempt__in=opened).select_related("attempt", "question__competency")
            .prefetch_related("question__choices").order_by("attempt__submitted_at", "attempt_id", "id")}
    wrong = [a for a in last.values() if not a.is_correct and any(c.is_correct for c in a.question.choices.all())]
    right = dict(PracticeAnswer.objects.filter(student=student, question__in=[a.question_id for a in wrong], is_correct=True)
                 .order_by("created_at").values_list("question", "created_at"))
    return [{"question": a.question, "selected": a.selected_ids, "fixed": a.question_id in right and right[a.question_id] >= a.attempt.submitted_at}
            for a in wrong]


def summary(rows):
    """Umumiy va kompetensiyalar bo'yicha: nechta xatodan nechtasi mashqda tuzatilgan."""
    comps = {}
    for r in rows:
        comp = r["question"].competency
        row = comps.setdefault(comp.pk if comp else None, {"competency": comp, "fixed": 0, "total": 0})
        row["total"] += 1
        row["fixed"] += r["fixed"]
    fixed = sum(r["fixed"] for r in rows)
    return {"total": len(rows), "fixed": fixed, "left": len(rows) - fixed, "comps": comps}
