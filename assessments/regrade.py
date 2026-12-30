"""Javob kaliti tuzatilganda yuborib bo'lingan testlarni qayta hisoblash.

Savol saqlangach stale() eskicha baholangan javoblarni topadi. preview() kimning bali qanday o'zgarishini ko'rsatadi, apply() esa faqat
o'qituvchi tasdiqlagach yozadi: urinish ballari yangilanadi, tarixga yoziladi (GradeChange) va bali o'zgargan talabaga xabar boradi.
Talabaning bahosi — eng yaxshi urinishi, shuning uchun «bali o'zgaradi» deganda shu ball nazarda tutiladi.
"""
from django.db import transaction

from community.notify import notify
from design.bilingual import lazy_field
from design.texts import lazy_text
from gamification import services as gamification

from .grading import is_right, pairs_of, set_result
from .models import Attempt, AttemptAnswer, Choice, GradeChange, PracticeAnswer, Question, Quiz, QuizSession
from .services import after_pass


def _judge(question, answer):
    ok = is_right(question, answer.selected_ids)
    return ok, float(question.points) if ok else 0.0


def pair_texts(question):
    """Juftlash savolining bazadagi juftlari: {qator id: matn}. Boshqa turda — bo'sh."""
    return dict(Choice.objects.filter(question=question, question__kind=Question.Kind.MATCH).values_list("pk", "match"))


def follow_pairs(question, old):
    """Juftlash javobida talaba tanlagan juft matni emas, u turgan qator saqlanadi. O'qituvchi juftlarni qatorlararo almashtirsa, javoblar
    matnning yangi qatoriga ko'chiriladi, aks holda talaba tanlamagan narsasini tanlagan bo'lib qoladi. old — saqlashdan oldingi pair_texts()."""
    new = pair_texts(question)
    home = {text: pk for pk, text in new.items()}
    moved = {pk: home[text] for pk, text in old.items() if new.get(pk) != text and text in home}
    if not moved:
        return

    def follow(answer):
        return [f"{left}:{moved.get(right, right)}" for left, right in sorted(pairs_of(answer).items())]

    for model in (AttemptAnswer, PracticeAnswer):
        rows = list(model.objects.filter(question=question))
        for row in rows:
            row.selected_ids = follow(row.selected_ids)
        model.objects.bulk_update(rows, ["selected_ids"], batch_size=500)
    if question.quiz_id:                       # hozir ishlanayotgan testlar
        for session in QuizSession.everything.select_for_update().filter(quiz=question.quiz_id):
            if session.answers.get(str(question.pk)):
                session.answers[str(question.pk)] = follow(session.answers[str(question.pk)])
                session.save(update_fields=["answers"])


def verdicts(question):
    """Yuborilgan javoblar hozirgi kalit bo'yicha qanday baholanadi. Saqlashdan oldin va keyin solishtiriladi: matn yoki izoh tuzatilsa,
    hech narsa o'zgarmaydi va qayta hisoblash so'ralmaydi. Qaror faqat is_right() niki, shuning uchun har qanday savol turiga yaraydi."""
    question = Question.objects.prefetch_related("choices").get(pk=question.pk)
    answers = AttemptAnswer.objects.filter(question=question, attempt__quiz__trash__isnull=True).only("attempt_id", "selected_ids")
    return {a.pk: _judge(question, a) for a in answers}


def stale(question):
    """Hozirgi kalit va vazn bo'yicha natijasi boshqacha bo'lgan urinishlar id'lari."""
    question = Question.objects.prefetch_related("choices").get(pk=question.pk)
    answers = AttemptAnswer.objects.filter(question=question, attempt__quiz__trash__isnull=True).only("attempt_id", "selected_ids", "is_correct", "points_earned")
    return {a.attempt_id for a in answers if _judge(question, a) != (a.is_correct, a.points_earned)}


def _recount(attempt_ids):
    """[(urinish, [o'zgargan javoblar])] — urinishlar butunlay hozirgi kalitlar bo'yicha hisoblanadi, hali saqlanmaydi."""
    attempts = Attempt.objects.filter(pk__in=attempt_ids).select_related("quiz__course", "quiz__module", "student").prefetch_related("answers__question__choices")
    out = []
    for at in attempts:
        changed, earned, total = [], 0.0, 0
        for answer in at.answers.all():
            ok, points = _judge(answer.question, answer)
            if (ok, points) != (answer.is_correct, answer.points_earned):
                answer.is_correct, answer.points_earned = ok, points
                changed.append(answer)
            earned, total = earned + points, total + answer.question.points
        set_result(at, earned, total)
        out.append((at, changed))
    return out


def _grades(counted):
    """[{"student", "quiz", "attempt", "old", "new", ...}] — har talabaning testdagi eng yaxshi bali avval va keyin."""
    fresh, keys = {at.pk: at for at, _ in counted}, {(at.quiz_id, at.student_id) for at, _ in counted}
    before, after = {}, {}
    for old in Attempt.objects.filter(quiz__in={q for q, _ in keys}, student__in={s for _, s in keys}).select_related("quiz__course", "quiz__module", "student"):
        key, new = (old.quiz_id, old.student_id), fresh.get(old.pk, old)
        if key not in keys:
            continue
        for best, at in ((before, old), (after, new)):
            if key not in best or at.score > best[key].score:
                best[key] = at
    rows = []
    for key, new in after.items():
        old = before[key]
        rows.append({"student": new.student, "quiz": new.quiz, "attempt": new, "old": old.score, "new": new.score, "changed": old.score != new.score,
                     "up": new.score > old.score, "was_passed": old.passed, "passed": new.passed})
    return sorted(rows, key=lambda r: (r["quiz"].pk, r["student"].display_name.lower()))


def preview(question):
    """O'qituvchiga: bali o'zgaradigan talabalar va jami qayta hisoblanadigan urinishlar soni."""
    counted = _recount(stale(question))
    return {"rows": [r for r in _grades(counted) if r["changed"]], "attempts": len(counted)}


def apply(question, by):
    """Qayta hisoblaydi. Bali o'zgargan talabalar ro'yxatini qaytaradi."""
    with transaction.atomic():
        ids = stale(question)
        list(Attempt.objects.select_for_update(of=("self",)).filter(pk__in=ids).order_by("pk").values_list("pk", flat=True))
        counted = _recount(ids)
        rows = _grades(counted)
        for at, _ in counted:
            at.save(update_fields=["percent", "score", "passed"])
        AttemptAnswer.objects.bulk_update([a for _, changed in counted for a in changed], ["is_correct", "points_earned"], batch_size=500)
        _recheck_practice(question)
        moved = [r for r in rows if r["changed"]]
        GradeChange.objects.bulk_create(GradeChange(student=r["student"], quiz=r["quiz"], old=r["old"], new=r["new"], reason=GradeChange.Reason.REGRADE, by=by)
                                        for r in moved)
    for r in moved:
        notify(r["student"], lazy_text("notice.test_qayta_hisoblandi", test=lazy_field(r["quiz"]), eski=f"{r['old']:g}", yangi=f"{r['new']:g}"),
               r["attempt"].get_absolute_url(), kind="grade")
    for r in rows:
        if r["passed"] and not r["was_passed"] and r["quiz"].kind != Quiz.Kind.PRETEST:
            after_pass(r["student"], r["quiz"].course, r["quiz"].module)
    if rows:
        gamification.check_course(question.course)
    return moved


def _recheck_practice(question):
    """Xatolar ustida mashqdagi javoblar ham yangi kalit bilan qayta tekshiriladi."""
    question = Question.objects.prefetch_related("choices").get(pk=question.pk)
    rows = [p for p in question.practice_answers.all() if is_right(question, p.selected_ids) != p.is_correct]
    for p in rows:
        p.is_correct = not p.is_correct
    PracticeAnswer.objects.bulk_update(rows, ["is_correct"], batch_size=500)
