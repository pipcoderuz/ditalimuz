from django.utils import timezone

from .models import Attempt, AttemptAnswer


def clean_choices(question, values):
    """Kelgan qiymatlardan faqat shu savolning variantlari qoladi; bitta javobli savolda — bittasi."""
    valid = {c.id for c in question.choices.all()}
    selected = sorted({int(x) for x in values if str(x).isdecimal()} & valid)
    return selected[:1] if question.kind == question.Kind.SINGLE else selected


def is_right(question, selected):
    """Bitta tanlov (single) yoki to'liq to'plam (multiple)."""
    correct = {c.id for c in question.choices.all() if c.is_correct}
    return bool(correct) and set(selected) == correct


def set_result(attempt, earned, total):
    """Urinish natijasi: to'plangan va jami vazndan foiz, ball va o'tgan-o'tmagani. Saqlamaydi."""
    quiz = attempt.quiz
    attempt.percent = round(earned / total * 100, 1) if total else 0.0
    attempt.score = round(earned / total * quiz.max_score, 1) if total else 0.0
    attempt.passed = attempt.score >= quiz.pass_score


def grade_quiz(quiz, student, post, started_at, questions=None, finished_at=None):
    """Testni avtomatik tekshiradi va Attempt yaratadi. questions — talabaga tushgan savollar (berilmasa testning o'z savollari).

    finished_at — vaqti tugab, keyinroq yopilayotgan urinishda vaqt tugagan payt."""
    if questions is None:
        questions = list(quiz.questions.prefetch_related("choices"))
    total = sum(q.points for q in questions)
    now = finished_at or timezone.now()
    attempt = Attempt.objects.create(
        quiz=quiz, student=student, started_at=started_at,
        duration_seconds=max(0, int((now - started_at).total_seconds())),
    )
    earned = 0.0
    for q in questions:
        selected = clean_choices(q, post.getlist(f"q_{q.pk}"))
        ok = is_right(q, selected)
        pts = float(q.points) if ok else 0.0
        earned += pts
        AttemptAnswer.objects.create(attempt=attempt, question=q, selected_ids=selected, is_correct=ok, points_earned=pts)
    set_result(attempt, earned, total)
    if finished_at:
        attempt.submitted_at = finished_at
    attempt.save(update_fields=["percent", "score", "passed", "submitted_at"])
    return attempt
