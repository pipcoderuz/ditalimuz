"""Test javobini tekshirish. Javob ro'yxat bo'lib saqlanadi (selected_ids, QuizSession.answers), ko'rinishi savol turiga bog'liq:

  * tanlash (single, multiple) — [variant id, ...]
  * yozish (short, output)     — [matn]
  * juftlash (match)           — ["chap id:o'ng id", ...]; jufti qaysi qatorda yozilgan bo'lsa, o'ng id shu qatorniki
  * tartiblash (order)         — [qator id, ...] talaba qo'ygan tartibda

Javob to'g'ri yoki noto'g'riligini faqat is_right() hal qiladi. Sahifadan kelgan qiymatlar avval display.from_page() dan o'tadi.
"""
import re

from django.utils import timezone

from design.bilingual import originals

from .models import Attempt, AttemptAnswer

MAX_SHORT, MAX_OUTPUT = 500, 5000
_LETTERS = str.maketrans({"ö": "o'", "Ö": "O'", "ğ": "g'", "Ğ": "G'", "ş": "sh", "Ş": "Sh", "ç": "ch", "Ç": "Ch"})
_QUOTES = str.maketrans({**dict.fromkeys("‘’ʻʼ`", "'"), **dict.fromkeys("“”„«»", '"')})


def pairs_of(answer):
    """["12:15", ...] -> {12: 15}"""
    parts = (str(x).partition(":") for x in answer)
    return {int(left): int(right) for left, _, right in parts if left.isdecimal() and right.isdecimal()}


def clean_choices(question, values):
    """Saqlanadigan ko'rinishdagi javobdan faqat shu savolga tegishlisi qoladi; javob yo'q bo'lsa — []."""
    kind, kinds = question.kind, question.Kind
    if kind in question.WRITE:
        text = next((v for v in values if isinstance(v, str)), "").replace("\x00", "").replace("\r\n", "\n")
        text = text[:MAX_OUTPUT] if kind == kinds.OUTPUT else text[:MAX_SHORT].strip()
        return [text] if text.strip() else []
    valid = {c.id for c in question.choices.all()}
    if kind == kinds.MATCH:
        return [f"{left}:{right}" for left, right in sorted(pairs_of(values).items()) if left in valid and right in valid]
    chosen = list(dict.fromkeys(int(x) for x in values if str(x).isdecimal() and int(x) in valid))
    if kind == kinds.ORDER:
        return chosen
    return sorted(chosen)[:1] if kind == kinds.SINGLE else sorted(chosen)


def same_short(question, a, b):
    """Qisqa javoblar bir xilmi: ortiqcha bo'shliq, tutuq belgisi, eski va yangi alifbo, 3,14 va 3.14 farq qilmaydi."""
    a, b = (re.sub(r"(?<=\d),(?=\d)", ".", " ".join(x.translate(_LETTERS).translate(_QUOTES).split())) for x in (a, b))
    return a == b or not question.case_sensitive and a.casefold() == b.casefold()


def same_output(a, b):
    """Dastur chiqargani: harf va oradagi bo'shliqlar aynan bo'lishi kerak, qator oxiridagi bo'shliq va oxirgi bo'sh qatorlar hisobga olinmaydi."""
    a, b = (normalize(x.translate(_QUOTES)) for x in (a, b))
    return a == b


def normalize(text):
    """Qator oxiridagi bo'shliqlar va oxirgi bo'sh qatorlar natijaga ta'sir qilmaydi."""
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip("\n")


@originals()
def is_right(question, selected):
    """Javob to'liq to'g'rimi. Qisman to'g'ri javobga ball berilmaydi."""
    rows, kinds = list(question.choices.all()), question.Kind
    if question.kind in question.WRITE:
        given = next((x for x in selected if isinstance(x, str)), None)
        if not given:
            return False
        if question.kind == kinds.OUTPUT:
            return any(same_output(given, c.text) for c in rows)
        return any(same_short(question, given, c.text) for c in rows)
    if question.kind == kinds.MATCH:                    # bir xil yozilgan juftlar o'zaro almashishi mumkin
        found, pairs = {c.id: c.match for c in rows}, pairs_of(selected)
        return bool(rows) and all(found.get(pairs.get(c.id)) == c.match for c in rows)
    if question.kind == kinds.ORDER:
        text = {c.id: c.text for c in rows}
        return bool(rows) and len(selected) == len(rows) and [text.get(pk) for pk in selected] == [c.text for c in rows]
    correct = {c.id for c in rows if c.is_correct}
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
