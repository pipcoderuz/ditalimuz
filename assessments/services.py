from django.db import transaction
from django.utils import timezone

from community.notify import notify, notify_many
from courses.access import teachers_of
from courses.models import Enrollment
from courses.services import grading_url, notify_module_unlocked, try_complete
from design.texts import lazy_text
from gamification import services as gamification

from . import autocheck, codeutils, plagiarism
from .models import OpenAnswer, Submission, SubmissionScore

STARS = 5


def process_submission(sub, is_new=True):
    """Yangi topshiriqdan keyingi ishlar: fingerprint, plagiat tekshiruvi, yutuqlar, o'qituvchiga bildirishnoma.

    is_new=False — tekshirilmagan ishga chatdan yana fayl yoki kod qo'shildi: o'qituvchi qayta xabardor qilinmaydi."""
    if sub.zip_file or sub.chat_messages.exists():
        sub.fingerprint = plagiarism.make_fingerprint(codeutils.submission_sources(sub))
        sub.save(update_fields=["fingerprint"])
        plagiarism.check_submission(sub)
    autocheck.enqueue(sub)
    if not is_new:
        return
    gamification.after_submission(sub)
    notify_many(
        teachers_of(sub.assignment.course, sub.student),
        lazy_text("notice.topshirigini_yubordi", ism=sub.student.display_name, topshiriq=sub.assignment.title),
        grading_url(sub.assignment.course, f"assignment-{sub.assignment_id}", sub.student_id),
    )


# ------------------------------------------------------------------ Baholash
def after_pass(student, course, module=None):
    """Biror narsadan o'tilgach: keyingi modul ochilganini bildirish va kurs yakunlanganini tekshirish."""
    enrollment = Enrollment.objects.filter(course=course, student=student).first()
    if enrollment and not enrollment.is_open:        # chiqarilgan: qaytarilganda davom etadi (courses/people.py)
        return
    if module is not None:
        notify_module_unlocked(student, course, module)
    if enrollment:
        try_complete(enrollment)


def grade_submission(sub, grader, scores, comment):
    """Rubrika bo'yicha baho. scores: [(mezon, ball, izoh)]; izoh None bo'lsa, mezonning avvalgi izohi saqlanadi."""
    assignment = sub.assignment
    total = max_total = 0
    with transaction.atomic():
        for criterion, score, note in scores:
            defaults = {"score": score} if note is None else {"score": score, "comment": note}
            SubmissionScore.objects.update_or_create(submission=sub, criterion=criterion, defaults=defaults)
            total += score
            max_total += criterion.max_score
        sub.total_score = total
        sub.percent = round(total / max_total * 100, 1) if max_total else 0
        sub.passed = total >= assignment.pass_score
        sub.status = Submission.Status.GRADED
        sub.graded_by, sub.graded_at = grader, timezone.now()
        sub.teacher_comment = comment
        sub.save()
    verdict = lazy_text("quiz_msg.otdingiz") if sub.passed else lazy_text("quiz_msg.otish_balini_ololmadingiz")
    notify(sub.student, lazy_text("notice.baholandi", topshiriq=assignment.title, ball=total, maksimal=assignment.max_score, natija=verdict), sub.get_absolute_url())
    if sub.passed:
        after_pass(sub.student, assignment.course, assignment.module)
    gamification.check(sub.student, assignment.course)


def grade_open_answer(answer, grader, score, feedback):
    q = answer.question
    answer.score, answer.feedback = score, feedback
    answer.passed = score >= q.pass_score
    answer.status = OpenAnswer.Status.GRADED
    answer.graded_by, answer.graded_at = grader, timezone.now()
    answer.save()
    verdict = lazy_text("quiz_msg.otdingiz") if answer.passed else lazy_text("quiz_msg.otish_balini_ololmadingiz")
    notify(answer.student, lazy_text("notice.savolingiz_baholandi", ball=score, maksimal=q.max_score, natija=verdict),
           f"{q.topic.get_absolute_url()}#topshiriq-question-{q.pk}")
    if answer.passed:
        after_pass(answer.student, q.course)
    gamification.check(answer.student, q.course)


def stars_to_score(stars, max_score):
    """Yulduzlar ballga: 5 yulduz — maksimal ball. Yarim ball yuqoriga yaxlitlanadi."""
    return (2 * stars * max_score + STARS) // (2 * STARS)


def split_by_criteria(criteria, total):
    """Umumiy ballni rubrika mezonlariga vazniga mos bo'ladi; yig'indi aynan total chiqadi, hech bir mezon maksimumdan oshmaydi."""
    max_total = sum(c.max_score for c in criteria)
    if not max_total:
        return [0 for _ in criteria]
    shares = [divmod(total * c.max_score, max_total) for c in criteria]
    scores = [whole for whole, _ in shares]
    by_remainder = sorted(range(len(criteria)), key=lambda i: -shares[i][1])
    for i in by_remainder[:total - sum(scores)]:
        scores[i] += 1
    return scores
