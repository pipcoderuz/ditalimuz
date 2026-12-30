from django.db import transaction
from django.utils import timezone

from community.notify import notify, notify_many
from courses.access import teachers_of
from courses.models import Enrollment
from courses.services import grading_url, notify_module_unlocked, try_complete
from design.bilingual import lazy_field
from design.texts import lazy_text
from gamification import services as gamification

from . import autocheck, plagiarism
from .models import GradeChange, OpenAnswer, Submission, SubmissionScore

STARS = 5


def process_submission(sub, is_new=True):
    """Yangi topshiriqdan keyingi ishlar: plagiat tekshiruvi (yoqilgan bo'lsa), yutuqlar, o'qituvchiga bildirishnoma.

    is_new=False — tekshirilmagan ishga chatdan yana fayl yoki kod qo'shildi: o'qituvchi qayta xabardor qilinmaydi."""
    plagiarism.check_work(sub)
    autocheck.enqueue(sub)
    if not is_new:
        return
    gamification.after_submission(sub)
    notify_many(
        teachers_of(sub.assignment.course, sub.student),
        lazy_text("notice.topshirigini_yubordi", ism=sub.student.display_name, topshiriq=lazy_field(sub.assignment)),
        grading_url(sub.assignment.course, f"assignment-{sub.assignment_id}", sub.student_id),
        kind="work",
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


def record_grade(work, old, new, by):
    """Baho tarixi: birinchi baho va har bir o'zgarish. by=None — avtomatik tekshiruv."""
    if old != new:
        item = {"assignment": work.assignment} if isinstance(work, Submission) else {"question": work.question}
        GradeChange.objects.create(student=work.student, old=old, new=new, by=by,
                                   reason=GradeChange.Reason.MANUAL if by else GradeChange.Reason.AUTO, **item)


def grade_submission(sub, grader, scores, comment):
    """Rubrika bo'yicha baho. scores: [(mezon, ball, izoh)]; izoh None bo'lsa, mezonning avvalgi izohi saqlanadi."""
    assignment = sub.assignment
    total = max_total = 0
    old = sub.total_score if sub.status == Submission.Status.GRADED else None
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
        record_grade(sub, old, total, grader)
    verdict = lazy_text("quiz_msg.otdingiz") if sub.passed else lazy_text("quiz_msg.otish_balini_ololmadingiz")
    notify(sub.student, lazy_text("notice.baholandi", topshiriq=lazy_field(assignment), ball=total, maksimal=assignment.max_score, natija=verdict), sub.get_absolute_url(), kind="grade")
    if sub.passed:
        after_pass(sub.student, assignment.course, assignment.module)
    gamification.check(sub.student, assignment.course)


def grade_open_answer(answer, grader, score, feedback):
    q = answer.question
    old = answer.score if answer.status == OpenAnswer.Status.GRADED else None
    answer.score, answer.feedback = score, feedback
    answer.passed = score >= q.pass_score
    answer.status = OpenAnswer.Status.GRADED
    answer.graded_by, answer.graded_at = grader, timezone.now()
    answer.save()
    record_grade(answer, old, score, grader)
    verdict = lazy_text("quiz_msg.otdingiz") if answer.passed else lazy_text("quiz_msg.otish_balini_ololmadingiz")
    notify(answer.student, lazy_text("notice.savolingiz_baholandi", ball=score, maksimal=q.max_score, natija=verdict),
           f"{q.topic.get_absolute_url()}#topshiriq-question-{q.pk}", kind="grade")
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
